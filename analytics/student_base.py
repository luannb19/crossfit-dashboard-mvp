"""Definições de aluno novo, saída, retorno e fluxo mensal da base."""

from __future__ import annotations

import numpy as np
import pandas as pd


def _ensure_month(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "Mês" not in out.columns:
        out["Mês"] = (
            pd.to_datetime(out["Data Base"], errors="coerce")
            .dt.to_period("M")
            .dt.to_timestamp()
        )
    return out.dropna(subset=["Mês", "Cliente Limpo", "Box"])


def first_seen_by_student(checkins: pd.DataFrame) -> pd.DataFrame:
    """Primeiro mês com check-in por (Box, Cliente Limpo)."""
    tmp = _ensure_month(checkins)
    return (
        tmp.groupby(["Box", "Cliente Limpo"], as_index=False)["Mês"]
        .min()
        .rename(columns={"Mês": "mes_entrada"})
    )


def active_students_by_month(checkins: pd.DataFrame) -> pd.DataFrame:
    """Alunos com >=1 check-in no mês (Box, Mês, Cliente Limpo)."""
    tmp = _ensure_month(checkins)
    return (
        tmp.groupby(["Box", "Mês", "Cliente Limpo"], as_index=False)
        .size()
        .drop(columns=["size"])
    )


def is_new_month(
    box: str,
    month,
    student: str,
    first_seen: pd.DataFrame,
    box_first_month,
) -> bool:
    """Novo em M = primeiro check-in da história na box cai em M.

    Descarta o primeiro mês da base da box (nele todos parecem novos).
    """
    month = pd.Timestamp(month).to_period("M").to_timestamp()
    box_first_month = pd.Timestamp(box_first_month).to_period("M").to_timestamp()
    if month == box_first_month:
        return False
    row = first_seen[
        (first_seen["Box"] == box) & (first_seen["Cliente Limpo"] == student)
    ]
    if row.empty:
        return False
    return pd.Timestamp(row.iloc[0]["mes_entrada"]) == month


def is_churned_month(active_prev: set, active_curr: set, student: str) -> bool:
    """Saiu em M = ativo em M-1 e sem check-in em M."""
    return student in active_prev and student not in active_curr


def is_returning_month(
    active_prev: set,
    active_curr: set,
    ever_before: set,
    student: str,
) -> bool:
    """Voltou em M = ativo em M, inativo em M-1 e já foi ativo antes."""
    return (
        student in active_curr
        and student not in active_prev
        and student in ever_before
    )


def monthly_base_flow(checkins: pd.DataFrame) -> pd.DataFrame:
    """Fluxo mensal por box: base, novos, retornos, saídas, base final, líquido."""
    tmp = _ensure_month(checkins)
    empty_cols = [
        "Box",
        "Mês",
        "base_inicial",
        "novos",
        "retornos",
        "saidas",
        "base_final",
        "entrada_liquida",
        "novos_pct_base",
        "taxa_saida",
    ]
    if tmp.empty:
        return pd.DataFrame(columns=empty_cols)

    first_seen = first_seen_by_student(tmp)
    actives = active_students_by_month(tmp)
    box_first = tmp.groupby("Box")["Mês"].min().to_dict()
    entry_map = {
        (row["Box"], row["Cliente Limpo"]): pd.Timestamp(row["mes_entrada"])
        for _, row in first_seen.iterrows()
    }

    rows = []
    for box_name, box_act in actives.groupby("Box"):
        months = sorted(box_act["Mês"].dropna().unique())
        box_first_month = pd.Timestamp(box_first[box_name])
        ever: set[str] = set()
        prev: set[str] = set()
        for month in months:
            month_ts = pd.Timestamp(month)
            curr = set(box_act.loc[box_act["Mês"] == month, "Cliente Limpo"])
            base_inicial = len(prev)

            if month_ts == box_first_month:
                new_set: set[str] = set()
            else:
                new_set = {
                    s
                    for s in curr
                    if entry_map.get((box_name, s)) == month_ts
                }

            saidas = len(prev - curr)
            retornos_set = {
                s for s in curr if s not in prev and s in ever and s not in new_set
            }
            novos = len(new_set)
            retornos = len(retornos_set)
            base_final = len(curr)
            rows.append(
                {
                    "Box": box_name,
                    "Mês": month_ts,
                    "base_inicial": base_inicial,
                    "novos": novos,
                    "retornos": retornos,
                    "saidas": saidas,
                    "base_final": base_final,
                    "entrada_liquida": novos + retornos - saidas,
                    "novos_pct_base": (novos / base_final) if base_final else np.nan,
                    "taxa_saida": (saidas / base_inicial) if base_inicial else np.nan,
                }
            )
            ever |= curr
            prev = curr

    return pd.DataFrame(rows)
