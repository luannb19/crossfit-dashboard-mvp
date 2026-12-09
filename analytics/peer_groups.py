"""Grupo de boxes parecidas (peers) para benchmark."""

from __future__ import annotations

import numpy as np
import pandas as pd


def nearest_peer_boxes(
    features: pd.DataFrame,
    minha_box: str,
    n: int = 4,
    feature_cols: list[str] | None = None,
) -> pd.DataFrame:
    """Retorna as N boxes mais próximas por distância euclidiana normalizada.

    `features` precisa de coluna Box + métricas numéricas (ex.: alunos_ativos_mes,
    pct_pass, aulas_por_dia).
    """
    feature_cols = feature_cols or [
        c for c in features.columns if c != "Box" and pd.api.types.is_numeric_dtype(features[c])
    ]
    df = features.dropna(subset=feature_cols).copy()
    if minha_box not in set(df["Box"]) or len(df) < 2:
        return pd.DataFrame(columns=["Box", "distancia", "motivo"])

    vals = df[feature_cols].astype(float)
    # z-score
    mu = vals.mean()
    sigma = vals.std().replace(0, 1)
    norm = (vals - mu) / sigma
    norm.index = df["Box"].values

    target = norm.loc[minha_box]
    dists = []
    for box in norm.index:
        if box == minha_box:
            continue
        delta = norm.loc[box] - target
        dist = float(np.sqrt((delta**2).sum()))
        # motivo: top 2 features mais próximas em valor absoluto original
        diffs = (df.set_index("Box").loc[box, feature_cols] - df.set_index("Box").loc[minha_box, feature_cols]).abs()
        closest_feats = diffs.sort_values().head(2).index.tolist()
        motivo = ", ".join(
            f"{f}≈{df.set_index('Box').loc[box, f]:.1f}" for f in closest_feats
        )
        dists.append({"Box": box, "distancia": dist, "motivo": motivo})

    out = pd.DataFrame(dists).sort_values("distancia").head(n)
    return out.reset_index(drop=True)


def peer_benchmark_metrics(
    metrics: pd.DataFrame,
    minha_box: str,
    peer_boxes: list[str],
    metric_cols: list[str],
) -> pd.DataFrame:
    """Compara Minha box vs mediana dos pares nas métricas escolhidas."""
    df = metrics.set_index("Box")
    if minha_box not in df.index:
        return pd.DataFrame()
    peers = [b for b in peer_boxes if b in df.index]
    rows = []
    for col in metric_cols:
        if col not in df.columns:
            continue
        my = df.loc[minha_box, col]
        peer_med = df.loc[peers, col].median() if peers else np.nan
        rows.append(
            {
                "metrica": col,
                "minha_box": my,
                "mediana_pares": peer_med,
                "delta": my - peer_med if pd.notna(my) and pd.notna(peer_med) else np.nan,
            }
        )
    return pd.DataFrame(rows)
