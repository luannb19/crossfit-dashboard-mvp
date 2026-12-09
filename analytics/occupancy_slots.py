"""Heatmaps e classificação de horários por ocupação."""

from __future__ import annotations

import numpy as np
import pandas as pd

WEEKDAY_ORDER = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
WEEKDAY_PT = {
    "Monday": "Segunda",
    "Tuesday": "Terça",
    "Wednesday": "Quarta",
    "Thursday": "Quinta",
    "Friday": "Sexta",
    "Saturday": "Sábado",
    "Sunday": "Domingo",
}


def slot_occupancy_heatmap(aulas: pd.DataFrame, weekdays_only: bool = True) -> pd.DataFrame:
    """Agrega ocupação média e nº de aulas por dia da semana × hora."""
    tmp = aulas.dropna(subset=["Data", "Hora"]).copy()
    if tmp.empty:
        return pd.DataFrame()
    tmp["Data"] = pd.to_datetime(tmp["Data"], errors="coerce")
    tmp["Hora"] = tmp["Hora"].astype(int)
    if weekdays_only:
        tmp = tmp[tmp["Data"].dt.day_of_week < 5]
    if "Dia Semana EN" not in tmp.columns:
        tmp["Dia Semana EN"] = tmp["Data"].dt.day_name()
    if "Dia Semana" not in tmp.columns:
        tmp["Dia Semana"] = tmp["Dia Semana EN"].map(WEEKDAY_PT)

    # Preferir recalcular ocupação se houver capacidade
    if "Checkins Aula" in tmp.columns and "Capacidade Aula" in tmp.columns:
        cap = pd.to_numeric(tmp["Capacidade Aula"], errors="coerce")
        chk = pd.to_numeric(tmp["Checkins Aula"], errors="coerce")
        calc = np.where(cap > 0, chk / cap, np.nan)
        if "Ocupacao Pct" in tmp.columns:
            tmp["ocupacao"] = tmp["Ocupacao Pct"].where(tmp["Ocupacao Pct"].notna(), calc)
        else:
            tmp["ocupacao"] = calc
        has_capacity = True
    else:
        tmp["ocupacao"] = tmp.get("Ocupacao Pct", np.nan)
        has_capacity = False

    out = (
        tmp.groupby(["Box", "Dia Semana", "Dia Semana EN", "Hora"], as_index=False)
        .agg(ocupacao_media=("ocupacao", "mean"), aulas=("ocupacao", "count"))
    )
    out.attrs["has_capacity"] = has_capacity
    return out


def classify_box_slots(
    aulas: pd.DataFrame,
    box: str,
    high_threshold: float = 0.75,
    low_threshold: float = 0.25,
    min_months: int = 3,
) -> pd.DataFrame:
    """Classifica horários da box: abrir mais / manter / avaliar cortar."""
    tmp = aulas[aulas["Box"] == box].dropna(subset=["Data", "Hora", "Ocupacao Pct"]).copy()
    if tmp.empty:
        return pd.DataFrame()
    tmp["Data"] = pd.to_datetime(tmp["Data"], errors="coerce")
    tmp = tmp[tmp["Data"].dt.day_of_week < 5]
    tmp["Hora"] = tmp["Hora"].astype(int)
    tmp["Mês"] = tmp["Data"].dt.to_period("M").dt.to_timestamp()
    tmp["Dia Semana EN"] = tmp["Data"].dt.day_name()
    tmp["Dia Semana"] = tmp["Dia Semana EN"].map(WEEKDAY_PT)

    monthly = (
        tmp.groupby(["Dia Semana", "Dia Semana EN", "Hora", "Mês"], as_index=False)
        .agg(ocupacao=("Ocupacao Pct", "mean"))
    )
    rows = []
    for (dia, dia_en, hora), g in monthly.groupby(["Dia Semana", "Dia Semana EN", "Hora"]):
        high_months = int((g["ocupacao"] >= high_threshold).sum())
        low_months = int((g["ocupacao"] <= low_threshold).sum())
        media = g["ocupacao"].mean()
        if high_months >= min_months:
            acao = "Abrir mais horários"
        elif low_months >= min_months:
            acao = "Avaliar cortar"
        else:
            acao = "Manter"
        rows.append(
            {
                "Dia Semana": dia,
                "Dia Semana EN": dia_en,
                "Hora": int(hora),
                "ocupacao_media": media,
                "meses_altos": high_months,
                "meses_baixos": low_months,
                "acao": acao,
            }
        )
    return pd.DataFrame(rows)


def missing_peak_slots(
    aulas: pd.DataFrame,
    box: str,
    high_threshold: float = 0.75,
    min_other_boxes: int = 2,
) -> pd.DataFrame:
    """Horários que lotam em outras boxes e a Minha box não oferece."""
    heat = slot_occupancy_heatmap(aulas, weekdays_only=True)
    if heat.empty:
        return pd.DataFrame()

    my_hours = set(
        zip(
            heat.loc[heat["Box"] == box, "Dia Semana EN"],
            heat.loc[heat["Box"] == box, "Hora"],
        )
    )
    others = heat[heat["Box"] != box]
    peak = (
        others[others["ocupacao_media"] >= high_threshold]
        .groupby(["Dia Semana", "Dia Semana EN", "Hora"], as_index=False)
        .agg(
            boxes_quentes=("Box", "nunique"),
            ocupacao_media_outras=("ocupacao_media", "mean"),
        )
    )
    peak = peak[peak["boxes_quentes"] >= min_other_boxes]
    peak["minha_box_oferece"] = peak.apply(
        lambda r: (r["Dia Semana EN"], int(r["Hora"])) in my_hours, axis=1
    )
    return peak[~peak["minha_box_oferece"]].sort_values(
        "ocupacao_media_outras", ascending=False
    )
