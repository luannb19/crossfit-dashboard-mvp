"""Conversão Pass → Contrato via nome limpo (sem ID estável)."""

from __future__ import annotations

import numpy as np
import pandas as pd


def pass_to_contract_conversions(checkins: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Alunos que começaram como Pass e depois tiveram check-in Contrato.

    Ligação por `Cliente Limpo` (nome normalizado). Retorna (resumo_por_box, aviso).
    """
    aviso = (
        "Conversão Pass→Contrato usa o nome limpo do aluno (sem ID estável). "
        "Homônimos ou mudanças de grafia podem gerar falso positivo/negativo. "
        "Um campo de ID de aluno no export SFRC resolveria."
    )
    tmp = checkins.copy()
    if tmp.empty or "Origem Grupo" not in tmp.columns:
        return pd.DataFrame(), aviso

    tmp["Data Base"] = pd.to_datetime(tmp["Data Base"], errors="coerce")
    tmp = tmp.dropna(subset=["Data Base", "Cliente Limpo", "Box", "Origem Grupo"])
    if "Mês" not in tmp.columns:
        tmp["Mês"] = tmp["Data Base"].dt.to_period("M").dt.to_timestamp()

    PASS = {"Gympass", "Total Pass"}
    rows = []
    detail_rows = []
    for box, g in tmp.groupby("Box"):
        # primeira origem e primeira data por aluno
        ordered = g.sort_values("Data Base")
        first = ordered.groupby("Cliente Limpo", as_index=False).first()
        started_pass = set(
            first.loc[first["Origem Grupo"].isin(PASS), "Cliente Limpo"]
        )
        if not started_pass:
            rows.append(
                {
                    "Box": box,
                    "alunos_pass_inicio": 0,
                    "conversoes": 0,
                    "taxa_conversao": np.nan,
                    "dias_ate_conversao_media": np.nan,
                    "checkins_antes_media": np.nan,
                }
            )
            continue

        conversoes = 0
        dias_list = []
        chk_list = []
        for student in started_pass:
            sg = ordered[ordered["Cliente Limpo"] == student]
            pass_mask = sg["Origem Grupo"].isin(PASS)
            if not pass_mask.any():
                continue
            first_pass_date = sg.loc[pass_mask, "Data Base"].iloc[0]
            contract = sg[
                (sg["Origem Grupo"] == "Contrato Box")
                & (sg["Data Base"] > first_pass_date)
            ]
            if contract.empty:
                continue
            first_contract = contract.iloc[0]["Data Base"]
            before = sg[
                (sg["Data Base"] >= first_pass_date) & (sg["Data Base"] < first_contract)
            ]
            conversoes += 1
            dias = (first_contract - first_pass_date).days
            dias_list.append(dias)
            chk_list.append(len(before))
            detail_rows.append(
                {
                    "Box": box,
                    "Cliente Limpo": student,
                    "dias_ate_conversao": dias,
                    "checkins_antes": len(before),
                }
            )

        rows.append(
            {
                "Box": box,
                "alunos_pass_inicio": len(started_pass),
                "conversoes": conversoes,
                "taxa_conversao": conversoes / len(started_pass) if started_pass else np.nan,
                "dias_ate_conversao_media": float(np.mean(dias_list)) if dias_list else np.nan,
                "checkins_antes_media": float(np.mean(chk_list)) if chk_list else np.nan,
            }
        )

    summary = pd.DataFrame(rows)
    details = pd.DataFrame(detail_rows)
    summary.attrs["details"] = details
    return summary, aviso
