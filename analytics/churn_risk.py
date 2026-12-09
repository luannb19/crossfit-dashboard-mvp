"""Queda de frequência como sinal de saída."""

from __future__ import annotations

import numpy as np
import pandas as pd

from analytics.student_base import active_students_by_month


def frequency_drop_features(checkins: pd.DataFrame) -> pd.DataFrame:
    """Para cada aluno-mês: check-ins/semana nas 4 semanas recentes vs 4 anteriores."""
    tmp = checkins.copy()
    tmp["Data Base"] = pd.to_datetime(tmp["Data Base"], errors="coerce")
    tmp = tmp.dropna(subset=["Data Base", "Cliente Limpo", "Box"])
    if tmp.empty:
        return pd.DataFrame()

    tmp["Mês"] = tmp["Data Base"].dt.to_period("M").dt.to_timestamp()
    tmp["Semana"] = tmp["Data Base"] - pd.to_timedelta(
        tmp["Data Base"].dt.day_of_week, unit="D"
    )

    weekly = (
        tmp.groupby(["Box", "Cliente Limpo", "Semana"])
        .size()
        .rename("checkins")
        .reset_index()
    )

    # âncora = fim do mês (última semana completa até o mês)
    month_ends = (
        tmp.groupby(["Box", "Mês"])["Data Base"].max().rename("anchor").reset_index()
    )
    rows = []
    for _, mrow in month_ends.iterrows():
        box, month, anchor = mrow["Box"], mrow["Mês"], pd.Timestamp(mrow["anchor"])
        # 4 semanas recentes: [anchor-27d, anchor], 4 anteriores: [anchor-55d, anchor-28d]
        recent_start = (anchor - pd.Timedelta(days=27)).normalize()
        prev_start = (anchor - pd.Timedelta(days=55)).normalize()
        prev_end = (anchor - pd.Timedelta(days=28)).normalize()

        w_box = weekly[weekly["Box"] == box]
        students = tmp.loc[
            (tmp["Box"] == box) & (tmp["Mês"] == month), "Cliente Limpo"
        ].unique()
        for student in students:
            ws = w_box[w_box["Cliente Limpo"] == student]
            recent = ws[
                (ws["Semana"] >= recent_start) & (ws["Semana"] <= anchor.normalize())
            ]["checkins"].sum()
            previous = ws[
                (ws["Semana"] >= prev_start) & (ws["Semana"] <= prev_end)
            ]["checkins"].sum()
            freq_recent = recent / 4.0
            freq_prev = previous / 4.0
            if freq_prev > 0:
                drop_pct = (freq_prev - freq_recent) / freq_prev
            else:
                drop_pct = np.nan
            rows.append(
                {
                    "Box": box,
                    "Mês": month,
                    "Cliente Limpo": student,
                    "freq_prev": freq_prev,
                    "freq_recent": freq_recent,
                    "drop_pct": drop_pct,
                    "queda_50": bool(pd.notna(drop_pct) and drop_pct >= 0.5),
                    "queda_alta_para_baixa": bool(freq_prev >= 2 and freq_recent <= 1),
                }
            )
    return pd.DataFrame(rows)


def _drop_bucket(row) -> str:
    if row.get("queda_alta_para_baixa"):
        return "De >=2/sem para <=1/sem"
    d = row.get("drop_pct")
    if pd.isna(d):
        return "Sem baseline"
    if d >= 0.5:
        return "Queda >=50%"
    if d >= 0.25:
        return "Queda 25–50%"
    if d >= 0:
        return "Queda <25% / estável"
    return "Aumentou frequência"


def churn_rate_by_frequency_drop(checkins: pd.DataFrame) -> pd.DataFrame:
    """Taxa de saída em M+1 por faixa de queda de frequência em M."""
    feats = frequency_drop_features(checkins)
    if feats.empty:
        return pd.DataFrame()

    actives = active_students_by_month(checkins)
    active_sets = {
        (box, pd.Timestamp(month)): set(g["Cliente Limpo"])
        for (box, month), g in actives.groupby(["Box", "Mês"])
    }

    feats = feats.copy()
    feats["bucket"] = feats.apply(_drop_bucket, axis=1)
    feats["saiu_prox_mes"] = False
    for i, row in feats.iterrows():
        nxt = (pd.Timestamp(row["Mês"]) + pd.DateOffset(months=1)).to_period(
            "M"
        ).to_timestamp()
        curr_set = active_sets.get((row["Box"], pd.Timestamp(row["Mês"])), set())
        next_set = active_sets.get((row["Box"], nxt), set())
        if row["Cliente Limpo"] in curr_set:
            feats.at[i, "saiu_prox_mes"] = row["Cliente Limpo"] not in next_set

    # só alunos ativos no mês da feature
    out = (
        feats.groupby(["Box", "bucket"], as_index=False)
        .agg(
            alunos=("Cliente Limpo", "nunique"),
            saidas=("saiu_prox_mes", "sum"),
        )
    )
    out["taxa_saida"] = np.where(out["alunos"] > 0, out["saidas"] / out["alunos"], np.nan)
    return out


def at_risk_students(
    checkins: pd.DataFrame,
    box: str,
    drop_threshold: float = 0.5,
    as_of=None,
) -> pd.DataFrame:
    """Lista acionável: alunos da box com queda de frequência acima do limite."""
    tmp = checkins[checkins["Box"] == box].copy()
    if tmp.empty:
        return pd.DataFrame()
    tmp["Data Base"] = pd.to_datetime(tmp["Data Base"], errors="coerce")
    as_of = pd.Timestamp(as_of or tmp["Data Base"].max()).normalize()

    # janela recente vs anterior relativa a as_of
    recent_start = as_of - pd.Timedelta(days=27)
    prev_start = as_of - pd.Timedelta(days=55)
    prev_end = as_of - pd.Timedelta(days=28)

    recent = tmp[(tmp["Data Base"] >= recent_start) & (tmp["Data Base"] <= as_of)]
    previous = tmp[(tmp["Data Base"] >= prev_start) & (tmp["Data Base"] <= prev_end)]
    if recent.empty:
        return pd.DataFrame()

    # ativos hoje = check-in nos últimos 28 dias
    active_ids = set(recent["Cliente Limpo"])
    rows = []
    for student in active_ids:
        r = recent[recent["Cliente Limpo"] == student]
        p = previous[previous["Cliente Limpo"] == student]
        freq_recent = len(r) / 4.0
        freq_prev = len(p) / 4.0
        if freq_prev <= 0:
            continue
        drop_pct = (freq_prev - freq_recent) / freq_prev
        high_to_low = freq_prev >= 2 and freq_recent <= 1
        if drop_pct < drop_threshold and not high_to_low:
            continue
        last_check = r["Data Base"].max()
        # nome mais recente
        nome = (
            r.sort_values("Data Base").iloc[-1]["Cliente"]
            if "Cliente" in r.columns
            else student
        )
        rows.append(
            {
                "Cliente": nome,
                "Cliente Limpo": student,
                "freq_anterior": round(freq_prev, 2),
                "freq_atual": round(freq_recent, 2),
                "queda_pct": drop_pct,
                "dias_desde_ultimo_checkin": int((as_of - last_check).days),
            }
        )
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values(["queda_pct", "dias_desde_ultimo_checkin"], ascending=[False, False])
