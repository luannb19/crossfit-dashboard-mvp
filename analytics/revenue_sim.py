"""Simulação de receita (sem valores reais no export SFRC)."""

from __future__ import annotations

import numpy as np
import pandas as pd


def simulate_monthly_revenue(
    checkins: pd.DataFrame,
    ticket_contrato: float,
    repasse_gympass: float,
    repasse_totalpass: float,
    full_value_checkins: int = 12,
) -> pd.DataFrame:
    """Receita mensal estimada por box (contrato vs Pass).

    Contrato: ticket × alunos ativos contrato no mês.
    Pass: repasse × min(checkins, full_value) por aluno-mês (teto de valor cheio).
    """
    tmp = checkins.copy()
    if tmp.empty or "Origem Grupo" not in tmp.columns:
        return pd.DataFrame()
    if "Mês" not in tmp.columns:
        tmp["Mês"] = (
            pd.to_datetime(tmp["Data Base"], errors="coerce")
            .dt.to_period("M")
            .dt.to_timestamp()
        )

    student_month = (
        tmp.groupby(["Box", "Mês", "Cliente Limpo", "Origem Grupo"], as_index=False)
        .size()
        .rename(columns={"size": "checkins"})
    )

    rows = []
    for (box, month), g in student_month.groupby(["Box", "Mês"]):
        contrato = g[g["Origem Grupo"] == "Contrato Box"]
        gym = g[g["Origem Grupo"] == "Gympass"]
        tp = g[g["Origem Grupo"] == "Total Pass"]

        alunos_contrato = contrato["Cliente Limpo"].nunique()
        receita_contrato = alunos_contrato * float(ticket_contrato)

        def pass_revenue(sub, rate):
            if sub.empty:
                return 0.0, 0
            # consolida por aluno
            by = sub.groupby("Cliente Limpo")["checkins"].sum()
            capped = by.clip(upper=full_value_checkins)
            return float((capped * rate).sum()), int(by.shape[0])

        rec_gym, alunos_gym = pass_revenue(gym, repasse_gympass)
        rec_tp, alunos_tp = pass_revenue(tp, repasse_totalpass)
        receita_pass = rec_gym + rec_tp
        alunos_pass = alunos_gym + alunos_tp
        checkins_pass = int(
            g.loc[g["Origem Grupo"].isin(["Gympass", "Total Pass"]), "checkins"].sum()
        )
        checkins_contrato = int(contrato["checkins"].sum()) if not contrato.empty else 0

        rows.append(
            {
                "Box": box,
                "Mês": month,
                "receita_contrato": receita_contrato,
                "receita_pass": receita_pass,
                "receita_total": receita_contrato + receita_pass,
                "alunos_contrato": alunos_contrato,
                "alunos_pass": alunos_pass,
                "receita_por_aluno_contrato": (
                    receita_contrato / alunos_contrato if alunos_contrato else np.nan
                ),
                "receita_por_aluno_pass": (
                    receita_pass / alunos_pass if alunos_pass else np.nan
                ),
                "receita_por_checkin_contrato": (
                    receita_contrato / checkins_contrato if checkins_contrato else np.nan
                ),
                "receita_por_checkin_pass": (
                    receita_pass / checkins_pass if checkins_pass else np.nan
                ),
            }
        )
    return pd.DataFrame(rows)
