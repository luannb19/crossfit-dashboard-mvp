#!/usr/bin/env python3
"""Build temporary multi-box Parquet seed from data/*.csv when SFRC is unavailable.

This is only for local/CI smoke tests. Replace with:
  python scripts/ingest_sfrc_boxes.py --source ~/Downloads/SFRC
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "boxes"

# Small demo set so the franchise UI can be exercised without SFRC mounts.
DEMO_BOXES = [
    ("bah", "BAH", 0.92),
    ("canoas", "Canoas", 1.05),
    ("menino-deus", "Menino Deus", 1.12),
    ("petropolis", "Petrópolis", 0.88),
]


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower())
    return value.strip("-")


def read_csv_flexible(path: Path) -> pd.DataFrame:
    for encoding in ["utf-8-sig", "utf-8", "latin1", "cp1252"]:
        try:
            df = pd.read_csv(path, sep=None, engine="python", encoding=encoding)
            if df.shape[1] > 1:
                df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]
                return df
        except Exception:
            continue
    df = pd.read_csv(path)
    df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]
    return df


def parse_occupancy(value):
    value = str(value).strip()
    match = re.search(r"(\d+)\s*/\s*(\d+)", value)
    if match:
        return int(match.group(1)), int(match.group(2))
    number_match = re.search(r"\d+", value)
    if number_match:
        return int(number_match.group(0)), np.nan
    return np.nan, np.nan


def extract_hour(series: pd.Series) -> pd.Series:
    def parse_hour(value):
        if pd.isna(value):
            return np.nan
        match = re.search(r"(\d{1,2})", str(value))
        if not match:
            return np.nan
        hour = int(match.group(1))
        return hour if 0 <= hour <= 23 else np.nan

    return series.apply(parse_hour)


def normalize_aulas(df: pd.DataFrame, box_name: str, scale: float) -> pd.DataFrame:
    rename = {}
    for col in df.columns:
        norm = unicodedata.normalize("NFKD", col).encode("ascii", "ignore").decode("ascii").lower()
        if norm in {"horario"}:
            rename[col] = "Horário"
        if norm in {"% de ocupacao"}:
            rename[col] = "% de Ocupação"
        if norm == "ocupacao":
            rename[col] = "Ocupação"
    if rename:
        df = df.rename(columns=rename)

    out = df[["Programa", "Data", "Horário", "Ocupação", "% de Ocupação"]].copy()
    out["Data"] = pd.to_datetime(out["Data"], dayfirst=True, errors="coerce")
    out["Hora"] = extract_hour(out["Horário"])
    parsed = out["Ocupação"].apply(lambda x: pd.Series(parse_occupancy(x)))
    out["Checkins Aula"] = (parsed[0] * scale).round().clip(lower=0)
    out["Capacidade Aula"] = parsed[1]
    pct = (
        out["% de Ocupação"]
        .astype(str)
        .str.replace("%", "", regex=False)
        .str.replace(",", ".", regex=False)
    )
    out["Ocupacao Pct"] = pd.to_numeric(pct, errors="coerce")
    out["Ocupacao Pct"] = np.where(
        out["Ocupacao Pct"] > 1,
        out["Ocupacao Pct"] / 100.0,
        out["Ocupacao Pct"],
    )
    out["Ocupacao Pct"] = (out["Ocupacao Pct"] * scale).clip(0, 1.2)
    out["Ocupacao Pct"] = out["Ocupacao Pct"].fillna(
        out["Checkins Aula"] / out["Capacidade Aula"]
    )
    out["Box"] = box_name
    return out.dropna(subset=["Data"])


def normalize_checkins(df: pd.DataFrame, box_name: str, client_mask: pd.Series) -> pd.DataFrame:
    out = df.loc[client_mask, ["Cliente", "Programa", "Data Treino", "Data Check-in", "Origem"]].copy()
    out["Data Treino"] = pd.to_datetime(out["Data Treino"], dayfirst=True, errors="coerce")
    out["Data Check-in"] = pd.to_datetime(out["Data Check-in"], dayfirst=True, errors="coerce")
    out["Data Base"] = out["Data Treino"].fillna(out["Data Check-in"])
    out["Box"] = box_name
    return out.dropna(subset=["Data Base"])


def main() -> int:
    checkins_path = ROOT / "data" / "checkins.csv"
    aulas_path = ROOT / "data" / "aulas.csv"
    if not checkins_path.exists() or not aulas_path.exists():
        raise FileNotFoundError("Precisa de data/checkins.csv e data/aulas.csv para o seed")

    checkins_raw = read_csv_flexible(checkins_path)
    aulas_raw = read_csv_flexible(aulas_path)
    clients = (
        checkins_raw["Cliente"].astype(str).str.strip().str.upper().drop_duplicates().sort_values()
    )
    # Deterministic partition of clients across demo boxes.
    buckets = {slug: [] for slug, _, _ in DEMO_BOXES}
    for idx, client in enumerate(clients):
        slug = DEMO_BOXES[idx % len(DEMO_BOXES)][0]
        buckets[slug].append(client)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    boxes = []
    client_upper = checkins_raw["Cliente"].astype(str).str.strip().str.upper()

    for slug, name, scale in DEMO_BOXES:
        selected = set(buckets[slug])
        mask = client_upper.isin(selected)
        aulas = normalize_aulas(aulas_raw, name, scale)
        checkins = normalize_checkins(checkins_raw, name, mask)

        target = OUT_DIR / slug
        target.mkdir(parents=True, exist_ok=True)
        aulas.to_parquet(target / "aulas.parquet", index=False)
        checkins.to_parquet(target / "checkins.parquet", index=False)

        boxes.append(
            {
                "slug": slug,
                "name": name,
                "source_folder": "seed_from_local_csv",
                "ocupacao_file": "data/aulas.csv",
                "checkins_file": "data/checkins.csv",
                "aulas_rows": int(len(aulas)),
                "checkins_rows": int(len(checkins)),
                "aulas_min_date": str(aulas["Data"].min().date()) if len(aulas) else None,
                "aulas_max_date": str(aulas["Data"].max().date()) if len(aulas) else None,
                "checkins_min_date": str(checkins["Data Base"].min().date()) if len(checkins) else None,
                "checkins_max_date": str(checkins["Data Base"].max().date()) if len(checkins) else None,
                "aulas_parquet": f"data/boxes/{slug}/aulas.parquet",
                "checkins_parquet": f"data/boxes/{slug}/checkins.parquet",
            }
        )
        print(f"[seed] {name}: {len(checkins)} checkins, {len(aulas)} aulas")

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "seed_from_local_csv",
        "demo": True,
        "box_count": len(boxes),
        "boxes": boxes,
        "errors": [],
        "note": "Substitua rodando scripts/ingest_sfrc_boxes.py com a pasta SFRC real.",
    }
    (OUT_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Seed escrito em {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
