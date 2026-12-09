#!/usr/bin/env python3
"""Normalize SFRC franchise folders into versioned Parquet files for Streamlit Cloud.

Usage:
  python scripts/ingest_sfrc_boxes.py
  python scripts/ingest_sfrc_boxes.py --source "/Users/graminholuann/Downloads/SFRC"
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCES = [
    Path("/Users/graminholuann/Downloads/SFRC"),
    Path.home() / "Downloads" / "SFRC",
    ROOT / "data" / "sfrc_raw",
]
OUT_DIR = ROOT / "data" / "boxes"

BOX_DISPLAY_NAMES = {
    "bah": "BAH",
    "cachoeira": "Cachoeira",
    "cachoeirinha": "Cachoeirinha",
    "canoas": "Canoas",
    "cristo": "Cristo",
    "guaiba": "Guaíba",
    "menino deus": "Menino Deus",
    "nh": "NH",
    "passo fundo": "Passo Fundo",
    "pelotas": "Pelotas",
    "petropolis": "Petrópolis",
    "santa cruz": "Santa Cruz",
    "tres figueiras": "Três Figueiras",
    "veraz": "Veraz",
}


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower())
    return value.strip("-")


def box_key_from_folder(folder_name: str) -> str:
    name = folder_name.strip().lower()
    name = re.sub(r"^sfrc\s+", "", name)
    return name


def display_name(folder_name: str) -> str:
    key = box_key_from_folder(folder_name)
    return BOX_DISPLAY_NAMES.get(key, key.title())


def clean_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]
    # Drop empty Unnamed columns from messy exports
    keep = [c for c in df.columns if c and not str(c).lower().startswith("unnamed")]
    return df[keep]


def read_csv_flexible(path: Path) -> pd.DataFrame:
    for encoding in ["utf-8-sig", "utf-8", "latin1", "cp1252"]:
        try:
            df = pd.read_csv(path, sep=None, engine="python", encoding=encoding)
            if df.shape[1] > 1:
                return clean_columns(df)
        except Exception:
            continue
    df = pd.read_csv(path)
    return clean_columns(df)


def read_checkins_html_xls(path: Path) -> pd.DataFrame:
    tables = pd.read_html(path)
    if not tables:
        raise ValueError(f"Nenhuma tabela encontrada em {path}")
    df = clean_columns(tables[0])
    required = {"Cliente", "Programa", "Data Treino", "Data Check-in", "Origem"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Check-ins sem colunas {missing} em {path}")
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


def find_ocupacao_file(box_dir: Path) -> Path | None:
    csvs = [p for p in box_dir.iterdir() if p.is_file() and p.suffix.lower() == ".csv"]
    if not csvs:
        return None
    preferred = []
    for p in csvs:
        name = p.name.lower()
        if "ocup" in name or "corrigido" in name or name.endswith(".csv"):
            preferred.append(p)
    return sorted(preferred or csvs, key=lambda p: p.stat().st_size, reverse=True)[0]


def find_checkins_file(box_dir: Path) -> Path | None:
    candidates = [
        p
        for p in box_dir.iterdir()
        if p.is_file() and p.suffix.lower() in {".xls", ".xlsx", ".html", ".htm"}
        and "check" in p.name.lower()
    ]
    if not candidates:
        candidates = [
            p
            for p in box_dir.iterdir()
            if p.is_file() and p.suffix.lower() in {".xls", ".xlsx", ".html", ".htm"}
        ]
    if not candidates:
        return None
    return sorted(candidates, key=lambda p: p.stat().st_size, reverse=True)[0]


def normalize_aulas(df: pd.DataFrame, box_name: str) -> pd.DataFrame:
    df = clean_columns(df)
    required = ["Programa", "Data", "Horário", "Ocupação", "% de Ocupação"]
    # tolerate Horario without accent
    rename = {}
    for col in df.columns:
        norm = unicodedata.normalize("NFKD", col).encode("ascii", "ignore").decode("ascii").lower()
        if norm in {"horario", "horário"}:
            rename[col] = "Horário"
        if norm in {"% de ocupacao", "% de ocupação", "pct ocupacao"}:
            rename[col] = "% de Ocupação"
        if norm == "ocupacao":
            rename[col] = "Ocupação"
    if rename:
        df = df.rename(columns=rename)

    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"Aulas sem colunas {missing}")

    out = df[required].copy()
    out["Data"] = pd.to_datetime(out["Data"], dayfirst=True, errors="coerce")
    out["Hora"] = extract_hour(out["Horário"])
    parsed = out["Ocupação"].apply(lambda x: pd.Series(parse_occupancy(x)))
    out["Checkins Aula"] = parsed[0]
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
    out["Ocupacao Pct"] = out["Ocupacao Pct"].fillna(
        out["Checkins Aula"] / out["Capacidade Aula"]
    )
    out["Box"] = box_name
    out = out.dropna(subset=["Data"])
    return out


def normalize_checkins(df: pd.DataFrame, box_name: str) -> pd.DataFrame:
    df = clean_columns(df)
    required = ["Cliente", "Programa", "Data Treino", "Data Check-in", "Origem"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"Check-ins sem colunas {missing}")

    out = df[required].copy()
    out["Data Treino"] = pd.to_datetime(out["Data Treino"], dayfirst=True, errors="coerce")
    out["Data Check-in"] = pd.to_datetime(out["Data Check-in"], dayfirst=True, errors="coerce")
    out["Data Base"] = out["Data Treino"].fillna(out["Data Check-in"])
    out["Box"] = box_name
    out = out.dropna(subset=["Data Base"])
    return out


def resolve_source(cli_source: str | None) -> Path:
    if cli_source:
        path = Path(cli_source).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"Pasta fonte não encontrada: {path}")
        return path
    for candidate in DEFAULT_SOURCES:
        if candidate.exists():
            return candidate
    searched = ", ".join(str(p) for p in DEFAULT_SOURCES)
    raise FileNotFoundError(
        "Pasta SFRC não encontrada. Passe --source PATH. Procurado em: " + searched
    )


def ingest_box(box_dir: Path, out_root: Path) -> dict:
    box_name = display_name(box_dir.name)
    box_slug = slugify(box_name)
    ocup_path = find_ocupacao_file(box_dir)
    check_path = find_checkins_file(box_dir)
    if ocup_path is None:
        raise FileNotFoundError(f"Sem CSV de ocupação em {box_dir}")
    if check_path is None:
        raise FileNotFoundError(f"Sem arquivo de check-ins em {box_dir}")

    aulas = normalize_aulas(read_csv_flexible(ocup_path), box_name)
    checkins = normalize_checkins(read_checkins_html_xls(check_path), box_name)

    target = out_root / box_slug
    target.mkdir(parents=True, exist_ok=True)
    aulas_path = target / "aulas.parquet"
    checkins_path = target / "checkins.parquet"
    aulas.to_parquet(aulas_path, index=False)
    checkins.to_parquet(checkins_path, index=False)

    return {
        "slug": box_slug,
        "name": box_name,
        "source_folder": box_dir.name,
        "ocupacao_file": ocup_path.name,
        "checkins_file": check_path.name,
        "aulas_rows": int(len(aulas)),
        "checkins_rows": int(len(checkins)),
        "aulas_min_date": str(aulas["Data"].min().date()) if len(aulas) else None,
        "aulas_max_date": str(aulas["Data"].max().date()) if len(aulas) else None,
        "checkins_min_date": str(checkins["Data Base"].min().date()) if len(checkins) else None,
        "checkins_max_date": str(checkins["Data Base"].max().date()) if len(checkins) else None,
        "aulas_parquet": str(aulas_path.relative_to(ROOT)),
        "checkins_parquet": str(checkins_path.relative_to(ROOT)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest SFRC franchise CSVs/XLS into Parquet")
    parser.add_argument("--source", help="Pasta raiz SFRC com subpastas por box")
    parser.add_argument(
        "--out",
        default=str(OUT_DIR),
        help="Pasta de saída (default: data/boxes)",
    )
    args = parser.parse_args()

    source = resolve_source(args.source)
    out_root = Path(args.out).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    box_dirs = sorted(
        [p for p in source.iterdir() if p.is_dir() and not p.name.startswith(".")],
        key=lambda p: p.name.lower(),
    )
    if not box_dirs:
        raise RuntimeError(f"Nenhuma pasta de box em {source}")

    boxes = []
    errors = []
    for box_dir in box_dirs:
        try:
            info = ingest_box(box_dir, out_root)
            boxes.append(info)
            print(
                f"[ok] {info['name']}: {info['checkins_rows']} checkins, "
                f"{info['aulas_rows']} aulas"
            )
        except Exception as exc:
            errors.append({"folder": box_dir.name, "error": str(exc)})
            print(f"[erro] {box_dir.name}: {exc}")

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": str(source),
        "box_count": len(boxes),
        "boxes": boxes,
        "errors": errors,
    }
    manifest_path = out_root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nManifesto: {manifest_path}")
    print(f"Boxes ok: {len(boxes)} | erros: {len(errors)}")
    return 0 if boxes and not errors else (0 if boxes else 1)


if __name__ == "__main__":
    raise SystemExit(main())
