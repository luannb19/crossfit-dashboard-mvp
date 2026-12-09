import json
import re
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import franchise_extra_tabs as extra_tabs
from analytics.peer_groups import nearest_peer_boxes

VALID_PASSWORDS = ["superforce123", "admin123"]
BOXES_DIR = Path("data") / "boxes"


def get_valid_passwords():
    """Prefer Streamlit Cloud secrets when available."""
    try:
        if "passwords" in st.secrets:
            value = st.secrets["passwords"]
            if isinstance(value, str):
                return [value]
            return list(value)
        if "password" in st.secrets:
            return [str(st.secrets["password"])]
    except Exception:
        pass
    return VALID_PASSWORDS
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


def check_login():
    if "logged_in" not in st.session_state:
        st.session_state.logged_in = False

    if st.session_state.logged_in:
        return True

    st.title("Login")
    password = st.text_input("Senha", type="password")
    if st.button("Entrar"):
        if password in get_valid_passwords():
            st.session_state.logged_in = True
            st.rerun()
        st.error("Senha incorreta")
    st.stop()


st.set_page_config(
    page_title="Comparativo Franquias SFRC",
    layout="wide",
    initial_sidebar_state="expanded",
)
check_login()
st.title("Comparativo de Franquias SFRC")
st.caption(
    "Performance entre boxes: retenção, check-ins/dia e horários — sem aquisição neste MVP."
)


def format_pct(value):
    """Percentual com 1 casa decimal (pt-BR)."""
    if pd.isna(value) or value is None:
        return "-"
    return f"{value * 100:.1f}%".replace(".", ",")


def format_num(value, decimals=1):
    """Número com separador de milhar no padrão brasileiro."""
    if pd.isna(value) or value is None:
        return "-"
    if decimals == 0:
        return f"{int(round(value)):,}".replace(",", ".")
    formatted = f"{value:,.{decimals}f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def is_complete_month(month, data_max) -> bool:
    """Mês completo se a data máxima REAL dos dados for >= último dia do mês."""
    if month is None or pd.isna(month) or data_max is None or pd.isna(data_max):
        return False
    month = pd.Timestamp(month).to_period("M").to_timestamp()
    data_max = pd.Timestamp(data_max).normalize()
    month_end = (month + pd.offsets.MonthEnd(0)).normalize()
    return data_max >= month_end


def last_complete_month(months, data_max):
    """Último mês completo dentro de uma coleção de meses."""
    months = pd.to_datetime(pd.Series(list(months)), errors="coerce").dropna().sort_values()
    complete = [m for m in months if is_complete_month(m, data_max)]
    if not complete:
        return None
    return pd.Timestamp(complete[-1])


def filter_future_checkins(df: pd.DataFrame, today=None):
    """Descarta check-ins com data > hoje (agendamentos). Retorna (df_limpo, descartes_por_box)."""
    if today is None:
        today = pd.Timestamp(date.today())
    else:
        today = pd.Timestamp(today).normalize()
    if df.empty or "Data Base" not in df.columns:
        return df.copy(), pd.DataFrame(columns=["Box", "linhas_futuras_descartadas"])
    future_mask = df["Data Base"] > today
    discarded = (
        df.loc[future_mask]
        .groupby("Box")
        .size()
        .rename("linhas_futuras_descartadas")
        .reset_index()
        if future_mask.any()
        else pd.DataFrame(columns=["Box", "linhas_futuras_descartadas"])
    )
    return df.loc[~future_mask].copy(), discarded


def occupancy_coverage(aulas_df: pd.DataFrame) -> pd.DataFrame:
    """Cobertura de ocupação por box: min/max, dias com aula, aulas/dia média."""
    if aulas_df.empty:
        return pd.DataFrame(
            columns=[
                "Box",
                "data_min",
                "data_max",
                "dias_com_aula",
                "aulas_total",
                "aulas_por_dia_media",
                "meses_cobertura",
                "cobertura_fraca",
            ]
        )
    tmp = aulas_df.dropna(subset=["Data"]).copy()
    rows = []
    for box_name, g in tmp.groupby("Box"):
        dmin = g["Data"].min()
        dmax = g["Data"].max()
        dias = g["Data"].dt.normalize().nunique()
        aulas_total = len(g)
        aulas_por_dia = aulas_total / dias if dias else np.nan
        if pd.notna(dmin) and pd.notna(dmax):
            meses = (dmax.to_period("M") - dmin.to_period("M")).n + 1
        else:
            meses = 0
        fraca = (meses < 6) or (pd.notna(aulas_por_dia) and aulas_por_dia < 5)
        rows.append(
            {
                "Box": box_name,
                "data_min": dmin,
                "data_max": dmax,
                "dias_com_aula": int(dias),
                "aulas_total": int(aulas_total),
                "aulas_por_dia_media": round(aulas_por_dia, 2) if pd.notna(aulas_por_dia) else np.nan,
                "meses_cobertura": int(meses),
                "cobertura_fraca": bool(fraca),
            }
        )
    return pd.DataFrame(rows)


def synthesize_saturday_classes_from_checkins(checkins_df: pd.DataFrame) -> pd.DataFrame:
    """Gera aulas sintéticas de sábado a partir de TREINO DE SÁBADO / HYROX DE SÁBADO.

    Usado quando o arquivo de ocupação subconta sábados. Sem capacidade → Ocupacao Pct NaN.
    """
    if checkins_df.empty:
        return pd.DataFrame()
    prog = checkins_df["Programa"].map(normalize_program)
    mask = prog.isin({"TREINO DE SÁBADO", "TREINO DE SABADO", "HYROX DE SÁBADO", "HYROX DE SABADO"})
    sab = checkins_df.loc[mask].copy()
    if sab.empty:
        return pd.DataFrame()
    sab["Data Check-in"] = pd.to_datetime(sab["Data Check-in"], errors="coerce")
    sab["Data"] = pd.to_datetime(sab["Data Base"], errors="coerce").dt.normalize()
    sab = sab[sab["Data"].dt.day_of_week == 5]
    if sab.empty:
        return pd.DataFrame()
    sab["Hora"] = sab["Data Check-in"].dt.hour
    sab["Hora"] = sab["Hora"].fillna(9).astype(int)
    grouped = (
        sab.groupby(["Box", "Data", "Hora", "Programa"], as_index=False)
        .size()
        .rename(columns={"size": "Checkins Aula"})
    )
    grouped["Capacidade Aula"] = np.nan
    grouped["Ocupacao Pct"] = np.nan
    grouped["Ocupação"] = grouped["Checkins Aula"].astype(str) + "/?"
    grouped["% de Ocupação"] = np.nan
    grouped["Horário"] = grouped["Hora"].map(lambda h: f"{h:02d}:00 - {h+1:02d}:00")
    grouped["Dia Semana EN"] = "Saturday"
    grouped["Dia Semana"] = "Sábado"
    grouped["Semana"] = week_start(grouped["Data"])
    grouped["Mês"] = month_start(grouped["Data"])
    return grouped


_PARTNER_SUFFIX_RE = re.compile(
    r"""
    [\s\-\*_#]*          # separators before the tag
    [\(\[]?              # optional opening bracket
    (?:
        GYMPASS(?:\s*(?:SILVER|GOLD|LIGHT|\+))?
        | WELLHUB
        | TOTAL\s*PASS
    )
    [\)\]]?              # optional closing bracket
    (?:\s*\+)?           # trailing plus
    [\s\d]*              # trailing spaces / CPF digits sometimes glued
    $
    """,
    re.IGNORECASE | re.VERBOSE,
)


def clean_client_name(name):
    """Normaliza nome e remove sufixos Gympass/Total Pass/Wellhub para dedupe."""
    name = str(name).strip()
    # Remove tags repetidas no fim: " - GYMPASS", "(GYMPASS)", "GYMPASS+", "TOTALPASS]" etc.
    prev = None
    while prev != name:
        prev = name
        name = _PARTNER_SUFFIX_RE.sub("", name).rstrip(" -_*#")
    name = re.sub(r"\s+", " ", name)
    return name.strip().upper()


def classify_origin_from_name_and_origin(row):
    """Separa contrato da box de Gympass/Total Pass/Wellhub.

    Detecta a tag **em qualquer lugar** do nome (não só no final exato),
    cobrindo variantes como `(GYMPASS)`, `GYMPASS+`, `GYMPASS SILVER`,
    `TOTALPASS)`, etc. — que o endswith antigo classificava errado como Contrato Box.
    """
    name = str(row.get("Cliente", "")).strip().upper()
    origem = str(row.get("Origem", "")).strip().upper()
    blob = f"{name} {origem}"

    if "GYMPASS" in blob or "WELLHUB" in blob:
        return "Gympass"

    if "TOTAL PASS" in blob or "TOTALPASS" in blob.replace(" ", ""):
        return "Total Pass"

    return "Contrato Box"


def week_start(date_series):
    return date_series - pd.to_timedelta(date_series.dt.day_of_week, unit="D")


def month_start(date_series):
    return date_series.dt.to_period("M").dt.to_timestamp()


COLOR_MINHA_BOX = "#C45C26"
COLOR_REDE = "#1F4E79"
COLOR_OTHER = "#B0B0B0"
COLOR_GRID = "#EEEEEE"

FRANCHISE_PLOTLY_TEMPLATE = go.layout.Template(
    layout=go.Layout(
        font=dict(family="Inter, Helvetica, Arial, sans-serif", size=13, color="#222222"),
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        title=dict(x=0, xanchor="left", font=dict(size=16)),
        hovermode="x unified",
        margin=dict(l=40, r=20, t=50, b=40),
        xaxis=dict(
            showgrid=True,
            gridcolor=COLOR_GRID,
            zeroline=False,
            showline=False,
        ),
        yaxis=dict(
            showgrid=True,
            gridcolor=COLOR_GRID,
            zeroline=False,
            showline=False,
        ),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
    )
)


def apply_franchise_plotly_theme(fig):
    fig.update_layout(template=FRANCHISE_PLOTLY_TEMPLATE)
    return fig


def style_box_traces(fig, minha_box: str, rede_trace_names=None):
    """Destaca Minha box; demais traces em cinza claro. Linhas de rede ficam tracejadas."""
    rede_trace_names = set(rede_trace_names or {"Média rede", "Mediana rede", "Rede"})
    for tr in fig.data:
        name = str(getattr(tr, "name", "") or "")
        if name == minha_box or name.startswith(f"{minha_box} ") or name.startswith(
            f"{minha_box} ("
        ):
            fig.update_traces(
                selector=dict(name=tr.name),
                line=dict(color=COLOR_MINHA_BOX, width=3.5),
                marker=dict(color=COLOR_MINHA_BOX),
                opacity=1.0,
            )
        elif name in rede_trace_names or "rede" in name.lower() or name == "Média rede":
            fig.update_traces(
                selector=dict(name=tr.name),
                line=dict(color=COLOR_REDE, width=2.5, dash="dash"),
                opacity=1.0,
            )
        else:
            fig.update_traces(
                selector=dict(name=tr.name),
                line=dict(color=COLOR_OTHER, width=1.2),
                marker=dict(color=COLOR_OTHER),
                opacity=0.35,
            )
    return fig


def style_period_line(fig, periods, kind="month"):
    periods = pd.to_datetime(pd.Series(periods), errors="coerce").dropna().sort_values()
    apply_franchise_plotly_theme(fig)
    if periods.empty:
        return fig
    if kind == "month":
        pad = pd.DateOffset(months=1)
        tickformat = "%b %Y"
        dtick = "M1"
    else:
        pad = pd.Timedelta(days=7)
        tickformat = "%d/%m/%Y"
        dtick = None
    xaxis = {
        "type": "date",
        "tickformat": tickformat,
        "ticklabelmode": "period",
        "range": [
            (periods.min() - pad).to_pydatetime(),
            (periods.max() + pad).to_pydatetime(),
        ],
    }
    if dtick is not None:
        xaxis["dtick"] = dtick
    fig.update_xaxes(**xaxis)
    fig.update_traces(mode="lines+markers")
    return fig


@st.cache_data
def load_manifest():
    path = BOXES_DIR / "manifest.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


@st.cache_data
def load_all_boxes():
    manifest = load_manifest()
    if not manifest or not manifest.get("boxes"):
        return pd.DataFrame(), pd.DataFrame(), manifest

    aulas_frames = []
    checkins_frames = []
    for box in manifest["boxes"]:
        aulas_path = Path(box["aulas_parquet"])
        checkins_path = Path(box["checkins_parquet"])
        if not aulas_path.exists() or not checkins_path.exists():
            continue
        aulas = pd.read_parquet(aulas_path)
        checkins = pd.read_parquet(checkins_path)
        aulas["Box"] = box["name"]
        checkins["Box"] = box["name"]
        aulas_frames.append(aulas)
        checkins_frames.append(checkins)

    aulas = pd.concat(aulas_frames, ignore_index=True) if aulas_frames else pd.DataFrame()
    checkins = (
        pd.concat(checkins_frames, ignore_index=True) if checkins_frames else pd.DataFrame()
    )
    return aulas, checkins, manifest


def retention_monthly_cohort(df):
    """Retenção clássica mês a mês.

    Dos alunos que treinaram no mês anterior (M-1), qual % voltou no mês atual (M).
    """
    rows = []
    periods = sorted(df["Mês"].dropna().unique())
    for period in periods:
        previous_period = (pd.Timestamp(period) - pd.DateOffset(months=1)).to_period(
            "M"
        ).to_timestamp()
        current_df = df[df["Mês"] == period]
        previous_df = df[df["Mês"] == previous_period]
        if current_df.empty or previous_df.empty:
            continue

        current_students = set(current_df["Cliente Limpo"])
        previous_students = set(previous_df["Cliente Limpo"])
        if not previous_students:
            continue

        retained = previous_students.intersection(current_students)
        rate = len(retained) / len(previous_students)
        rows.append(
            {
                "periodo": period,
                "alunos_base": len(previous_students),
                "alunos_periodo": len(current_students),
                "alunos_retidos": len(retained),
                "retencao": rate,
            }
        )
    return pd.DataFrame(rows)


def retention_by_hyrox_exposure(df: pd.DataFrame) -> pd.DataFrame:
    """Retenção NA BOX em M+1, separando quem fez Hyrox em M (>=1 check-in) vs quem não fez.

    Ambos os grupos são medidos pela volta à box em qualquer modalidade.
    """
    if df.empty or "Programa" not in df.columns:
        return pd.DataFrame(
            columns=[
                "Box",
                "periodo",
                "grupo",
                "alunos_base",
                "alunos_retidos",
                "retencao",
            ]
        )
    tmp = df.copy()
    if "Mês" not in tmp.columns:
        tmp["Mês"] = month_start(pd.to_datetime(tmp["Data Base"], errors="coerce"))
    tmp["is_hyrox"] = tmp["Programa"].map(is_hyrox_program)

    student_month = (
        tmp.groupby(["Box", "Mês", "Cliente Limpo"], as_index=False)
        .agg(fez_hyrox=("is_hyrox", "max"))
    )
    rows = []
    for box_name, box_sm in student_month.groupby("Box"):
        periods = sorted(box_sm["Mês"].dropna().unique())
        for period in periods:
            next_period = (pd.Timestamp(period) + pd.DateOffset(months=1)).to_period(
                "M"
            ).to_timestamp()
            cur = box_sm[box_sm["Mês"] == period]
            nxt = box_sm[box_sm["Mês"] == next_period]
            if cur.empty or nxt.empty:
                continue
            next_students = set(nxt["Cliente Limpo"])
            for fez, label in [(True, "Fez Hyrox"), (False, "Não fez Hyrox")]:
                base = set(cur.loc[cur["fez_hyrox"] == fez, "Cliente Limpo"])
                if not base:
                    continue
                retained = base & next_students
                rows.append(
                    {
                        "Box": box_name,
                        "periodo": period,
                        "grupo": label,
                        "alunos_base": len(base),
                        "alunos_retidos": len(retained),
                        "retencao": len(retained) / len(base),
                    }
                )
    return pd.DataFrame(rows)


CORE_PROGRAM_PATTERNS = (
    r"^CROSSFIT",
    r"^CROSS$",
    r"^CROSS LIGHT$",
    r"^CROSSLIGHT$",
    r"^CROSSKIDS$",
    r"^CROSSFIT KIDS$",
)


def normalize_program(value: str) -> str:
    return str(value).strip().upper()


def is_hyrox_program(value: str) -> bool:
    return "HYROX" in normalize_program(value)


def is_core_program(value: str) -> bool:
    prog = normalize_program(value)
    return any(re.match(pat, prog) for pat in CORE_PROGRAM_PATTERNS)


def hyrox_go_live_month(box_df: pd.DataFrame, min_monthly_checkins: int = 10):
    """Primeiro mês com volume mínimo de Hyrox = go-live da box."""
    hy = box_df[box_df["Programa"].map(is_hyrox_program)].copy()
    if hy.empty:
        return None
    monthly = hy.groupby("Mês").size()
    eligible = monthly[monthly >= min_monthly_checkins]
    if eligible.empty:
        return None
    return pd.Timestamp(eligible.index.min())


def brazilian_holiday_dates(years):
    """Lista fixa e superficial de feriados nacionais BR (sem biblioteca externa)."""
    fixed = []
    for year in years:
        fixed.extend(
            [
                pd.Timestamp(year=year, month=1, day=1),
                pd.Timestamp(year=year, month=4, day=21),
                pd.Timestamp(year=year, month=5, day=1),
                pd.Timestamp(year=year, month=9, day=7),
                pd.Timestamp(year=year, month=10, day=12),
                pd.Timestamp(year=year, month=11, day=2),
                pd.Timestamp(year=year, month=11, day=15),
                pd.Timestamp(year=year, month=11, day=20),
                pd.Timestamp(year=year, month=12, day=25),
            ]
        )
    # Datas móveis aproximadas mais comuns no intervalo do dataset.
    movable = [
        pd.Timestamp("2024-02-12"),  # Carnaval
        pd.Timestamp("2024-02-13"),
        pd.Timestamp("2024-03-29"),  # Sexta Santa
        pd.Timestamp("2024-05-30"),  # Corpus Christi
        pd.Timestamp("2025-03-03"),
        pd.Timestamp("2025-03-04"),
        pd.Timestamp("2025-04-18"),
        pd.Timestamp("2025-06-19"),
        pd.Timestamp("2026-02-16"),
        pd.Timestamp("2026-02-17"),
        pd.Timestamp("2026-04-03"),
        pd.Timestamp("2026-06-04"),
    ]
    return set(d.normalize() for d in fixed + movable)


def count_hyrox_primary_students(
    df: pd.DataFrame,
    threshold: float = 0.60,
    min_checkins_mes: int = 3,
) -> pd.DataFrame:
    """Média mensal de alunos com share Hyrox >= threshold.

    O share é calculado **dentro de cada mês** (não no período inteiro),
    e depois tiramos a média dos meses. Assim evitamos somar a base
    acumulada de 1–2 anos e parecer que a box tem centenas de alunos Hyrox.

    Inclui Contrato Box + Gympass + Total Pass. Para não inflar com visita
    única, só conta quem teve >= min_checkins_mes check-ins no mês
    (default 3 ≡ total_checkins > 2).
    O "último mês" é o último mês **completo** no recorte (ignora mês parcial).
    """
    empty_cols = [
        "Box",
        "alunos_hyrox_primarios",
        "alunos_hyrox_ultimo_mes",
        "alunos_box_ultimo_mes",
        "alunos_contrato_ultimo_mes",
        "alunos_gympass_ultimo_mes",
        "alunos_totalpass_ultimo_mes",
        "pct_hyrox_periodo",
    ]
    if df.empty:
        return pd.DataFrame(columns=empty_cols)

    tmp = df.copy()
    if "Origem Grupo" not in tmp.columns:
        tmp["Origem Grupo"] = tmp.apply(classify_origin_from_name_and_origin, axis=1)
    if "Mês" not in tmp.columns:
        tmp["Mês"] = month_start(pd.to_datetime(tmp["Data Base"], errors="coerce"))
    tmp = tmp.dropna(subset=["Mês", "Cliente Limpo"]).copy()
    if tmp.empty:
        return pd.DataFrame(columns=empty_cols)

    tmp["is_hyrox"] = tmp["Programa"].map(is_hyrox_program)

    by_origin = (
        tmp.groupby(["Box", "Mês", "Cliente Limpo", "Origem Grupo"], dropna=False)
        .agg(
            total_checkins=("is_hyrox", "size"),
            hyrox_checkins=("is_hyrox", "sum"),
        )
        .reset_index()
        .sort_values("total_checkins", ascending=False)
    )
    # Consolida pessoa no mês; origem = a com mais check-ins.
    by_student_month = (
        by_origin.groupby(["Box", "Mês", "Cliente Limpo"], as_index=False)
        .agg(
            total_checkins=("total_checkins", "sum"),
            hyrox_checkins=("hyrox_checkins", "sum"),
            **{"Origem Grupo": ("Origem Grupo", "first")},
        )
    )
    by_student_month = by_student_month[
        by_student_month["total_checkins"] >= min_checkins_mes
    ].copy()
    if by_student_month.empty:
        return pd.DataFrame(columns=empty_cols)

    by_student_month["share_hyrox"] = (
        by_student_month["hyrox_checkins"] / by_student_month["total_checkins"]
    )
    primary_month = by_student_month[
        by_student_month["share_hyrox"] >= threshold
    ]
    monthly_hyrox = (
        primary_month.groupby(["Box", "Mês"])["Cliente Limpo"]
        .nunique()
        .rename("alunos_hyrox_mes")
        .reset_index()
    )
    monthly_total = (
        by_student_month.groupby(["Box", "Mês"])["Cliente Limpo"]
        .nunique()
        .rename("alunos_box_mes")
        .reset_index()
    )
    monthly_origin = (
        by_student_month.groupby(["Box", "Mês", "Origem Grupo"])["Cliente Limpo"]
        .nunique()
        .unstack(fill_value=0)
        .reset_index()
    )
    for col in ["Contrato Box", "Gympass", "Total Pass"]:
        if col not in monthly_origin.columns:
            monthly_origin[col] = 0

    monthly_counts = monthly_total.merge(
        monthly_hyrox, on=["Box", "Mês"], how="left"
    ).merge(
        monthly_origin[
            ["Box", "Mês", "Contrato Box", "Gympass", "Total Pass"]
        ],
        on=["Box", "Mês"],
        how="left",
    )
    monthly_counts["alunos_hyrox_mes"] = (
        monthly_counts["alunos_hyrox_mes"].fillna(0).astype(int)
    )
    for col in ["Contrato Box", "Gympass", "Total Pass"]:
        monthly_counts[col] = monthly_counts[col].fillna(0).astype(int)
    monthly_counts["pct_hyrox_mes"] = np.where(
        monthly_counts["alunos_box_mes"] > 0,
        monthly_counts["alunos_hyrox_mes"] / monthly_counts["alunos_box_mes"],
        np.nan,
    )

    # Último mês completo: data máxima REAL do recorte >= último dia do mês.
    data_max_hyrox = pd.Timestamp(tmp["Data Base"].max())
    monthly_counts["mes_completo"] = monthly_counts["Mês"].map(
        lambda m: is_complete_month(m, data_max_hyrox)
    )

    summary = (
        monthly_counts.groupby("Box")
        .agg(
            alunos_hyrox_primarios=("alunos_hyrox_mes", "mean"),
            pct_hyrox_periodo=("pct_hyrox_mes", "mean"),
        )
        .reset_index()
    )

    last_rows = []
    for box_name, group in monthly_counts.groupby("Box"):
        group = group.sort_values("Mês")
        complete = group[group["mes_completo"]]
        chosen = complete.iloc[-1] if not complete.empty else group.iloc[-1]
        last_rows.append(
            {
                "Box": box_name,
                "alunos_hyrox_ultimo_mes": int(chosen["alunos_hyrox_mes"]),
                "alunos_box_ultimo_mes": int(chosen["alunos_box_mes"]),
                "alunos_contrato_ultimo_mes": int(chosen["Contrato Box"]),
                "alunos_gympass_ultimo_mes": int(chosen["Gympass"]),
                "alunos_totalpass_ultimo_mes": int(chosen["Total Pass"]),
            }
        )
    last_by_box = pd.DataFrame(last_rows)
    summary = summary.merge(last_by_box, on="Box", how="left")
    summary["alunos_hyrox_primarios"] = summary["alunos_hyrox_primarios"].round(1)
    int_cols = [
        "alunos_hyrox_ultimo_mes",
        "alunos_box_ultimo_mes",
        "alunos_contrato_ultimo_mes",
        "alunos_gympass_ultimo_mes",
        "alunos_totalpass_ultimo_mes",
    ]
    for col in int_cols:
        summary[col] = summary[col].fillna(0).astype(int)
    return summary


aulas_all, checkins_all, manifest = load_all_boxes()

if aulas_all.empty or checkins_all.empty:
    st.error(
        "Nenhum dado de boxes encontrado em data/boxes/. "
        "Rode `python scripts/ingest_sfrc_boxes.py --source ~/Downloads/SFRC` "
        "ou `python scripts/seed_boxes_from_local_csv.py`."
    )
    st.stop()

if manifest and manifest.get("demo"):
    st.warning(
        "Dados atuais são seed de demonstração (partir dos CSVs locais). "
        "Para as 14 boxes reais, rode o ingest SFRC e faça push dos Parquets."
    )

# Prep
checkins_all = checkins_all.copy()
aulas_all = aulas_all.copy()
checkins_all["Data Base"] = pd.to_datetime(checkins_all["Data Base"], errors="coerce")
aulas_all["Data"] = pd.to_datetime(aulas_all["Data"], errors="coerce")
checkins_all = checkins_all.dropna(subset=["Data Base", "Box"])
aulas_all = aulas_all.dropna(subset=["Data", "Box"])

# 1b) Agendamentos futuros não são presença
TODAY = pd.Timestamp(date.today()).normalize()
checkins_all, future_discarded_by_box = filter_future_checkins(checkins_all, today=TODAY)

checkins_all["Cliente Limpo"] = checkins_all["Cliente"].apply(clean_client_name)
checkins_all["Origem Grupo"] = checkins_all.apply(
    classify_origin_from_name_and_origin, axis=1
)
checkins_all["Semana"] = week_start(checkins_all["Data Base"])
checkins_all["Mês"] = month_start(checkins_all["Data Base"])
checkins_all["Dia"] = checkins_all["Data Base"].dt.normalize()
aulas_all["Semana"] = week_start(aulas_all["Data"])
aulas_all["Mês"] = month_start(aulas_all["Data"])
aulas_all["Dia Semana EN"] = aulas_all["Data"].dt.day_name()
aulas_all["Dia Semana"] = aulas_all["Dia Semana EN"].map(WEEKDAY_PT)
if "Hora" not in aulas_all.columns:
    aulas_all["Hora"] = np.nan
if "Ocupacao Pct" not in aulas_all.columns:
    aulas_all["Ocupacao Pct"] = np.nan

DATA_MAX_CHECKINS = checkins_all["Data Base"].max() if not checkins_all.empty else TODAY
DATA_MAX_AULAS = aulas_all["Data"].max() if not aulas_all.empty else TODAY
DATA_MAX_REAL = max(
    pd.Timestamp(DATA_MAX_CHECKINS),
    pd.Timestamp(DATA_MAX_AULAS),
    TODAY,  # mês corrente incompleto se ainda estamos nele
)
# Para is_complete_month: usar a data máxima observada nos dados (não forçar TODAY
# para o futuro além dos dados). Mês corrente só completa se data_max >= fim do mês.
DATA_MAX_FOR_MONTHS = max(pd.Timestamp(DATA_MAX_CHECKINS), pd.Timestamp(DATA_MAX_AULAS))

available_boxes = sorted(checkins_all["Box"].dropna().unique())
DEFAULT_MINHA_BOX = (
    "Cachoeirinha" if "Cachoeirinha" in available_boxes else available_boxes[0]
)

st.sidebar.header("Filtros")
selected_boxes = st.sidebar.multiselect(
    "Boxes",
    options=available_boxes,
    default=available_boxes,
    key="franchise_boxes",
)
minha_box = st.sidebar.selectbox(
    "Minha box",
    options=available_boxes,
    index=(
        available_boxes.index(DEFAULT_MINHA_BOX)
        if DEFAULT_MINHA_BOX in available_boxes
        else 0
    ),
    key="franchise_minha_box",
)
include_partial_month = st.sidebar.toggle(
    "Incluir mês parcial",
    value=False,
    help="Desligado: métricas e 'último mês' usam só meses completos. "
    "Ligado: inclui o mês parcial nos gráficos (tracejado/parcial).",
)
compare_scope = st.sidebar.radio(
    "Comparar Minha box com",
    options=["Rede inteira", "Boxes parecidas"],
    index=0,
    key="franchise_compare_scope",
)
st.sidebar.subheader("Receita (simulação)")
ticket_contrato = st.sidebar.number_input(
    "Ticket médio contrato (R$)",
    min_value=0.0,
    value=189.0,
    step=10.0,
)
repasse_gympass = st.sidebar.number_input(
    "Repasse Gympass por check-in (R$)",
    min_value=0.0,
    value=12.0,
    step=1.0,
)
repasse_totalpass = st.sidebar.number_input(
    "Repasse Total Pass por check-in (R$)",
    min_value=0.0,
    value=10.0,
    step=1.0,
)
active_window_days = st.sidebar.number_input(
    "Janela de aluno ativo (dias)",
    min_value=7,
    max_value=90,
    value=28,
    step=1,
)
ignore_classes_with_checkins_lte = st.sidebar.number_input(
    "Ignorar aulas com ocupação <=",
    min_value=0,
    max_value=10,
    value=1,
    step=1,
)
st.sidebar.subheader("Hyrox / programas")
hyrox_min_monthly = st.sidebar.number_input(
    "Go-live Hyrox: mín. check-ins no mês",
    min_value=1,
    max_value=100,
    value=10,
    step=1,
    help="Primeiro mês com pelo menos N check-ins Hyrox marca a implementação.",
)
hyrox_min_months_before = st.sidebar.number_input(
    "Mín. meses pré-Hyrox para comparar",
    min_value=1,
    max_value=12,
    value=2,
    step=1,
)

if not selected_boxes:
    st.warning("Selecione ao menos uma box.")
    st.stop()

checkins = checkins_all[checkins_all["Box"].isin(selected_boxes)].copy()
aulas = aulas_all[aulas_all["Box"].isin(selected_boxes)].copy()
aulas = aulas[aulas["Checkins Aula"] > ignore_classes_with_checkins_lte]
# Mantém sábado/domingo em `aulas` para a seção de fim de semana/feriados.
# Ranking/ocupação operacional usa só dias úteis.

min_date = min(checkins["Data Base"].min(), aulas["Data"].min())
max_date = max(checkins["Data Base"].max(), aulas["Data"].max())

data_fingerprint = (
    f"{','.join(selected_boxes)}|{len(checkins)}|{len(aulas)}|"
    f"{min_date.date()}|{max_date.date()}"
)
if st.session_state.get("franchise_data_fingerprint") != data_fingerprint:
    st.session_state["franchise_data_fingerprint"] = data_fingerprint
    st.session_state["franchise_periodo"] = (min_date.date(), max_date.date())

selected_range = st.sidebar.date_input(
    "Período analisado",
    value=(min_date.date(), max_date.date()),
    min_value=min_date.date(),
    max_value=max_date.date(),
    key="franchise_periodo",
)
if isinstance(selected_range, tuple) and len(selected_range) == 2:
    start_date = pd.to_datetime(selected_range[0])
    end_date = pd.to_datetime(selected_range[1])
else:
    start_date = min_date
    end_date = max_date

checkins_f = checkins[
    (checkins["Data Base"] >= start_date) & (checkins["Data Base"] <= end_date)
].copy()
aulas_f = aulas[(aulas["Data"] >= start_date) & (aulas["Data"] <= end_date)].copy()

# Data máxima real no recorte (após dropar futuros) — base do mês completo
data_max_real = max(
    checkins_f["Data Base"].max() if not checkins_f.empty else start_date,
    aulas_f["Data"].max() if not aulas_f.empty else start_date,
)
data_max_real = pd.Timestamp(data_max_real)

def month_is_complete(m) -> bool:
    return is_complete_month(m, data_max_real)

def filter_months_for_metrics(months_series: pd.Series) -> pd.Series:
    """Remove mês parcial das métricas, salvo toggle ligado."""
    if include_partial_month:
        return months_series
    return months_series[months_series.map(month_is_complete)]

# Metrics per box
daily = (
    checkins_f.groupby(["Box", "Dia"])
    .size()
    .reset_index(name="checkins_dia")
)
daily_stats = (
    daily.groupby("Box")
    .agg(
        media_checkins_dia=("checkins_dia", "mean"),
        mediana_checkins_dia=("checkins_dia", "median"),
        dias_com_checkin=("checkins_dia", "count"),
        total_checkins=("checkins_dia", "sum"),
    )
    .reset_index()
)

# Média mensal de alunos distintos — só meses completos (salvo toggle)
monthly_unique_students = (
    checkins_f.groupby(["Box", "Mês"])["Cliente Limpo"]
    .nunique()
    .rename("alunos_unicos_mes")
    .reset_index()
)
monthly_unique_students["mes_completo"] = monthly_unique_students["Mês"].map(
    month_is_complete
)
monthly_unique_for_avg = (
    monthly_unique_students
    if include_partial_month
    else monthly_unique_students[monthly_unique_students["mes_completo"]]
)
avg_unique_students = (
    monthly_unique_for_avg.groupby("Box")
    .agg(
        media_alunos_unicos_mes=("alunos_unicos_mes", "mean"),
        mediana_alunos_unicos_mes=("alunos_unicos_mes", "median"),
        alunos_unicos_periodo=("alunos_unicos_mes", "max"),  # placeholder, replaced below
    )
    .reset_index()
)
# Total de alunos distintos no período inteiro (não é média).
unique_in_period = (
    checkins_f.groupby("Box")["Cliente Limpo"]
    .nunique()
    .rename("alunos_unicos_periodo")
    .reset_index()
)
avg_unique_students = avg_unique_students.drop(columns=["alunos_unicos_periodo"]).merge(
    unique_in_period, on="Box", how="left"
)
avg_unique_students["media_alunos_unicos_mes"] = avg_unique_students[
    "media_alunos_unicos_mes"
].round(1)

active_cutoff = checkins_f["Data Base"].max() - timedelta(days=active_window_days)
active = (
    checkins_f[checkins_f["Data Base"] >= active_cutoff]
    .groupby("Box")["Cliente Limpo"]
    .nunique()
    .rename("alunos_ativos")
    .reset_index()
)

# 1c) Cobertura de ocupação
ocup_coverage = occupancy_coverage(aulas_f)
weak_ocup_boxes = sorted(
    ocup_coverage.loc[ocup_coverage["cobertura_fraca"], "Box"].tolist()
) if not ocup_coverage.empty else []
st.sidebar.subheader("Ocupação")
exclude_weak_ocup_from_network = st.sidebar.checkbox(
    "Excluir boxes com cobertura fraca da média de ocupação da rede",
    value=True,
    help="Cobertura fraca = <6 meses de dados ou média <5 aulas/dia.",
)
if weak_ocup_boxes:
    st.sidebar.caption("Cobertura fraca: " + ", ".join(weak_ocup_boxes))

aulas_weekdays_f = aulas_f[aulas_f["Data"].dt.day_of_week < 5].copy()
ocup_stats = (
    aulas_weekdays_f.groupby("Box")
    .agg(
        ocupacao_media=("Ocupacao Pct", "mean"),
        ocupacao_mediana=("Ocupacao Pct", "median"),
        aulas=("Ocupacao Pct", "count"),
        media_alunos_aula=("Checkins Aula", "mean"),
    )
    .reset_index()
)
ocup_stats = ocup_stats.merge(
    ocup_coverage[["Box", "cobertura_fraca", "meses_cobertura", "aulas_por_dia_media"]],
    on="Box",
    how="left",
)
ocup_stats["cobertura_fraca"] = ocup_stats["cobertura_fraca"].fillna(False)
ocup_for_network = (
    ocup_stats[~ocup_stats["cobertura_fraca"]]
    if exclude_weak_ocup_from_network
    else ocup_stats
)

retention_rows = []
retention_series = []
for box_name, box_df in checkins.groupby("Box"):
    # Usa histórico completo da box para formar a coorte M-1 → M,
    # e depois filtra os meses exibidos pelo período da sidebar.
    monthly = retention_monthly_cohort(box_df)
    if monthly.empty:
        continue
    monthly = monthly.copy()
    monthly["Box"] = box_name
    monthly["mes_completo"] = monthly["periodo"].map(month_is_complete)
    retention_series.append(monthly)
    in_period = monthly[
        (monthly["periodo"] >= start_date.to_period("M").to_timestamp())
        & (monthly["periodo"] <= end_date.to_period("M").to_timestamp())
    ]
    in_period_metrics = (
        in_period if include_partial_month else in_period[in_period["mes_completo"]]
    )
    last_complete = last_complete_month(in_period["periodo"], data_max_real)
    if last_complete is not None and (in_period["periodo"] == last_complete).any():
        ret_ultimo = float(
            in_period.loc[in_period["periodo"] == last_complete, "retencao"].iloc[0]
        )
    else:
        ret_ultimo = np.nan
    retention_rows.append(
        {
            "Box": box_name,
            "retencao_media": (
                in_period_metrics["retencao"].mean()
                if len(in_period_metrics)
                else np.nan
            ),
            "retencao_mediana": (
                in_period_metrics["retencao"].median()
                if len(in_period_metrics)
                else np.nan
            ),
            "retencao_ultimo_mes": ret_ultimo,
        }
    )

retention_stats = pd.DataFrame(retention_rows)
retention_all = (
    pd.concat(retention_series, ignore_index=True) if retention_series else pd.DataFrame()
)
LAST_COMPLETE_MONTH = last_complete_month(
    retention_all["periodo"] if not retention_all.empty else [],
    data_max_real,
)

ranking = daily_stats.merge(active, on="Box", how="left")
ranking = ranking.merge(avg_unique_students, on="Box", how="left")
ranking = ranking.merge(ocup_stats, on="Box", how="left")
ranking = ranking.merge(retention_stats, on="Box", how="left")
ranking = ranking.sort_values("retencao_media", ascending=False)

# Pares da Minha box (usado na aba Minha box e no escopo de comparação)
_peer_feats = extra_tabs.build_peer_features(ranking, ocup_coverage, checkins_f)
_peer_df = nearest_peer_boxes(_peer_feats, minha_box, n=4)
PEER_BOXES = _peer_df["Box"].tolist() if not _peer_df.empty else []
COMPARE_BOXES = (
    PEER_BOXES + [minha_box]
    if compare_scope == "Boxes parecidas" and PEER_BOXES
    else selected_boxes
)
ranking_compare = ranking[ranking["Box"].isin(COMPARE_BOXES)].copy()

(
    tab_minha,
    tab_rank,
    tab_ret,
    tab_daily,
    tab_hours,
    tab_hyrox,
    tab_pass,
    tab_cohorts,
    tab_base,
    tab_risco,
    tab_receita,
    tab_extras,
    tab_data,
) = st.tabs(
    [
        "Minha box",
        "Ranking",
        "Retenção",
        "Check-ins / dia",
        "Horários",
        "Hyrox",
        "Pass (Gympass/TP)",
        "Coortes",
        "Base de alunos",
        "Risco de saída",
        "Receita",
        "Programas extras",
        "Dados",
    ]
)

with tab_minha:
    st.header(f"Minha box — {minha_box}")
    st.caption(
        "KPIs com delta vs a referência escolhida na sidebar (Rede inteira ou Boxes parecidas), "
        "posição no ranking, retenção vs faixa P25–P75 e horários vs rede."
    )
    my = ranking[ranking["Box"] == minha_box]
    if my.empty:
        st.warning("Selecione sua box também no filtro de Boxes da sidebar.")
    else:
        my_row = my.iloc[0]
        ref = ranking_compare
        net_ret = ref["retencao_media"].mean()
        net_alunos = ref["media_alunos_unicos_mes"].mean()
        net_checkins = ref["media_checkins_dia"].mean()
        ocup_ref = (
            ocup_for_network[ocup_for_network["Box"].isin(COMPARE_BOXES)]
            if not ocup_for_network.empty
            else ref
        )
        net_ocup = (
            ocup_ref["ocupacao_media"].mean()
            if "ocupacao_media" in ocup_ref.columns and not ocup_ref.empty
            else ref["ocupacao_media"].mean()
        )
        ref_label = "pares" if compare_scope == "Boxes parecidas" else "rede"

        def rank_pos(col, ascending=False):
            ordered = ref.sort_values(col, ascending=ascending)["Box"].tolist()
            return ordered.index(minha_box) + 1 if minha_box in ordered else None

        k1, k2, k3, k4 = st.columns(4)
        k1.metric(
            "Retenção média",
            format_pct(my_row["retencao_media"]),
            delta=(
                f"{(my_row['retencao_media'] - net_ret) * 100:.1f} pp vs {ref_label}"
                if pd.notna(my_row["retencao_media"]) and pd.notna(net_ret)
                else None
            ),
        )
        k2.metric(
            "Alunos únicos/mês",
            format_num(my_row["media_alunos_unicos_mes"], 0),
            delta=(
                format_num(my_row["media_alunos_unicos_mes"] - net_alunos, 0)
                + f" vs {ref_label}"
                if pd.notna(my_row["media_alunos_unicos_mes"]) and pd.notna(net_alunos)
                else None
            ),
        )
        k3.metric(
            "Check-ins/dia",
            format_num(my_row["media_checkins_dia"], 1),
            delta=(
                format_num(my_row["media_checkins_dia"] - net_checkins, 1)
                + f" vs {ref_label}"
                if pd.notna(my_row["media_checkins_dia"]) and pd.notna(net_checkins)
                else None
            ),
        )
        k4.metric(
            "Ocupação média",
            format_pct(my_row["ocupacao_media"]),
            delta=(
                f"{(my_row['ocupacao_media'] - net_ocup) * 100:.1f} pp vs {ref_label}"
                if pd.notna(my_row["ocupacao_media"]) and pd.notna(net_ocup)
                else None
            ),
        )

        st.markdown(
            f"Posições no ranking vs **{compare_scope}** (1 = melhor): "
            f"retenção **{rank_pos('retencao_media')}**/ {len(ref)}, "
            f"alunos **{rank_pos('media_alunos_unicos_mes')}**/ {len(ref)}, "
            f"check-ins/dia **{rank_pos('media_checkins_dia')}**/ {len(ref)}, "
            f"ocupação **{rank_pos('ocupacao_media')}**/ {len(ref)}."
        )

        with st.container(border=True):
            st.subheader("Retenção mensal vs rede (P25–P75)")
            if retention_all.empty:
                st.info("Sem retenção para comparar.")
            else:
                ret_my = retention_all[
                    (retention_all["Box"] == minha_box)
                    & (retention_all["periodo"] >= start_date.to_period("M").to_timestamp())
                    & (retention_all["periodo"] <= end_date.to_period("M").to_timestamp())
                ].copy()
                ret_net = retention_all[
                    (retention_all["Box"].isin(selected_boxes))
                    & (retention_all["periodo"] >= start_date.to_period("M").to_timestamp())
                    & (retention_all["periodo"] <= end_date.to_period("M").to_timestamp())
                ].copy()
                if "mes_completo" in ret_my.columns and not include_partial_month:
                    ret_my = ret_my[ret_my["mes_completo"]]
                if "mes_completo" in ret_net.columns and not include_partial_month:
                    ret_net = ret_net[ret_net["mes_completo"]]
                band = (
                    ret_net.groupby("periodo")["retencao"]
                    .agg(
                        p25=lambda s: s.quantile(0.25),
                        p75=lambda s: s.quantile(0.75),
                        media="mean",
                    )
                    .reset_index()
                )
                fig = go.Figure()
                if not band.empty:
                    fig.add_trace(
                        go.Scatter(
                            name="P75 rede",
                            x=band["periodo"],
                            y=band["p75"],
                            mode="lines",
                            line=dict(width=0),
                            showlegend=False,
                        )
                    )
                    fig.add_trace(
                        go.Scatter(
                            name="Faixa P25–P75",
                            x=band["periodo"],
                            y=band["p25"],
                            mode="lines",
                            line=dict(width=0),
                            fill="tonexty",
                            fillcolor="rgba(31,78,121,0.15)",
                        )
                    )
                    fig.add_trace(
                        go.Scatter(
                            name="Média rede",
                            x=band["periodo"],
                            y=band["media"],
                            mode="lines",
                            line=dict(color=COLOR_REDE, dash="dash", width=2),
                        )
                    )
                if not ret_my.empty:
                    fig.add_trace(
                        go.Scatter(
                            name=minha_box,
                            x=ret_my["periodo"],
                            y=ret_my["retencao"],
                            mode="lines+markers",
                            line=dict(color=COLOR_MINHA_BOX, width=3.5),
                        )
                    )
                fig.update_layout(
                    title="Retenção mensal",
                    yaxis_tickformat=".0%",
                    yaxis_title="Retenção",
                    xaxis_title="Mês",
                )
                apply_franchise_plotly_theme(fig)
                style_period_line(fig, band["periodo"] if not band.empty else ret_my["periodo"], kind="month")
                st.plotly_chart(fig, use_container_width=True)
                st.caption("Linha forte = Minha box; tracejado = média da rede; faixa = P25–P75.")

        with st.container(border=True):
            st.subheader("Check-ins semanais — ano contra ano")
            my_check = checkins_f[checkins_f["Box"] == minha_box].copy()
            if my_check.empty:
                st.info("Sem check-ins no período.")
            else:
                my_check["ano"] = my_check["Data Base"].dt.year
                my_check["semana_ano"] = my_check["Data Base"].dt.isocalendar().week.astype(int)
                weekly_yoy = (
                    my_check.groupby(["ano", "semana_ano"])
                    .size()
                    .rename("checkins")
                    .reset_index()
                )
                fig = px.line(
                    weekly_yoy,
                    x="semana_ano",
                    y="checkins",
                    color="ano",
                    markers=True,
                    title=f"Check-ins por semana do ano — {minha_box}",
                )
                apply_franchise_plotly_theme(fig)
                st.plotly_chart(fig, use_container_width=True)

        with st.container(border=True):
            st.subheader("Horários — ocupação da box vs rede")
            aulas_my = aulas_weekdays_f[
                (aulas_weekdays_f["Box"] == minha_box) & aulas_weekdays_f["Ocupacao Pct"].notna()
            ]
            if aulas_my.empty:
                st.info("Sem aulas de dias úteis com ocupação para a box.")
            else:
                my_slots = (
                    aulas_my.groupby(["Dia Semana", "Hora"])
                    .agg(ocupacao_box=("Ocupacao Pct", "mean"), aulas_box=("Ocupacao Pct", "count"))
                    .reset_index()
                )
                net_slots = (
                    aulas_weekdays_f.dropna(subset=["Ocupacao Pct"])
                    .groupby(["Dia Semana", "Hora"])
                    .agg(ocupacao_rede=("Ocupacao Pct", "mean"), aulas_rede=("Ocupacao Pct", "count"))
                    .reset_index()
                )
                slots = my_slots.merge(net_slots, on=["Dia Semana", "Hora"], how="left")
                slots["delta"] = slots["ocupacao_box"] - slots["ocupacao_rede"]
                slots = slots.sort_values("delta", ascending=False)
                st.dataframe(
                    slots.assign(
                        ocupacao_box=lambda d: d["ocupacao_box"].map(format_pct),
                        ocupacao_rede=lambda d: d["ocupacao_rede"].map(format_pct),
                        delta=lambda d: d["delta"].map(format_pct),
                        slot=lambda d: d["Dia Semana"] + " " + d["Hora"].astype(int).astype(str) + "h",
                    )[["slot", "ocupacao_box", "ocupacao_rede", "delta", "aulas_box"]],
                    use_container_width=True,
                    hide_index=True,
                )

        extra_tabs.render_peers_on_minha_box(
            ranking=ranking,
            ocup_coverage=ocup_coverage,
            checkins_f=checkins_f,
            minha_box=minha_box,
            compare_scope=compare_scope,
            peer_boxes=PEER_BOXES,
            format_pct=format_pct,
            format_num=format_num,
            apply_theme=apply_franchise_plotly_theme,
            color_minha=COLOR_MINHA_BOX,
            color_rede=COLOR_REDE,
        )

with tab_rank:
    st.header("Ranking de boxes")
    st.caption(
        "Retenção = dos alunos que treinaram no mês anterior (M-1), quantos voltaram no mês (M). "
        "Retenção média no período = média dessas taxas mensais no filtro de datas "
        "(não é só o mês atual). "
        "Média de alunos únicos/mês = média mensal de alunos distintos com check-in."
    )
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Boxes no filtro", len(selected_boxes))
    c2.metric(
        "Retenção média rede",
        format_pct(ranking["retencao_media"].mean()),
    )
    c3.metric(
        "Alunos únicos/mês (média rede)",
        format_num(ranking["media_alunos_unicos_mes"].mean(), 0),
    )
    c4.metric(
        "Check-ins/dia (média rede)",
        format_num(ranking["media_checkins_dia"].mean()),
    )
    c5.metric(
        "Ocupação média rede",
        format_pct(ocup_for_network["ocupacao_media"].mean())
        if not ocup_for_network.empty
        else "-",
    )

    show = ranking.copy()
    if "cobertura_fraca" in show.columns:
        show["Box"] = show.apply(
            lambda r: f"⚠️ {r['Box']}" if r.get("cobertura_fraca") else r["Box"],
            axis=1,
        )
    show = show.rename(
        columns={
            "retencao_media": "Retenção média",
            "retencao_mediana": "Retenção mediana",
            "retencao_ultimo_mes": "Retenção último mês",
            "media_alunos_unicos_mes": "Alunos únicos/mês (média)",
            "mediana_alunos_unicos_mes": "Alunos únicos/mês (mediana)",
            "alunos_unicos_periodo": "Alunos únicos no período",
            "alunos_ativos": "Alunos ativos",
            "media_checkins_dia": "Check-ins/dia (média)",
            "mediana_checkins_dia": "Check-ins/dia (mediana)",
            "ocupacao_media": "Ocupação média",
            "ocupacao_mediana": "Ocupação mediana",
            "media_alunos_aula": "Alunos/aula (média)",
            "aulas": "Aulas",
            "dias_com_checkin": "Dias com check-in",
            "total_checkins": "Total check-ins",
        }
    )
    preferred_cols = [
        "Box",
        "Retenção média",
        "Retenção mediana",
        "Retenção último mês",
        "Alunos únicos/mês (média)",
        "Alunos únicos/mês (mediana)",
        "Alunos únicos no período",
        "Alunos ativos",
        "Check-ins/dia (média)",
        "Check-ins/dia (mediana)",
        "Ocupação média",
        "Ocupação mediana",
        "Alunos/aula (média)",
        "Aulas",
        "Dias com check-in",
        "Total check-ins",
    ]
    show = show[[c for c in preferred_cols if c in show.columns]]
    st.dataframe(
        show,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Retenção média": st.column_config.ProgressColumn(
                "Retenção média", min_value=0.0, max_value=1.0, format="percent"
            ),
            "Retenção mediana": st.column_config.ProgressColumn(
                "Retenção mediana", min_value=0.0, max_value=1.0, format="percent"
            ),
            "Retenção último mês": st.column_config.ProgressColumn(
                "Retenção último mês", min_value=0.0, max_value=1.0, format="percent"
            ),
            "Ocupação média": st.column_config.ProgressColumn(
                "Ocupação média", min_value=0.0, max_value=1.0, format="percent"
            ),
            "Ocupação mediana": st.column_config.ProgressColumn(
                "Ocupação mediana", min_value=0.0, max_value=1.0, format="percent"
            ),
        },
    )

    def ranked_bar(df, value_col, title, is_pct=False):
        plot_df = df.sort_values(value_col, ascending=True).copy()
        colors = [
            COLOR_MINHA_BOX if b == minha_box else COLOR_OTHER for b in plot_df["Box"]
        ]
        fig = go.Figure(
            go.Bar(
                x=plot_df[value_col],
                y=plot_df["Box"],
                orientation="h",
                marker_color=colors,
                text=[
                    format_pct(v) if is_pct else format_num(v, 1)
                    for v in plot_df[value_col]
                ],
                textposition="outside",
            )
        )
        net_val = (
            ocup_for_network[value_col].mean()
            if value_col.startswith("ocupacao") and not ocup_for_network.empty
            else plot_df[value_col].mean()
        )
        fig.add_vline(
            x=net_val,
            line_dash="dash",
            line_color=COLOR_REDE,
            annotation_text="média rede",
        )
        fig.update_layout(
            title=title,
            xaxis_title="",
            yaxis_title="",
            xaxis_tickformat=".0%" if is_pct else None,
        )
        apply_franchise_plotly_theme(fig)
        return fig

    col1, col2 = st.columns(2)
    with col1:
        st.plotly_chart(
            ranked_bar(ranking, "retencao_media", "Retenção média no período", True),
            use_container_width=True,
        )
        st.caption("Barra destacada = Minha box; linha tracejada = média da rede.")
    with col2:
        st.plotly_chart(
            ranked_bar(ranking, "media_checkins_dia", "Média de check-ins por dia"),
            use_container_width=True,
        )

with tab_ret:
    st.header("Retenção mensal por box")
    st.caption(
        "Coorte mês a mês **separada por tipo de aluno**: Contrato Box vs Pass (Gympass + Total Pass). "
        "Base = alunos do canal em M-1; retidos = interseção com o mesmo canal em M. "
        "Por padrão usa só meses **completos**."
    )

    PASS_ORIGINS_RET = {"Gympass", "Total Pass"}
    period_lo = start_date.to_period("M").to_timestamp()
    period_hi = end_date.to_period("M").to_timestamp()

    def build_channel_retention(origin_filter, canal_label):
        rows = []
        series = []
        for box_name, box_df in checkins.groupby("Box"):
            if box_name not in selected_boxes:
                continue
            subset = box_df[box_df["Origem Grupo"].isin(origin_filter)].copy()
            if subset.empty:
                continue
            monthly = retention_monthly_cohort(subset)
            if monthly.empty:
                continue
            monthly = monthly.copy()
            monthly["Box"] = box_name
            monthly["canal"] = canal_label
            monthly["mes_completo"] = monthly["periodo"].map(month_is_complete)
            series.append(monthly)
            in_period = monthly[
                (monthly["periodo"] >= period_lo) & (monthly["periodo"] <= period_hi)
            ]
            metrics = (
                in_period if include_partial_month else in_period[in_period["mes_completo"]]
            )
            last_c = last_complete_month(in_period["periodo"], data_max_real)
            ret_ultimo = np.nan
            if last_c is not None and (in_period["periodo"] == last_c).any():
                ret_ultimo = float(
                    in_period.loc[in_period["periodo"] == last_c, "retencao"].iloc[0]
                )
            rows.append(
                {
                    "Box": box_name,
                    "canal": canal_label,
                    "retencao_media": metrics["retencao"].mean() if len(metrics) else np.nan,
                    "retencao_mediana": metrics["retencao"].median() if len(metrics) else np.nan,
                    "retencao_ultimo_mes": ret_ultimo,
                }
            )
        return pd.DataFrame(rows), (
            pd.concat(series, ignore_index=True) if series else pd.DataFrame()
        )

    ret_contrato_stats, ret_contrato_series = build_channel_retention(
        {"Contrato Box"}, "Contrato"
    )
    ret_pass_stats, ret_pass_series = build_channel_retention(PASS_ORIGINS_RET, "Pass")
    ret_channel_stats = pd.concat(
        [ret_contrato_stats, ret_pass_stats], ignore_index=True
    )
    ret_channel_all = pd.concat(
        [ret_contrato_series, ret_pass_series], ignore_index=True
    )

    if ret_channel_all.empty:
        st.info("Sem histórico suficiente para calcular retenção por canal.")
    else:
        ret_f = ret_channel_all[
            (ret_channel_all["periodo"] >= period_lo)
            & (ret_channel_all["periodo"] <= period_hi)
        ].copy()

        canal_focus = st.radio(
            "Canal",
            options=["Contrato", "Pass", "Comparar ambos"],
            horizontal=True,
            key="retencao_canal_focus",
        )

        if canal_focus == "Comparar ambos":
            network_both = (
                (
                    ret_f if include_partial_month else ret_f[ret_f["mes_completo"]]
                )
                .groupby(["periodo", "canal"])
                .agg(retencao_media=("retencao", "mean"))
                .reset_index()
            )
            fig = px.line(
                network_both,
                x="periodo",
                y="retencao_media",
                color="canal",
                markers=True,
                title="Rede — retenção média Contrato vs Pass",
            )
            fig.update_layout(
                yaxis_tickformat=".0%", xaxis_title="Mês", yaxis_title="Retenção"
            )
            style_period_line(fig, network_both["periodo"], kind="month")
            st.plotly_chart(fig, use_container_width=True)

            compare_box = (
                ret_channel_stats.pivot_table(
                    index="Box", columns="canal", values="retencao_media"
                )
                .reset_index()
            )
            if "Contrato" in compare_box.columns and "Pass" in compare_box.columns:
                compare_box["delta_pass_vs_contrato"] = (
                    compare_box["Pass"] - compare_box["Contrato"]
                )
            show_cmp = compare_box.copy()
            for col in show_cmp.columns:
                if col != "Box":
                    show_cmp[col] = show_cmp[col].map(format_pct)
            st.dataframe(show_cmp, use_container_width=True, hide_index=True)
        else:
            ret_f_c = ret_f[ret_f["canal"] == canal_focus].copy()
            fig = go.Figure()
            for box_name, g in ret_f_c.groupby("Box"):
                g = g.sort_values("periodo")
                complete = g[g["mes_completo"]]
                partial = g[~g["mes_completo"]]
                if not complete.empty:
                    fig.add_trace(
                        go.Scatter(
                            name=box_name,
                            x=complete["periodo"],
                            y=complete["retencao"],
                            mode="lines+markers",
                            legendgroup=box_name,
                        )
                    )
                if include_partial_month and not partial.empty:
                    fig.add_trace(
                        go.Scatter(
                            name=f"{box_name} (parcial)",
                            x=partial["periodo"],
                            y=partial["retencao"],
                            mode="lines+markers",
                            line=dict(dash="dash"),
                            opacity=0.45,
                            legendgroup=box_name,
                            showlegend=True,
                        )
                    )
            fig.update_layout(
                title=f"Evolução da retenção mensal — {canal_focus}",
                yaxis_tickformat=".0%",
                xaxis_title="Mês",
                yaxis_title="Retenção",
            )
            style_period_line(fig, ret_f_c["periodo"], kind="month")
            style_box_traces(fig, minha_box)
            st.plotly_chart(fig, use_container_width=True)
            st.caption("Linha forte = Minha box; demais boxes em cinza.")

            ret_network_base = (
                ret_f_c if include_partial_month else ret_f_c[ret_f_c["mes_completo"]]
            )
            network = (
                ret_network_base.groupby("periodo")
                .agg(
                    retencao_media=("retencao", "mean"),
                    retencao_mediana=("retencao", "median"),
                )
                .reset_index()
            )
            fig = go.Figure()
            fig.add_trace(
                go.Scatter(
                    x=network["periodo"],
                    y=network["retencao_media"],
                    mode="lines+markers",
                    name="Média rede",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=network["periodo"],
                    y=network["retencao_mediana"],
                    mode="lines+markers",
                    name="Mediana rede",
                )
            )
            fig.update_layout(
                title=f"Rede — média e mediana ({canal_focus})",
                yaxis_tickformat=".0%",
                xaxis_title="Mês",
                yaxis_title="Retenção",
            )
            style_period_line(fig, network["periodo"], kind="month")
            st.plotly_chart(fig, use_container_width=True)

            stats_c = ret_channel_stats[ret_channel_stats["canal"] == canal_focus]
            st.dataframe(
                stats_c.sort_values("retencao_media", ascending=False).assign(
                    retencao_media=lambda d: d["retencao_media"].map(format_pct),
                    retencao_mediana=lambda d: d["retencao_mediana"].map(format_pct),
                    retencao_ultimo_mes=lambda d: d["retencao_ultimo_mes"].map(format_pct),
                )[
                    [
                        "Box",
                        "retencao_media",
                        "retencao_mediana",
                        "retencao_ultimo_mes",
                    ]
                ],
                use_container_width=True,
                hide_index=True,
            )

            highlight_period = last_complete_month(ret_f_c["periodo"], data_max_real)
            if highlight_period is None:
                highlight_period = ret_f_c["periodo"].max()
            latest = ret_f_c[ret_f_c["periodo"] == highlight_period].sort_values(
                "retencao", ascending=False
            )
            if not latest.empty:
                top = latest.iloc[0]
                bottom = latest.iloc[-1]
                label = pd.Timestamp(highlight_period).strftime("%b/%Y")
                c1, c2 = st.columns(2)
                c1.success(
                    f"Melhor retenção {canal_focus} no último mês completo ({label}): "
                    f"**{top['Box']}** — {format_pct(top['retencao'])}"
                )
                c2.error(
                    f"Pior retenção {canal_focus} no último mês completo ({label}): "
                    f"**{bottom['Box']}** — {format_pct(bottom['retencao'])}"
                )

with tab_daily:
    st.header("Check-ins por dia")
    st.dataframe(
        daily_stats.sort_values("media_checkins_dia", ascending=False).assign(
            media_checkins_dia=lambda d: d["media_checkins_dia"].map(format_num),
            mediana_checkins_dia=lambda d: d["mediana_checkins_dia"].map(format_num),
        ),
        use_container_width=True,
        hide_index=True,
    )

    weekly = (
        checkins_f.groupby(["Box", "Semana"])
        .size()
        .reset_index(name="checkins")
    )
    fig = px.line(
        weekly,
        x="Semana",
        y="checkins",
        color="Box",
        markers=True,
        title="Evolução semanal de check-ins",
    )
    fig.update_layout(xaxis_title="Semana", yaxis_title="Check-ins")
    style_period_line(fig, weekly["Semana"], kind="week")
    style_box_traces(fig, minha_box)
    st.plotly_chart(fig, use_container_width=True)
    st.caption("Linha forte = Minha box; demais em cinza claro.")

    network_daily = (
        daily.groupby("Dia")["checkins_dia"].mean().reset_index(name="media_rede")
    )
    fig = px.line(
        network_daily,
        x="Dia",
        y="media_rede",
        markers=True,
        title="Média diária de check-ins da rede",
    )
    fig.update_layout(xaxis_title="Dia", yaxis_title="Check-ins/dia (média boxes)")
    st.plotly_chart(fig, use_container_width=True)

    compare = ranking[["Box", "media_checkins_dia", "mediana_checkins_dia"]].copy()
    compare["delta_vs_media_rede"] = (
        compare["media_checkins_dia"] - compare["media_checkins_dia"].mean()
    )
    fig = px.bar(
        compare.sort_values("delta_vs_media_rede"),
        x="delta_vs_media_rede",
        y="Box",
        orientation="h",
        title="Diferença vs média da rede (check-ins/dia)",
    )
    st.plotly_chart(fig, use_container_width=True)

with tab_hours:
    st.header("Horários — dias úteis")
    st.caption("Análise principal: segunda a sexta (sábado, domingo e feriados ficam na seção abaixo).")

    hour_all = aulas_f.dropna(subset=["Hora"]).copy()
    hour_all["Hora"] = hour_all["Hora"].astype(int)
    # Ocupação principal usa só linhas com %; sábados sintéticos entram depois
    hour_all["DiaNorm"] = hour_all["Data"].dt.normalize()
    holiday_set = brazilian_holiday_dates(
        range(int(hour_all["Data"].dt.year.min()), int(hour_all["Data"].dt.year.max()) + 1)
    ) if not hour_all.empty else set()
    hour_all["is_holiday"] = hour_all["DiaNorm"].isin(holiday_set)
    hour_all["is_weekend"] = hour_all["Data"].dt.day_of_week >= 5
    hour_all["fonte"] = "ocupacao"

    # 1d) Completa sábados a partir de TREINO DE SÁBADO / HYROX DE SÁBADO nos check-ins
    sab_synth = synthesize_saturday_classes_from_checkins(checkins_f)
    if not sab_synth.empty:
        # Evita duplicar slots já presentes no arquivo de ocupação
        existing_keys = set(
            zip(
                hour_all["Box"].astype(str),
                hour_all["DiaNorm"].astype(str),
                hour_all["Hora"].astype(int),
            )
        ) if not hour_all.empty else set()
        sab_synth["DiaNorm"] = sab_synth["Data"].dt.normalize()
        sab_synth["is_holiday"] = sab_synth["DiaNorm"].isin(holiday_set)
        sab_synth["is_weekend"] = True
        sab_synth["fonte"] = "checkins_sabado"
        keep = [
            not (str(r.Box), str(r.DiaNorm), int(r.Hora)) in existing_keys
            for r in sab_synth.itertuples()
        ]
        sab_synth = sab_synth.loc[keep]
        if not sab_synth.empty:
            hour_all = pd.concat([hour_all, sab_synth], ignore_index=True, sort=False)

    hour_base = hour_all[
        (hour_all["Data"].dt.day_of_week < 5)
        & (~hour_all["is_holiday"])
        & hour_all["Ocupacao Pct"].notna()
    ].copy()

    if hour_base.empty:
        st.info("Sem aulas de dias úteis no filtro atual.")
    else:
        network_slots = (
            hour_base.groupby(["Dia Semana", "Dia Semana EN", "Hora"])
            .agg(
                ocupacao_media=("Ocupacao Pct", "mean"),
                aulas=("Ocupacao Pct", "count"),
            )
            .reset_index()
        )
        network_slots = network_slots[network_slots["aulas"] >= 3]

        weekday_order_pt = [
            WEEKDAY_PT[d] for d in WEEKDAY_ORDER if d not in {"Saturday", "Sunday"}
        ]
        pivot = network_slots.pivot(
            index="Dia Semana", columns="Hora", values="ocupacao_media"
        )
        pivot = pivot.reindex([d for d in weekday_order_pt if d in pivot.index])
        fig = px.imshow(
            pivot,
            aspect="auto",
            text_auto=".0%",
            title="Heatmap rede — ocupação média (seg–sex)",
        )
        fig.update_layout(xaxis_title="Hora", yaxis_title="Dia da semana")
        st.plotly_chart(fig, use_container_width=True)

        ranked_slots = network_slots.sort_values("ocupacao_media", ascending=False)
        best_slots = ranked_slots.head(5).copy()
        worst_slots = ranked_slots.tail(5).sort_values("ocupacao_media").copy()

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Top 5 melhores horários (rede)")
            st.dataframe(
                best_slots.assign(
                    ocupacao_media=lambda d: d["ocupacao_media"].map(format_pct),
                    slot=lambda d: d["Dia Semana"] + " " + d["Hora"].astype(str) + "h",
                )[["slot", "ocupacao_media", "aulas"]],
                use_container_width=True,
                hide_index=True,
            )
        with c2:
            st.subheader("Top 5 piores horários (rede)")
            st.dataframe(
                worst_slots.assign(
                    ocupacao_media=lambda d: d["ocupacao_media"].map(format_pct),
                    slot=lambda d: d["Dia Semana"] + " " + d["Hora"].astype(str) + "h",
                )[["slot", "ocupacao_media", "aulas"]],
                use_container_width=True,
                hide_index=True,
            )

        st.subheader("Quem se destaca nesses horários")
        box_slots = (
            hour_base.groupby(["Box", "Dia Semana", "Hora"])
            .agg(
                ocupacao_media=("Ocupacao Pct", "mean"),
                aulas=("Ocupacao Pct", "count"),
            )
            .reset_index()
        )
        box_slots = box_slots[box_slots["aulas"] >= 2]
        network_lookup = network_slots.set_index(["Dia Semana", "Hora"])[
            "ocupacao_media"
        ]

        def slot_highlights(slots_df, mode="best"):
            rows = []
            for _, slot in slots_df.iterrows():
                subset = box_slots[
                    (box_slots["Dia Semana"] == slot["Dia Semana"])
                    & (box_slots["Hora"] == slot["Hora"])
                ].copy()
                if subset.empty:
                    continue
                net = network_lookup.get((slot["Dia Semana"], slot["Hora"]), np.nan)
                subset["delta_vs_rede"] = subset["ocupacao_media"] - net
                subset = subset.sort_values(
                    "delta_vs_rede", ascending=(mode != "best")
                )
                top = subset.iloc[0]
                rows.append(
                    {
                        "slot": f"{slot['Dia Semana']} {int(slot['Hora'])}h",
                        "ocupacao_rede": format_pct(slot["ocupacao_media"]),
                        "box_destaque": top["Box"],
                        "ocupacao_box": format_pct(top["ocupacao_media"]),
                        "delta_vs_rede": format_pct(top["delta_vs_rede"]),
                    }
                )
            return pd.DataFrame(rows)

        h1, h2 = st.columns(2)
        with h1:
            st.markdown("**Boxes acima da média nos melhores horários**")
            st.dataframe(
                slot_highlights(best_slots, "best"),
                use_container_width=True,
                hide_index=True,
            )
        with h2:
            st.markdown("**Boxes abaixo da média nos piores horários**")
            st.dataframe(
                slot_highlights(worst_slots, "worst"),
                use_container_width=True,
                hide_index=True,
            )

    st.subheader("Sábado, domingo e feriados")
    st.caption(
        "Visão superficial: ocupação média e volume de aulas. "
        "Feriados usam uma lista fixa nacional (sem calendário municipal). "
        "Sábados também incorporam aulas inferidas de check-ins "
        "**TREINO DE SÁBADO** / **HYROX DE SÁBADO** quando faltam no arquivo de ocupação."
    )
    weekend_holiday = hour_all[hour_all["is_weekend"] | hour_all["is_holiday"]].copy()
    if weekend_holiday.empty:
        st.info("Sem aulas de sábado/domingo/feriado no filtro.")
    else:
        weekend_holiday["tipo"] = np.where(
            weekend_holiday["is_holiday"],
            "Feriado",
            np.where(
                weekend_holiday["Data"].dt.day_of_week == 5,
                "Sábado",
                "Domingo",
            ),
        )
        summary_wh = (
            weekend_holiday.groupby(["Box", "tipo"])
            .agg(
                ocupacao_media=("Ocupacao Pct", "mean"),
                media_alunos_aula=("Checkins Aula", "mean"),
                aulas=("Box", "size"),
                aulas_via_checkins=(
                    "fonte",
                    lambda s: int((s == "checkins_sabado").sum()) if "fonte" in weekend_holiday.columns else 0,
                ),
            )
            .reset_index()
        )
        network_wh = (
            weekend_holiday.groupby("tipo")
            .agg(
                ocupacao_media=("Ocupacao Pct", "mean"),
                media_alunos_aula=("Checkins Aula", "mean"),
                aulas=("Box", "size"),
            )
            .reset_index()
        )
        st.markdown("**Rede**")
        st.dataframe(
            network_wh.assign(
                ocupacao_media=lambda d: d["ocupacao_media"].map(format_pct),
                media_alunos_aula=lambda d: d["media_alunos_aula"].map(format_num),
            ),
            use_container_width=True,
            hide_index=True,
        )
        st.markdown("**Por box**")
        st.dataframe(
            summary_wh.assign(
                ocupacao_media=lambda d: d["ocupacao_media"].map(format_pct),
                media_alunos_aula=lambda d: d["media_alunos_aula"].map(format_num),
            ).sort_values(["tipo", "aulas"], ascending=[True, False]),
            use_container_width=True,
            hide_index=True,
        )

    extra_tabs.render_hours_capacity_section(
        aulas_f=aulas_f,
        minha_box=minha_box,
        format_pct=format_pct,
        apply_theme=apply_franchise_plotly_theme,
    )

with tab_hyrox:
    st.header("Hyrox")

    # --- 2) Retenção na box: fez Hyrox no mês vs não fez ---
    st.subheader("Retenção na box: quem fez Hyrox vs quem não fez")
    st.caption(
        "Em cada mês M, o aluno é classificado como 'fez Hyrox' se teve ≥1 check-in Hyrox. "
        "Retenção = voltou à **box** em M+1 em qualquer modalidade. "
        "Só meses completos entram na média (salvo toggle de mês parcial)."
    )
    hyrox_exposure = retention_by_hyrox_exposure(checkins_f)
    if hyrox_exposure.empty:
        st.info("Sem dados suficientes para retenção por exposição Hyrox.")
    else:
        hyrox_exposure = hyrox_exposure.copy()
        hyrox_exposure["mes_completo"] = hyrox_exposure["periodo"].map(month_is_complete)
        exp_metrics = (
            hyrox_exposure
            if include_partial_month
            else hyrox_exposure[hyrox_exposure["mes_completo"]]
        )
        period_lo = start_date.to_period("M").to_timestamp()
        period_hi = end_date.to_period("M").to_timestamp()
        exp_metrics = exp_metrics[
            (exp_metrics["periodo"] >= period_lo) & (exp_metrics["periodo"] <= period_hi)
        ]
        if exp_metrics.empty:
            st.info("Sem meses elegíveis no período para exposição Hyrox.")
        else:
            by_box_grupo = (
                exp_metrics.groupby(["Box", "grupo"], as_index=False)
                .agg(
                    retencao=("retencao", "mean"),
                    base_media=("alunos_base", "mean"),
                    meses=("retencao", "count"),
                )
            )
            rede_grupo = (
                exp_metrics.groupby("grupo", as_index=False)
                .agg(retencao=("retencao", "mean"), base_media=("alunos_base", "mean"))
            )
            rede_grupo["Box"] = "Rede"
            plot_exp = pd.concat(
                [by_box_grupo[["Box", "grupo", "retencao"]], rede_grupo[["Box", "grupo", "retencao"]]],
                ignore_index=True,
            )
            fig = px.bar(
                plot_exp,
                x="Box",
                y="retencao",
                color="grupo",
                barmode="group",
                title="Retenção na box: alunos que fizeram Hyrox vs não fizeram",
            )
            fig.update_layout(yaxis_tickformat=".0%", yaxis_title="Retenção M→M+1", xaxis_title="")
            st.plotly_chart(fig, use_container_width=True)
            st.dataframe(
                by_box_grupo.assign(
                    retencao=lambda d: d["retencao"].map(format_pct),
                    base_media=lambda d: d["base_media"].map(lambda v: format_num(v, 0)),
                ).sort_values(["Box", "grupo"]),
                use_container_width=True,
                hide_index=True,
            )

    # --- Retenção do programa Hyrox (todas as boxes com Hyrox) ---
    hyrox_program_series = []
    crossfit_program_series = []
    boxes_with_hyrox = []

    for box_name, box_df in checkins.groupby("Box"):
        hyrox_only = box_df[box_df["Programa"].map(is_hyrox_program)].copy()
        if hyrox_only.empty:
            continue
        boxes_with_hyrox.append(box_name)

        hyrox_ret = retention_monthly_cohort(hyrox_only)
        if not hyrox_ret.empty:
            hyrox_ret = hyrox_ret.copy()
            hyrox_ret["Box"] = box_name
            hyrox_program_series.append(hyrox_ret)

        cross_only = box_df[box_df["Programa"].map(is_core_program)].copy()
        cross_ret = retention_monthly_cohort(cross_only)
        if not cross_ret.empty:
            cross_ret = cross_ret.copy()
            cross_ret["Box"] = box_name
            crossfit_program_series.append(cross_ret)

    st.subheader("Retenção do programa Hyrox")
    st.caption(
        "Coorte M-1 → M só com check-ins Hyrox, para **todas** as boxes que têm o programa. "
        "Não depende da análise antes/depois."
    )

    if not boxes_with_hyrox:
        st.info("Nenhuma box com Hyrox nas boxes selecionadas na sidebar.")
    else:
        hyrox_box_options = ["Todas"] + sorted(boxes_with_hyrox)
        hyrox_box_focus = st.selectbox(
            "Box (retenção Hyrox / comparativo)",
            options=hyrox_box_options,
            index=0,
            key="hyrox_box_focus",
        )

        if not hyrox_program_series:
            st.info("Sem série de retenção Hyrox calculável.")
        else:
            hyrox_ret_all = pd.concat(hyrox_program_series, ignore_index=True)
            hyrox_ret_f = hyrox_ret_all[
                (hyrox_ret_all["periodo"] >= start_date.to_period("M").to_timestamp())
                & (hyrox_ret_all["periodo"] <= end_date.to_period("M").to_timestamp())
            ].copy()
            if hyrox_box_focus != "Todas":
                hyrox_ret_f = hyrox_ret_f[hyrox_ret_f["Box"] == hyrox_box_focus]

            if hyrox_ret_f.empty:
                st.info("Sem retenção Hyrox no período filtrado para a seleção atual.")
            else:
                summary_hy = (
                    hyrox_ret_f.groupby("Box")
                    .agg(
                        retencao_hyrox_media=("retencao", "mean"),
                        retencao_hyrox_mediana=("retencao", "median"),
                        meses=("retencao", "count"),
                        base_media=("alunos_base", "mean"),
                    )
                    .reset_index()
                    .sort_values("retencao_hyrox_media", ascending=False)
                )
                c1, c2, c3 = st.columns(3)
                c1.metric("Boxes com Hyrox", hyrox_ret_f["Box"].nunique())
                c2.metric(
                    "Retenção Hyrox média",
                    format_pct(hyrox_ret_f["retencao"].mean()),
                )
                c3.metric(
                    "Retenção Hyrox mediana",
                    format_pct(hyrox_ret_f["retencao"].median()),
                )
                st.dataframe(
                    summary_hy.assign(
                        retencao_hyrox_media=lambda d: d["retencao_hyrox_media"].map(
                            format_pct
                        ),
                        retencao_hyrox_mediana=lambda d: d["retencao_hyrox_mediana"].map(
                            format_pct
                        ),
                        base_media=lambda d: d["base_media"].map(
                            lambda v: format_num(v, 0)
                        ),
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
                fig = px.line(
                    hyrox_ret_f,
                    x="periodo",
                    y="retencao",
                    color="Box",
                    markers=True,
                    title="Evolução da retenção Hyrox (coorte M-1 → M)",
                )
                fig.update_layout(
                    yaxis_tickformat=".0%",
                    xaxis_title="Mês",
                    yaxis_title="Retenção Hyrox",
                )
                style_period_line(fig, hyrox_ret_f["periodo"], kind="month")
                st.plotly_chart(fig, use_container_width=True)

        # --- Comparativo Hyrox vs CrossFit ---
        st.subheader("Comparativo Hyrox vs CrossFit")
        st.caption(
            "Mesma coorte M-1 → M. CrossFit = programas core (CrossFit / Cross / Cross Light / Kids). "
            "Aluno Hyrox primário = em cada mês, ≥60% dos check-ins da pessoa foram Hyrox. "
            "Contagens incluem Contrato + Gympass + Total Pass, mas só quem teve "
            "**>2 check-ins no mês** (≥3; evita inflar com visita única). "
            "`alunos_box_ultimo_mes` = último mês completo do filtro; "
            "colunas contrato/gympass/totalpass mostram o breakdown; "
            "`pct_hyrox_periodo` = média mensal de (Hyrox primários / alunos da box)."
        )
        if not hyrox_program_series or not crossfit_program_series:
            st.info("Sem dados suficientes para comparar Hyrox vs CrossFit.")
        else:
            hyrox_cmp = pd.concat(hyrox_program_series, ignore_index=True)
            cross_cmp = pd.concat(crossfit_program_series, ignore_index=True)
            period_lo = start_date.to_period("M").to_timestamp()
            period_hi = end_date.to_period("M").to_timestamp()
            hyrox_cmp = hyrox_cmp[
                (hyrox_cmp["periodo"] >= period_lo) & (hyrox_cmp["periodo"] <= period_hi)
            ]
            cross_cmp = cross_cmp[
                (cross_cmp["periodo"] >= period_lo) & (cross_cmp["periodo"] <= period_hi)
            ]
            if hyrox_box_focus != "Todas":
                hyrox_cmp = hyrox_cmp[hyrox_cmp["Box"] == hyrox_box_focus]
                cross_cmp = cross_cmp[cross_cmp["Box"] == hyrox_box_focus]

            hyrox_by_box = (
                hyrox_cmp.groupby("Box")["retencao"].mean().rename("retencao_hyrox")
            )
            cross_by_box = (
                cross_cmp.groupby("Box")["retencao"].mean().rename("retencao_crossfit")
            )
            compare = (
                pd.concat([hyrox_by_box, cross_by_box], axis=1)
                .dropna(subset=["retencao_hyrox"])
                .reset_index()
            )
            compare["delta_hyrox_vs_cross"] = (
                compare["retencao_hyrox"] - compare["retencao_crossfit"]
            )

            # Contagem de alunos "primários" Hyrox no mesmo recorte de período/box.
            primary_base = checkins_f.copy()
            if hyrox_box_focus != "Todas":
                primary_base = primary_base[primary_base["Box"] == hyrox_box_focus]
            primary_counts = count_hyrox_primary_students(primary_base, threshold=0.60)
            compare = compare.merge(primary_counts, on="Box", how="left")
            compare["alunos_hyrox_primarios"] = compare[
                "alunos_hyrox_primarios"
            ].fillna(0)
            for col in [
                "alunos_hyrox_ultimo_mes",
                "alunos_box_ultimo_mes",
                "alunos_contrato_ultimo_mes",
                "alunos_gympass_ultimo_mes",
                "alunos_totalpass_ultimo_mes",
            ]:
                compare[col] = compare[col].fillna(0).astype(int)
            compare["pct_hyrox_periodo"] = compare["pct_hyrox_periodo"].fillna(np.nan)

            compare = compare.sort_values("delta_hyrox_vs_cross", ascending=False)

            if compare.empty:
                st.info("Sem sobreposição de boxes/período para o comparativo.")
            else:
                st.dataframe(
                    compare.assign(
                        retencao_hyrox=lambda d: d["retencao_hyrox"].map(format_pct),
                        retencao_crossfit=lambda d: d["retencao_crossfit"].map(
                            format_pct
                        ),
                        delta_hyrox_vs_cross=lambda d: d["delta_hyrox_vs_cross"].map(
                            lambda v: f"{v:+.1%}" if pd.notna(v) else "-"
                        ),
                        alunos_hyrox_primarios=lambda d: d[
                            "alunos_hyrox_primarios"
                        ].map(lambda v: format_num(v, 1)),
                        pct_hyrox_periodo=lambda d: d["pct_hyrox_periodo"].map(
                            format_pct
                        ),
                    )[
                        [
                            "Box",
                            "retencao_hyrox",
                            "retencao_crossfit",
                            "delta_hyrox_vs_cross",
                            "alunos_hyrox_ultimo_mes",
                            "alunos_box_ultimo_mes",
                            "alunos_contrato_ultimo_mes",
                            "alunos_gympass_ultimo_mes",
                            "alunos_totalpass_ultimo_mes",
                            "pct_hyrox_periodo",
                            "alunos_hyrox_primarios",
                        ]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )

                fig = go.Figure()
                fig.add_trace(
                    go.Bar(
                        name="Hyrox",
                        x=compare["Box"],
                        y=compare["retencao_hyrox"],
                    )
                )
                fig.add_trace(
                    go.Bar(
                        name="CrossFit (core)",
                        x=compare["Box"],
                        y=compare["retencao_crossfit"],
                    )
                )
                fig.update_layout(
                    barmode="group",
                    title="Retenção média no período — Hyrox vs CrossFit",
                    yaxis_tickformat=".0%",
                    yaxis_title="Retenção",
                    xaxis_title="",
                )
                st.plotly_chart(fig, use_container_width=True)

                # evolução lado a lado (média rede ou box selecionada)
                hyrox_ts = (
                    hyrox_cmp.groupby("periodo")["retencao"].mean().rename("Hyrox")
                )
                cross_ts = (
                    cross_cmp.groupby("periodo")["retencao"].mean().rename("CrossFit")
                )
                ts = pd.concat([hyrox_ts, cross_ts], axis=1).reset_index()
                ts_long = ts.melt(
                    id_vars="periodo",
                    value_vars=["Hyrox", "CrossFit"],
                    var_name="Programa",
                    value_name="retencao",
                ).dropna()
                if not ts_long.empty:
                    title_suffix = (
                        hyrox_box_focus
                        if hyrox_box_focus != "Todas"
                        else "média das boxes"
                    )
                    fig = px.line(
                        ts_long,
                        x="periodo",
                        y="retencao",
                        color="Programa",
                        markers=True,
                        title=f"Evolução mensal Hyrox vs CrossFit ({title_suffix})",
                    )
                    fig.update_layout(
                        yaxis_tickformat=".0%",
                        xaxis_title="Mês",
                        yaxis_title="Retenção",
                    )
                    style_period_line(fig, ts_long["periodo"], kind="month")
                    st.plotly_chart(fig, use_container_width=True)

    # --- Antes vs depois (só boxes elegíveis) ---
    st.subheader("Impacto antes vs depois do go-live")
    st.caption(
        "Retenção da box inteira (todos os programas) antes vs depois do go-live de Hyrox. "
        "Boxes sem histórico pré-Hyrox suficiente ficam de fora desta seção."
    )

    hyrox_impact_rows = []
    skipped = []

    for box_name, box_df in checkins.groupby("Box"):
        go_live = hyrox_go_live_month(
            box_df, min_monthly_checkins=int(hyrox_min_monthly)
        )
        if go_live is None:
            skipped.append(
                {"Box": box_name, "motivo": "Sem Hyrox (ou volume insuficiente)"}
            )
            continue

        overall = retention_monthly_cohort(box_df)
        if overall.empty:
            skipped.append(
                {"Box": box_name, "motivo": "Sem retenção mensal calculável"}
            )
            continue

        before = overall[overall["periodo"] < go_live]
        after = overall[overall["periodo"] >= go_live]
        if len(before) < int(hyrox_min_months_before):
            skipped.append(
                {
                    "Box": box_name,
                    "motivo": (
                        f"Só {len(before)} mês(es) pré-Hyrox "
                        f"(go-live {go_live.strftime('%Y-%m')})"
                    ),
                }
            )
            continue

        hyrox_only = box_df[box_df["Programa"].map(is_hyrox_program)]
        hyrox_impact_rows.append(
            {
                "Box": box_name,
                "go_live": go_live,
                "meses_antes": len(before),
                "meses_depois": len(after),
                "retencao_antes": before["retencao"].mean(),
                "retencao_depois": after["retencao"].mean() if len(after) else np.nan,
                "delta_pp": (
                    after["retencao"].mean() - before["retencao"].mean()
                    if len(after)
                    else np.nan
                ),
                "checkins_hyrox": int(len(hyrox_only)),
                "alunos_hyrox": int(hyrox_only["Cliente Limpo"].nunique()),
            }
        )

    impact = pd.DataFrame(hyrox_impact_rows)
    if impact.empty:
        st.warning(
            "Nenhuma box elegível para antes/depois. "
            "Ajuste o volume mínimo de go-live ou o mínimo de meses pré-Hyrox."
        )
    else:
        impact = impact.sort_values("delta_pp", ascending=False)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Boxes na análise", len(impact))
        c2.metric("Média retenção antes", format_pct(impact["retencao_antes"].mean()))
        c3.metric(
            "Média retenção depois", format_pct(impact["retencao_depois"].mean())
        )
        c4.metric(
            "Delta médio",
            (
                f"{impact['delta_pp'].mean():+.1%}"
                if impact["delta_pp"].notna().any()
                else "-"
            ),
        )

        show_impact = impact.copy()
        show_impact["go_live"] = show_impact["go_live"].dt.strftime("%Y-%m")
        show_impact["retencao_antes"] = show_impact["retencao_antes"].map(format_pct)
        show_impact["retencao_depois"] = show_impact["retencao_depois"].map(format_pct)
        show_impact["delta_pp"] = show_impact["delta_pp"].map(
            lambda v: f"{v:+.1%}" if pd.notna(v) else "-"
        )
        st.dataframe(show_impact, use_container_width=True, hide_index=True)

        fig = go.Figure()
        fig.add_trace(
            go.Bar(name="Antes Hyrox", x=impact["Box"], y=impact["retencao_antes"])
        )
        fig.add_trace(
            go.Bar(name="Depois Hyrox", x=impact["Box"], y=impact["retencao_depois"])
        )
        fig.update_layout(
            barmode="group",
            title="Retenção média da box — antes vs depois do Hyrox",
            yaxis_tickformat=".0%",
            yaxis_title="Retenção",
            xaxis_title="",
        )
        st.plotly_chart(fig, use_container_width=True)

    if skipped:
        with st.expander("Boxes fora da análise antes/depois"):
            st.dataframe(
                pd.DataFrame(skipped), use_container_width=True, hide_index=True
            )


with tab_pass:
    st.header("Gympass & Total Pass")
    st.caption(
        "Alunos Pass = Gympass + Total Pass (Wellhub conta como Gympass). "
        "A box tipicamente recebe valor cheio a partir de ~12–13 check-ins/mês no contrato Pass — "
        "por isso a média/mediana de check-ins por aluno importa tanto quanto o volume. "
        "Retenção = coorte M-1 → M **dentro do mesmo canal** (Pass→Pass, Contrato→Contrato)."
    )

    PASS_ORIGINS = {"Gympass", "Total Pass"}
    FULL_VALUE_CHECKINS = 12

    pass_f = checkins_f[checkins_f["Origem Grupo"].isin(PASS_ORIGINS)].copy()

    if pass_f.empty:
        st.info("Sem check-ins Gympass/Total Pass no filtro atual.")
    else:
        # --- student-month grain for Pass ---
        pass_student_month = (
            pass_f.groupby(["Box", "Mês", "Cliente Limpo", "Origem Grupo"])
            .size()
            .rename("checkins")
            .reset_index()
        )
        # pessoa pode ter Gympass e TP no mesmo mês; consolida check-ins
        pass_student_month_all = (
            pass_student_month.groupby(["Box", "Mês", "Cliente Limpo"], as_index=False)
            .agg(checkins=("checkins", "sum"))
        )

        monthly_alunos_pass = (
            pass_student_month_all.groupby(["Box", "Mês"])["Cliente Limpo"]
            .nunique()
            .rename("alunos_pass")
            .reset_index()
        )

        box_pass_stats = (
            monthly_alunos_pass.groupby("Box")
            .agg(
                alunos_pass_media_mes=("alunos_pass", "mean"),
                alunos_pass_mediana_mes=("alunos_pass", "median"),
                meses=("alunos_pass", "count"),
            )
            .reset_index()
        )
        box_checkin_stats = (
            pass_student_month_all.groupby("Box")
            .agg(
                checkins_media=("checkins", "mean"),
                checkins_mediana=("checkins", "median"),
                pct_valor_cheio=(
                    "checkins",
                    lambda s: (s >= FULL_VALUE_CHECKINS).mean(),
                ),
                alunos_pass_unicos_periodo=("Cliente Limpo", "nunique"),
                student_months=("Cliente Limpo", "size"),
            )
            .reset_index()
        )

        # breakdown Gympass / Total Pass volumes
        by_canal_month = (
            pass_student_month.groupby(["Box", "Mês", "Origem Grupo"])["Cliente Limpo"]
            .nunique()
            .rename("alunos")
            .reset_index()
        )
        canal_avg = (
            by_canal_month.groupby(["Box", "Origem Grupo"])["alunos"]
            .mean()
            .unstack(fill_value=0)
            .reset_index()
            .rename(
                columns={
                    "Gympass": "alunos_gympass_media_mes",
                    "Total Pass": "alunos_totalpass_media_mes",
                }
            )
        )
        for col in ["alunos_gympass_media_mes", "alunos_totalpass_media_mes"]:
            if col not in canal_avg.columns:
                canal_avg[col] = 0.0

        # Retenção por canal (histórico completo da box, recorte no período)
        period_lo = start_date.to_period("M").to_timestamp()
        period_hi = end_date.to_period("M").to_timestamp()

        def box_retention_for_origin(origin_filter, label):
            rows = []
            for box_name, box_df in checkins.groupby("Box"):
                if box_name not in selected_boxes:
                    continue
                subset = box_df[box_df["Origem Grupo"].isin(origin_filter)].copy()
                if subset.empty:
                    continue
                monthly = retention_monthly_cohort(subset)
                if monthly.empty:
                    continue
                in_period = monthly[
                    (monthly["periodo"] >= period_lo)
                    & (monthly["periodo"] <= period_hi)
                ]
                if in_period.empty:
                    continue
                rows.append(
                    {
                        "Box": box_name,
                        f"retencao_{label}": in_period["retencao"].mean(),
                        f"retencao_{label}_mediana": in_period["retencao"].median(),
                        f"meses_{label}": int(len(in_period)),
                    }
                )
            return pd.DataFrame(rows)

        ret_pass = box_retention_for_origin(PASS_ORIGINS, "pass")
        ret_gym = box_retention_for_origin({"Gympass"}, "gympass")
        ret_tp = box_retention_for_origin({"Total Pass"}, "totalpass")
        ret_contrato = box_retention_for_origin({"Contrato Box"}, "contrato")

        pass_ranking = (
            box_pass_stats.merge(box_checkin_stats, on="Box", how="left")
            .merge(canal_avg, on="Box", how="left")
            .merge(ret_pass, on="Box", how="left")
            .merge(ret_gym, on="Box", how="left")
            .merge(ret_tp, on="Box", how="left")
            .merge(ret_contrato, on="Box", how="left")
        )
        for col in [
            "retencao_pass",
            "retencao_gympass",
            "retencao_totalpass",
            "retencao_contrato",
        ]:
            if col not in pass_ranking.columns:
                pass_ranking[col] = np.nan
        pass_ranking["delta_retencao_pass_vs_contrato"] = (
            pass_ranking["retencao_pass"] - pass_ranking["retencao_contrato"]
        )
        pass_ranking["alunos_pass_media_mes"] = pass_ranking[
            "alunos_pass_media_mes"
        ].round(1)
        pass_ranking["alunos_pass_mediana_mes"] = pass_ranking[
            "alunos_pass_mediana_mes"
        ].round(1)
        pass_ranking["alunos_gympass_media_mes"] = pass_ranking[
            "alunos_gympass_media_mes"
        ].round(1)
        pass_ranking["alunos_totalpass_media_mes"] = pass_ranking[
            "alunos_totalpass_media_mes"
        ].round(1)
        pass_ranking["checkins_media"] = pass_ranking["checkins_media"].round(1)
        pass_ranking["checkins_mediana"] = pass_ranking["checkins_mediana"].round(1)

        # mínimo de student-months para destaques (evita box com 4 visitas)
        MIN_SM = 30
        highlightable = pass_ranking[
            pass_ranking["student_months"].fillna(0) >= MIN_SM
        ].copy()

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric(
            "Alunos Pass/mês (média rede)",
            format_num(monthly_alunos_pass["alunos_pass"].mean(), 0),
        )
        c2.metric(
            "Check-ins/aluno Pass (média)",
            format_num(pass_student_month_all["checkins"].mean(), 1),
        )
        c3.metric(
            "Check-ins/aluno Pass (mediana)",
            format_num(pass_student_month_all["checkins"].median(), 1),
        )
        c4.metric(
            f"% com ≥{FULL_VALUE_CHECKINS} check-ins",
            format_pct((pass_student_month_all["checkins"] >= FULL_VALUE_CHECKINS).mean()),
        )
        c5.metric(
            "Retenção Pass média rede",
            format_pct(pass_ranking["retencao_pass"].mean()),
        )

        st.subheader("Destaques — performance Pass")
        st.caption(
            f"Só boxes com ≥{MIN_SM} student-months Pass no filtro. "
            "Positivo = mais check-ins/aluno ou melhor retenção Pass; negativo = o inverso."
        )
        if highlightable.empty:
            st.info("Poucos dados Pass para montar destaques.")
        else:
            by_checkins = highlightable.sort_values("checkins_media", ascending=False)
            by_ret = highlightable.dropna(subset=["retencao_pass"]).sort_values(
                "retencao_pass", ascending=False
            )
            d1, d2 = st.columns(2)
            with d1:
                st.markdown("**Melhor média de check-ins Pass**")
                top_ci = by_checkins.head(3)
                for _, row in top_ci.iterrows():
                    st.write(
                        f"• **{row['Box']}** — {format_num(row['checkins_media'], 1)} "
                        f"check-ins/aluno (mediana {format_num(row['checkins_mediana'], 1)}; "
                        f"{format_pct(row['pct_valor_cheio'])} ≥{FULL_VALUE_CHECKINS})"
                    )
                st.markdown("**Melhor retenção Pass**")
                if by_ret.empty:
                    st.write("—")
                else:
                    for _, row in by_ret.head(3).iterrows():
                        st.write(
                            f"• **{row['Box']}** — {format_pct(row['retencao_pass'])} "
                            f"(contrato {format_pct(row['retencao_contrato'])})"
                        )
            with d2:
                st.markdown("**Pior média de check-ins Pass**")
                bottom_ci = by_checkins.tail(3).iloc[::-1]
                for _, row in bottom_ci.iterrows():
                    st.write(
                        f"• **{row['Box']}** — {format_num(row['checkins_media'], 1)} "
                        f"check-ins/aluno (mediana {format_num(row['checkins_mediana'], 1)}; "
                        f"{format_pct(row['pct_valor_cheio'])} ≥{FULL_VALUE_CHECKINS})"
                    )
                st.markdown("**Pior retenção Pass**")
                if by_ret.empty:
                    st.write("—")
                else:
                    for _, row in by_ret.tail(3).iloc[::-1].iterrows():
                        st.write(
                            f"• **{row['Box']}** — {format_pct(row['retencao_pass'])} "
                            f"(contrato {format_pct(row['retencao_contrato'])})"
                        )

        st.subheader("Comparativo por box")
        show_pass = pass_ranking.sort_values(
            "checkins_media", ascending=False
        ).copy()
        st.dataframe(
            show_pass.assign(
                alunos_pass_media_mes=lambda d: d["alunos_pass_media_mes"].map(
                    lambda v: format_num(v, 1)
                ),
                alunos_pass_mediana_mes=lambda d: d["alunos_pass_mediana_mes"].map(
                    lambda v: format_num(v, 1)
                ),
                alunos_gympass_media_mes=lambda d: d["alunos_gympass_media_mes"].map(
                    lambda v: format_num(v, 1)
                ),
                alunos_totalpass_media_mes=lambda d: d[
                    "alunos_totalpass_media_mes"
                ].map(lambda v: format_num(v, 1)),
                checkins_media=lambda d: d["checkins_media"].map(
                    lambda v: format_num(v, 1)
                ),
                checkins_mediana=lambda d: d["checkins_mediana"].map(
                    lambda v: format_num(v, 1)
                ),
                pct_valor_cheio=lambda d: d["pct_valor_cheio"].map(format_pct),
                retencao_pass=lambda d: d["retencao_pass"].map(format_pct),
                retencao_gympass=lambda d: d["retencao_gympass"].map(format_pct),
                retencao_totalpass=lambda d: d["retencao_totalpass"].map(format_pct),
                retencao_contrato=lambda d: d["retencao_contrato"].map(format_pct),
                delta_retencao_pass_vs_contrato=lambda d: d[
                    "delta_retencao_pass_vs_contrato"
                ].map(lambda v: f"{v:+.1%}" if pd.notna(v) else "-"),
            )[
                [
                    "Box",
                    "alunos_pass_media_mes",
                    "alunos_pass_mediana_mes",
                    "alunos_gympass_media_mes",
                    "alunos_totalpass_media_mes",
                    "checkins_media",
                    "checkins_mediana",
                    "pct_valor_cheio",
                    "retencao_pass",
                    "retencao_gympass",
                    "retencao_totalpass",
                    "retencao_contrato",
                    "delta_retencao_pass_vs_contrato",
                ]
            ],
            use_container_width=True,
            hide_index=True,
        )

        g1, g2 = st.columns(2)
        with g1:
            fig = px.bar(
                pass_ranking.sort_values("checkins_media", ascending=True),
                x="checkins_media",
                y="Box",
                orientation="h",
                title="Média de check-ins por aluno Pass",
            )
            fig.add_vline(
                x=FULL_VALUE_CHECKINS,
                line_dash="dash",
                annotation_text=f"valor cheio (~{FULL_VALUE_CHECKINS})",
            )
            fig.update_layout(xaxis_title="Check-ins/aluno (média)", yaxis_title="")
            st.plotly_chart(fig, use_container_width=True)
        with g2:
            ret_plot = pass_ranking.dropna(subset=["retencao_pass", "retencao_contrato"])
            if ret_plot.empty:
                st.info("Sem retenção Pass/Contrato comparável.")
            else:
                fig = go.Figure()
                fig.add_trace(
                    go.Bar(
                        name="Pass",
                        x=ret_plot["Box"],
                        y=ret_plot["retencao_pass"],
                    )
                )
                fig.add_trace(
                    go.Bar(
                        name="Contrato Box",
                        x=ret_plot["Box"],
                        y=ret_plot["retencao_contrato"],
                    )
                )
                fig.update_layout(
                    barmode="group",
                    title="Retenção média: Pass vs Contrato",
                    yaxis_tickformat=".0%",
                    yaxis_title="Retenção",
                )
                st.plotly_chart(fig, use_container_width=True)

        st.subheader("Evolução mensal — alunos Pass e check-ins/aluno")
        focus_box = st.selectbox(
            "Box",
            options=["Rede"] + sorted(pass_ranking["Box"].tolist()),
            key="pass_focus_box",
        )
        if focus_box == "Rede":
            evol_alunos = (
                monthly_alunos_pass.groupby("Mês")["alunos_pass"]
                .sum()
                .rename("alunos_pass")
                .reset_index()
            )
            evol_ci = (
                pass_student_month_all.groupby("Mês")
                .agg(
                    checkins_media=("checkins", "mean"),
                    checkins_mediana=("checkins", "median"),
                )
                .reset_index()
            )
        else:
            evol_alunos = monthly_alunos_pass[
                monthly_alunos_pass["Box"] == focus_box
            ][["Mês", "alunos_pass"]].copy()
            evol_ci = (
                pass_student_month_all[
                    pass_student_month_all["Box"] == focus_box
                ]
                .groupby("Mês")
                .agg(
                    checkins_media=("checkins", "mean"),
                    checkins_mediana=("checkins", "median"),
                )
                .reset_index()
            )

        e1, e2 = st.columns(2)
        with e1:
            fig = px.line(
                evol_alunos,
                x="Mês",
                y="alunos_pass",
                markers=True,
                title=f"Alunos Pass por mês — {focus_box}",
            )
            style_period_line(fig, evol_alunos["Mês"], kind="month")
            st.plotly_chart(fig, use_container_width=True)
        with e2:
            if evol_ci.empty:
                st.info("Sem série de check-ins.")
            else:
                fig = go.Figure()
                fig.add_trace(
                    go.Scatter(
                        name="Média",
                        x=evol_ci["Mês"],
                        y=evol_ci["checkins_media"],
                        mode="lines+markers",
                    )
                )
                fig.add_trace(
                    go.Scatter(
                        name="Mediana",
                        x=evol_ci["Mês"],
                        y=evol_ci["checkins_mediana"],
                        mode="lines+markers",
                    )
                )
                fig.add_hline(
                    y=FULL_VALUE_CHECKINS,
                    line_dash="dash",
                    annotation_text=f"~{FULL_VALUE_CHECKINS} valor cheio",
                )
                fig.update_layout(
                    title=f"Check-ins/aluno Pass — {focus_box}",
                    xaxis_title="Mês",
                    yaxis_title="Check-ins",
                )
                style_period_line(fig, evol_ci["Mês"], kind="month")
                st.plotly_chart(fig, use_container_width=True)

        extra_tabs.render_pass_conversion_section(
            checkins_f=checkins_f,
            selected_boxes=selected_boxes,
            minha_box=minha_box,
            format_pct=format_pct,
            format_num=format_num,
            apply_theme=apply_franchise_plotly_theme,
            color_minha=COLOR_MINHA_BOX,
            color_other=COLOR_OTHER,
        )


with tab_cohorts:
    extra_tabs.render_cohorts_tab(
        checkins_f=checkins_f,
        minha_box=minha_box,
        selected_boxes=selected_boxes,
        month_is_complete=month_is_complete,
        include_partial_month=include_partial_month,
        data_max_real=data_max_real,
        format_pct=format_pct,
        format_num=format_num,
        apply_theme=apply_franchise_plotly_theme,
        style_box_traces=style_box_traces,
        color_minha=COLOR_MINHA_BOX,
        color_rede=COLOR_REDE,
        color_other=COLOR_OTHER,
    )


with tab_base:
    extra_tabs.render_base_tab(
        checkins_f=checkins_f,
        minha_box=minha_box,
        selected_boxes=selected_boxes,
        month_is_complete=month_is_complete,
        include_partial_month=include_partial_month,
        data_max_real=data_max_real,
        format_pct=format_pct,
        format_num=format_num,
        apply_theme=apply_franchise_plotly_theme,
        color_minha=COLOR_MINHA_BOX,
        color_rede=COLOR_REDE,
        color_other=COLOR_OTHER,
    )


with tab_risco:
    extra_tabs.render_risco_tab(
        checkins_f=checkins_f,
        checkins_hist=checkins,
        minha_box=minha_box,
        selected_boxes=selected_boxes,
        format_pct=format_pct,
        format_num=format_num,
        apply_theme=apply_franchise_plotly_theme,
        color_minha=COLOR_MINHA_BOX,
        color_other=COLOR_OTHER,
    )


with tab_receita:
    extra_tabs.render_receita_tab(
        checkins_f=checkins_f,
        selected_boxes=selected_boxes,
        month_is_complete=month_is_complete,
        include_partial_month=include_partial_month,
        ticket_contrato=ticket_contrato,
        repasse_gympass=repasse_gympass,
        repasse_totalpass=repasse_totalpass,
        format_pct=format_pct,
        format_num=format_num,
        apply_theme=apply_franchise_plotly_theme,
        minha_box=minha_box,
        color_minha=COLOR_MINHA_BOX,
        color_other=COLOR_OTHER,
    )


with tab_extras:
    st.header("Programas extras — retenção")
    st.caption(
        "Visão simples da retenção coorte M-1 → M por programa não-core "
        "(fora de CrossFit/Cross/Cross Light/Kids). Inclui Hyrox e demais especialidades."
    )

    extras_base = checkins_f[~checkins_f["Programa"].map(is_core_program)].copy()
    if extras_base.empty:
        st.info("Sem check-ins de programas extras no filtro atual.")
    else:
        program_options = sorted(extras_base["Programa"].map(normalize_program).unique())
        # default: top volume extras excluding one-off events if possible
        volume = (
            extras_base.assign(ProgramaNorm=lambda d: d["Programa"].map(normalize_program))
            .groupby("ProgramaNorm")
            .size()
            .sort_values(ascending=False)
        )
        default_programs = volume.head(8).index.tolist()
        selected_programs = st.multiselect(
            "Programas",
            options=program_options,
            default=[p for p in default_programs if p in program_options],
            key="extra_programs",
        )

        if not selected_programs:
            st.warning("Selecione ao menos um programa.")
        else:
            extra_rows = []
            extra_series = []
            for program_name in selected_programs:
                prog_df = checkins[
                    checkins["Programa"].map(normalize_program) == program_name
                ].copy()
                if prog_df.empty:
                    continue
                # retenção do programa na rede (todas as boxes selecionadas juntas)
                network_ret = retention_monthly_cohort(prog_df)
                if network_ret.empty:
                    continue
                in_period = network_ret[
                    (network_ret["periodo"] >= start_date.to_period("M").to_timestamp())
                    & (network_ret["periodo"] <= end_date.to_period("M").to_timestamp())
                ]
                if in_period.empty:
                    continue
                tmp = in_period.copy()
                tmp["Programa"] = program_name
                extra_series.append(tmp)
                extra_rows.append(
                    {
                        "Programa": program_name,
                        "boxes": int(prog_df["Box"].nunique()),
                        "checkins": int(len(prog_df)),
                        "alunos": int(prog_df["Cliente Limpo"].nunique()),
                        "retencao_media": in_period["retencao"].mean(),
                        "retencao_mediana": in_period["retencao"].median(),
                        "meses": int(len(in_period)),
                    }
                )

            extras_summary = pd.DataFrame(extra_rows).sort_values(
                "retencao_media", ascending=False
            )
            if extras_summary.empty:
                st.info("Sem retenção calculável para os programas escolhidos.")
            else:
                st.dataframe(
                    extras_summary.assign(
                        retencao_media=lambda d: d["retencao_media"].map(format_pct),
                        retencao_mediana=lambda d: d["retencao_mediana"].map(format_pct),
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
                fig = px.bar(
                    extras_summary.sort_values("retencao_media", ascending=True),
                    x="retencao_media",
                    y="Programa",
                    orientation="h",
                    title="Retenção média por programa extra",
                )
                fig.update_layout(
                    xaxis_tickformat=".0%",
                    xaxis_title="Retenção média",
                    yaxis_title="",
                )
                st.plotly_chart(fig, use_container_width=True)

                if extra_series:
                    series_all = pd.concat(extra_series, ignore_index=True)
                    focus = st.selectbox(
                        "Evolução mensal do programa",
                        options=sorted(series_all["Programa"].unique()),
                        key="extra_program_focus",
                    )
                    focus_df = series_all[series_all["Programa"] == focus]
                    fig = px.line(
                        focus_df,
                        x="periodo",
                        y="retencao",
                        markers=True,
                        title=f"Retenção mensal — {focus}",
                    )
                    fig.update_layout(
                        yaxis_tickformat=".0%",
                        xaxis_title="Mês",
                        yaxis_title="Retenção",
                    )
                    style_period_line(fig, focus_df["periodo"], kind="month")
                    st.plotly_chart(fig, use_container_width=True)


with tab_data:
    st.header("Dados e validação")
    if manifest:
        st.write(
            {
                "source": manifest.get("source"),
                "demo": manifest.get("demo", False),
                "generated_at": manifest.get("generated_at"),
                "box_count": manifest.get("box_count"),
            }
        )
        st.dataframe(pd.DataFrame(manifest.get("boxes", [])), use_container_width=True)
        if manifest.get("errors"):
            st.error(manifest["errors"])

    st.subheader("Volumes no filtro atual")
    st.write(
        {
            "checkins_filtrados": len(checkins_f),
            "aulas_filtradas": len(aulas_f),
            "periodo": f"{start_date.date()} → {end_date.date()}",
            "data_max_real": str(pd.Timestamp(data_max_real).date()),
            "ultimo_mes_completo": (
                str(pd.Timestamp(LAST_COMPLETE_MONTH).date())
                if LAST_COMPLETE_MONTH is not None
                else None
            ),
            "incluir_mes_parcial": include_partial_month,
            "boxes": selected_boxes,
        }
    )

    st.subheader("Check-ins futuros descartados (data > hoje)")
    st.caption("Agendamentos não contam como presença.")
    if future_discarded_by_box.empty:
        st.info("Nenhuma linha futura descartada.")
    else:
        disc = future_discarded_by_box.copy()
        if selected_boxes:
            disc = disc[disc["Box"].isin(selected_boxes)]
        st.dataframe(
            disc.sort_values("linhas_futuras_descartadas", ascending=False),
            use_container_width=True,
            hide_index=True,
        )
        st.metric(
            "Total descartado",
            format_num(disc["linhas_futuras_descartadas"].sum(), 0),
        )

    st.subheader("Cobertura de ocupação por box")
    st.caption(
        "⚠️ Cobertura fraca = menos de 6 meses de dados ou média abaixo de 5 aulas/dia. "
        "Essas boxes podem ser excluídas da média de ocupação da rede pela sidebar."
    )
    if ocup_coverage.empty:
        st.info("Sem aulas no filtro para calcular cobertura.")
    else:
        cov = ocup_coverage.copy()
        cov["alerta"] = cov["cobertura_fraca"].map(lambda v: "⚠️" if v else "")
        cov["data_min"] = pd.to_datetime(cov["data_min"]).dt.date.astype(str)
        cov["data_max"] = pd.to_datetime(cov["data_max"]).dt.date.astype(str)
        st.dataframe(
            cov[
                [
                    "alerta",
                    "Box",
                    "data_min",
                    "data_max",
                    "dias_com_aula",
                    "aulas_total",
                    "aulas_por_dia_media",
                    "meses_cobertura",
                ]
            ].sort_values(["alerta", "Box"], ascending=[False, True]),
            use_container_width=True,
            hide_index=True,
        )
