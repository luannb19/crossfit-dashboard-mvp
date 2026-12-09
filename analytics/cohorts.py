"""Coortes de novos alunos, sobrevivência e conversão experimental."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from analytics.student_base import active_students_by_month, first_seen_by_student

_EXPERIMENTAL_TAG_RE = re.compile(
    r"[\s\-]*[\[\(\{]?\s*(?:AULA\s+)?EXPERIMENTAL\s*[\]\)\}]?",
    re.IGNORECASE,
)
_PARTNER_TAG_RE = re.compile(
    r"\b(?:GYMPASS|WELLHUB|TOTAL\s*PASS|TOTALPASS)\b",
    re.IGNORECASE,
)


def is_experimental_name(name: str) -> bool:
    return "experimental" in str(name or "").lower()


def strip_experimental_tag(name: str) -> str:
    s = _EXPERIMENTAL_TAG_RE.sub(" ", str(name or ""))
    return re.sub(r"\s+", " ", s).strip(" -_*#")


def cohort_person_key(cliente: str) -> str:
    """Chave estável para ligar experimental ↔ aluno (sem tags de Pass/experimental)."""
    s = strip_experimental_tag(cliente).upper()
    s = _PARTNER_TAG_RE.sub(" ", s)
    s = re.sub(r"[^A-Z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _ensure_month(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "Mês" not in out.columns:
        out["Mês"] = (
            pd.to_datetime(out["Data Base"], errors="coerce")
            .dt.to_period("M")
            .dt.to_timestamp()
        )
    return out


def _month_complete(month, data_max) -> bool:
    if month is None or pd.isna(month) or data_max is None or pd.isna(data_max):
        return False
    month = pd.Timestamp(month).to_period("M").to_timestamp()
    data_max = pd.Timestamp(data_max).normalize()
    month_end = (month + pd.offsets.MonthEnd(0)).normalize()
    return data_max >= month_end


def prepare_cohort_checkins(checkins: pd.DataFrame, tipo: str = "Sem experimentais") -> pd.DataFrame:
    """Filtra check-ins segundo o tipo de aluno novo da coorte.

    - Todos: sem filtro
    - Sem experimentais: só check-ins sem 'experimental' no nome
      (entrada = 1º check-in não experimental)
    - Só contrato / Só Pass: usa Origem Grupo já classificada no app
    """
    tmp = checkins.copy()
    if tmp.empty:
        return tmp

    if tipo == "Sem experimentais":
        if "Cliente" in tmp.columns:
            tmp = tmp[~tmp["Cliente"].map(is_experimental_name)].copy()
        return tmp

    if tipo == "Só contrato":
        if "Origem Grupo" in tmp.columns:
            tmp = tmp[tmp["Origem Grupo"] == "Contrato Box"].copy()
        return tmp

    if tipo == "Só Pass":
        if "Origem Grupo" in tmp.columns:
            tmp = tmp[tmp["Origem Grupo"].isin(["Gympass", "Total Pass"])].copy()
        return tmp

    # Todos
    return tmp


def cohort_activity_matrix(
    checkins: pd.DataFrame,
    max_offset: int = 6,
    data_max=None,
    include_partial_month: bool = False,
) -> pd.DataFrame:
    """Heatmap-ready: % da coorte ativo em M+0..M+max_offset.

    Descarta o primeiro mês da base de cada box (todos pareceriam novos).
    Células cujo mês M+k ainda não terminou (ou é o mês parcial atual) ficam
    com pct_ativo = NaN — nunca 0% por falta de observação.
    """
    tmp = _ensure_month(checkins)
    if tmp.empty:
        return pd.DataFrame()

    if data_max is None and "Data Base" in tmp.columns:
        data_max = pd.to_datetime(tmp["Data Base"], errors="coerce").max()

    first_seen = first_seen_by_student(tmp)
    box_first = tmp.groupby("Box")["Mês"].min().to_dict()
    first_seen = first_seen[
        first_seen.apply(
            lambda r: pd.Timestamp(r["mes_entrada"]) != pd.Timestamp(box_first[r["Box"]]),
            axis=1,
        )
    ]
    if first_seen.empty:
        return pd.DataFrame()

    # Coortes cujo próprio mês de entrada ainda é parcial: opcionalmente excluir
    if not include_partial_month:
        first_seen = first_seen[
            first_seen["mes_entrada"].map(lambda m: _month_complete(m, data_max))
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
            observed = _month_complete(target, data_max)
            if observed:
                active = active_sets.get((box, target), set())
                ativos = len(cohort & active)
                pct = ativos / len(cohort)
            else:
                ativos = np.nan
                pct = np.nan
            rows.append(
                {
                    "Box": box,
                    "coorte": cohort_month,
                    "offset": offset,
                    "tamanho_coorte": len(cohort),
                    "ativos": ativos,
                    "pct_ativo": pct,
                    "observado": observed,
                }
            )
    return pd.DataFrame(rows)


def cohort_retention_summary(
    matrix: pd.DataFrame, offset: int = 3
) -> pd.DataFrame:
    """% ativo em M+offset por box (média ponderada; só coortes que completaram o mês)."""
    cols = ["Box", "pct_ativo", "coortes", "alunos"]
    if matrix.empty:
        return pd.DataFrame(columns=cols)
    sub = matrix[matrix["offset"] == offset].copy()
    if "observado" in sub.columns:
        sub = sub[sub["observado"]]
    else:
        sub = sub[sub["pct_ativo"].notna()]
    if sub.empty:
        return pd.DataFrame(columns=cols)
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
    """Curva ponderada de % ativo por offset (só células já observadas)."""
    cols = ["offset", "media", "mediana", "p25", "p75", "coortes", "alunos"]
    if matrix.empty:
        return pd.DataFrame(columns=cols)
    work = matrix.copy()
    if "observado" in work.columns:
        work = work[work["observado"]]
    else:
        work = work[work["pct_ativo"].notna()]
    if work.empty:
        return pd.DataFrame(columns=cols)

    rows = []
    for offset, g in work.groupby("offset"):
        w = g["tamanho_coorte"]
        media = np.average(g["pct_ativo"], weights=w) if w.sum() else np.nan
        rows.append(
            {
                "offset": int(offset),
                "media": media,
                "mediana": g["pct_ativo"].median(),
                "p25": g["pct_ativo"].quantile(0.25),
                "p75": g["pct_ativo"].quantile(0.75),
                "coortes": int(len(g)),
                "alunos": int(w.sum()),
            }
        )
    return pd.DataFrame(rows).sort_values("offset")


def experimental_to_student_conversion(
    checkins: pd.DataFrame,
    window_days: int = 30,
) -> pd.DataFrame:
    """Taxa experimental → aluno (check-in não experimental em até `window_days`).

    Mês = mês do 1º check-in experimental da pessoa na box.
    """
    cols = [
        "Box",
        "Mês",
        "experimentais",
        "convertidos",
        "taxa_conversao",
    ]
    if checkins.empty or "Cliente" not in checkins.columns:
        return pd.DataFrame(columns=cols)

    tmp = checkins.copy()
    tmp["Data Base"] = pd.to_datetime(tmp["Data Base"], errors="coerce")
    tmp = tmp.dropna(subset=["Data Base", "Box", "Cliente"])
    tmp["is_exp"] = tmp["Cliente"].map(is_experimental_name)
    tmp["person_key"] = tmp["Cliente"].map(cohort_person_key)
    tmp = tmp[tmp["person_key"].astype(bool)]
    if tmp.empty:
        return pd.DataFrame(columns=cols)

    exp = (
        tmp[tmp["is_exp"]]
        .groupby(["Box", "person_key"], as_index=False)["Data Base"]
        .min()
        .rename(columns={"Data Base": "data_exp"})
    )
    non = (
        tmp[~tmp["is_exp"]]
        .groupby(["Box", "person_key"], as_index=False)["Data Base"]
        .min()
        .rename(columns={"Data Base": "data_aluno"})
    )
    if exp.empty:
        return pd.DataFrame(columns=cols)

    merged = exp.merge(non, on=["Box", "person_key"], how="left")
    delta = (merged["data_aluno"] - merged["data_exp"]).dt.days
    merged["convertido"] = delta.notna() & (delta >= 0) & (delta <= window_days)
    merged["Mês"] = merged["data_exp"].dt.to_period("M").dt.to_timestamp()

    out = (
        merged.groupby(["Box", "Mês"], as_index=False)
        .agg(
            experimentais=("person_key", "size"),
            convertidos=("convertido", "sum"),
        )
    )
    out["convertidos"] = out["convertidos"].astype(int)
    out["taxa_conversao"] = np.where(
        out["experimentais"] > 0,
        out["convertidos"] / out["experimentais"],
        np.nan,
    )
    return out.sort_values(["Box", "Mês"])
