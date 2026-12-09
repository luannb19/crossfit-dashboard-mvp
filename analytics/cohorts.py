"""Coortes de novos alunos e curvas de sobrevivência."""

from __future__ import annotations

import numpy as np
import pandas as pd

from analytics.student_base import active_students_by_month, first_seen_by_student


def cohort_activity_matrix(
    checkins: pd.DataFrame,
    max_offset: int = 6,
    channel_col: str | None = None,
    channel_value: str | None = None,
) -> pd.DataFrame:
    """Heatmap-ready: % da coorte ativo em M+0..M+max_offset.

    Descarta o primeiro mês da base de cada box (todos pareceriam novos).
    Se channel_col/value forem passados, filtra check-ins desse canal antes.
    """
    tmp = checkins.copy()
    if channel_col and channel_value is not None and channel_col in tmp.columns:
        tmp = tmp[tmp[channel_col] == channel_value].copy()
    if tmp.empty:
        return pd.DataFrame()

    if "Mês" not in tmp.columns:
        tmp["Mês"] = (
            pd.to_datetime(tmp["Data Base"], errors="coerce")
            .dt.to_period("M")
            .dt.to_timestamp()
        )

    first_seen = first_seen_by_student(tmp)
    box_first = tmp.groupby("Box")["Mês"].min().to_dict()
    # remove entradas no primeiro mês da box
    first_seen = first_seen[
        first_seen.apply(
            lambda r: pd.Timestamp(r["mes_entrada"]) != pd.Timestamp(box_first[r["Box"]]),
            axis=1,
        )
    ]
    if first_seen.empty:
        return pd.DataFrame()

    actives = active_students_by_month(tmp)
    active_sets = {
        (box, pd.Timestamp(month)): set(g["Cliente Limpo"])
        for (box, month), g in actives.groupby(["Box", "Mês"])
    }

    rows = []
    for (box, cohort_month), g in first_seen.groupby(["Box", "mes_entrada"]):
        cohort = set(g["Cliente Limpo"])
        if not cohort:
            continue
        cohort_month = pd.Timestamp(cohort_month)
        for offset in range(max_offset + 1):
            target = (cohort_month + pd.DateOffset(months=offset)).to_period("M").to_timestamp()
            active = active_sets.get((box, target), set())
            rows.append(
                {
                    "Box": box,
                    "coorte": cohort_month,
                    "offset": offset,
                    "tamanho_coorte": len(cohort),
                    "ativos": len(cohort & active),
                    "pct_ativo": len(cohort & active) / len(cohort),
                }
            )
    return pd.DataFrame(rows)


def cohort_retention_summary(
    matrix: pd.DataFrame, offset: int = 3
) -> pd.DataFrame:
    """% ativo em M+offset por box (média ponderada pelo tamanho da coorte)."""
    if matrix.empty:
        return pd.DataFrame(columns=["Box", "pct_ativo", "coortes", "alunos"])
    sub = matrix[matrix["offset"] == offset].copy()
    if sub.empty:
        return pd.DataFrame(columns=["Box", "pct_ativo", "coortes", "alunos"])
    rows = []
    for box, g in sub.groupby("Box"):
        pesos = g["tamanho_coorte"].sum()
        pct = (
            (g["pct_ativo"] * g["tamanho_coorte"]).sum() / pesos if pesos else np.nan
        )
        rows.append(
            {
                "Box": box,
                "pct_ativo": pct,
                "coortes": int(len(g)),
                "alunos": int(pesos),
            }
        )
    return pd.DataFrame(rows).sort_values("pct_ativo", ascending=False)


def survival_curve(matrix: pd.DataFrame) -> pd.DataFrame:
    """Curva média/mediana/P25/P75 de % ativo por offset (rede)."""
    if matrix.empty:
        return pd.DataFrame(columns=["offset", "media", "mediana", "p25", "p75"])
    rows = []
    for offset, g in matrix.groupby("offset"):
        # média ponderada por tamanho de coorte
        w = g["tamanho_coorte"]
        media = np.average(g["pct_ativo"], weights=w) if w.sum() else np.nan
        rows.append(
            {
                "offset": int(offset),
                "media": media,
                "mediana": g["pct_ativo"].median(),
                "p25": g["pct_ativo"].quantile(0.25),
                "p75": g["pct_ativo"].quantile(0.75),
            }
        )
    return pd.DataFrame(rows).sort_values("offset")
