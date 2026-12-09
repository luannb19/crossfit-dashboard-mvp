import json
import re
import unicodedata
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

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
    if pd.isna(value) or value is None:
        return "-"
    return f"{value:.1%}"


def format_num(value, decimals=1):
    if pd.isna(value) or value is None:
        return "-"
    return f"{value:.{decimals}f}"


def clean_client_name(name):
    name = str(name).strip()
    name = re.sub(r"\s+GYMPASS$", "", name, flags=re.IGNORECASE)
    name = re.sub(r"\s+TOTAL\s*PASS$", "", name, flags=re.IGNORECASE)
    name = re.sub(r"\s+", " ", name)
    return name.strip().upper()


def week_start(date_series):
    return date_series - pd.to_timedelta(date_series.dt.weekday, unit="D")


def month_start(date_series):
    return date_series.dt.to_period("M").dt.to_timestamp()


def style_period_line(fig, periods, kind="month"):
    periods = pd.to_datetime(pd.Series(periods), errors="coerce").dropna().sort_values()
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
checkins_all["Cliente Limpo"] = checkins_all["Cliente"].apply(clean_client_name)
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

available_boxes = sorted(checkins_all["Box"].dropna().unique())

st.sidebar.header("Filtros")
selected_boxes = st.sidebar.multiselect(
    "Boxes",
    options=available_boxes,
    default=available_boxes,
    key="franchise_boxes",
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

if not selected_boxes:
    st.warning("Selecione ao menos uma box.")
    st.stop()

checkins = checkins_all[checkins_all["Box"].isin(selected_boxes)].copy()
aulas = aulas_all[aulas_all["Box"].isin(selected_boxes)].copy()
aulas = aulas[aulas["Checkins Aula"] > ignore_classes_with_checkins_lte]
aulas = aulas[aulas["Data"].dt.weekday != 6]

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

active_cutoff = checkins_f["Data Base"].max() - timedelta(days=active_window_days)
active = (
    checkins_f[checkins_f["Data Base"] >= active_cutoff]
    .groupby("Box")["Cliente Limpo"]
    .nunique()
    .rename("alunos_ativos")
    .reset_index()
)

ocup_stats = (
    aulas_f.groupby("Box")
    .agg(
        ocupacao_media=("Ocupacao Pct", "mean"),
        ocupacao_mediana=("Ocupacao Pct", "median"),
        aulas=("Ocupacao Pct", "count"),
        media_alunos_aula=("Checkins Aula", "mean"),
    )
    .reset_index()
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
    retention_series.append(monthly)
    in_period = monthly[
        (monthly["periodo"] >= start_date.to_period("M").to_timestamp())
        & (monthly["periodo"] <= end_date.to_period("M").to_timestamp())
    ]
    retention_rows.append(
        {
            "Box": box_name,
            "retencao_media": in_period["retencao"].mean() if len(in_period) else np.nan,
            "retencao_mediana": in_period["retencao"].median() if len(in_period) else np.nan,
            "retencao_ultimo_mes": (
                in_period.sort_values("periodo")["retencao"].iloc[-1]
                if len(in_period)
                else np.nan
            ),
        }
    )

retention_stats = pd.DataFrame(retention_rows)
retention_all = (
    pd.concat(retention_series, ignore_index=True) if retention_series else pd.DataFrame()
)

ranking = daily_stats.merge(active, on="Box", how="left")
ranking = ranking.merge(ocup_stats, on="Box", how="left")
ranking = ranking.merge(retention_stats, on="Box", how="left")
ranking = ranking.sort_values("retencao_media", ascending=False)

tab_rank, tab_ret, tab_daily, tab_hours, tab_data = st.tabs(
    ["Ranking", "Retenção", "Check-ins / dia", "Horários", "Dados"]
)

with tab_rank:
    st.header("Ranking de boxes")
    st.caption(
        "Retenção = dos alunos que treinaram no mês anterior (M-1), quantos voltaram no mês (M). "
        "Retenção média no período = média dessas taxas mensais no filtro de datas "
        "(não é só o mês atual)."
    )
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Boxes no filtro", len(selected_boxes))
    c2.metric(
        "Retenção média rede",
        format_pct(ranking["retencao_media"].mean()),
    )
    c3.metric(
        "Check-ins/dia (média rede)",
        format_num(ranking["media_checkins_dia"].mean()),
    )
    c4.metric(
        "Ocupação média rede",
        format_pct(ranking["ocupacao_media"].mean()),
    )

    show = ranking.copy()
    show["retencao_media"] = show["retencao_media"].map(format_pct)
    show["retencao_mediana"] = show["retencao_mediana"].map(format_pct)
    show["retencao_ultimo_mes"] = show["retencao_ultimo_mes"].map(format_pct)
    show["media_checkins_dia"] = show["media_checkins_dia"].map(format_num)
    show["mediana_checkins_dia"] = show["mediana_checkins_dia"].map(format_num)
    show["ocupacao_media"] = show["ocupacao_media"].map(format_pct)
    show["ocupacao_mediana"] = show["ocupacao_mediana"].map(format_pct)
    show["media_alunos_aula"] = show["media_alunos_aula"].map(format_num)
    st.dataframe(show, use_container_width=True, hide_index=True)

    col1, col2 = st.columns(2)
    with col1:
        fig = px.bar(
            ranking.sort_values("retencao_media", ascending=True),
            x="retencao_media",
            y="Box",
            orientation="h",
            title="Retenção média no período",
        )
        fig.update_layout(xaxis_tickformat=".0%", xaxis_title="Retenção", yaxis_title="")
        st.plotly_chart(fig, use_container_width=True)
    with col2:
        fig = px.bar(
            ranking.sort_values("media_checkins_dia", ascending=True),
            x="media_checkins_dia",
            y="Box",
            orientation="h",
            title="Média de check-ins por dia",
        )
        fig.update_layout(xaxis_title="Check-ins/dia", yaxis_title="")
        st.plotly_chart(fig, use_container_width=True)

with tab_ret:
    st.header("Retenção mensal por box")
    st.caption(
        "Coorte mês a mês: base = alunos com check-in em M-1; "
        "retidos = interseção com alunos de M. "
        "A média no ranking é a média dessas taxas no período selecionado."
    )
    if retention_all.empty:
        st.info("Sem histórico suficiente para calcular retenção.")
    else:
        ret_f = retention_all[
            (retention_all["periodo"] >= start_date.to_period("M").to_timestamp())
            & (retention_all["periodo"] <= end_date.to_period("M").to_timestamp())
            & (retention_all["Box"].isin(selected_boxes))
        ].copy()
        network = (
            ret_f.groupby("periodo")
            .agg(retencao_media=("retencao", "mean"), retencao_mediana=("retencao", "median"))
            .reset_index()
        )

        fig = px.line(
            ret_f,
            x="periodo",
            y="retencao",
            color="Box",
            markers=True,
            title="Evolução da retenção mensal",
        )
        fig.update_layout(yaxis_tickformat=".0%", xaxis_title="Mês", yaxis_title="Retenção")
        style_period_line(fig, ret_f["periodo"], kind="month")
        st.plotly_chart(fig, use_container_width=True)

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
            title="Rede — média e mediana de retenção",
            yaxis_tickformat=".0%",
            xaxis_title="Mês",
            yaxis_title="Retenção",
        )
        style_period_line(fig, network["periodo"], kind="month")
        st.plotly_chart(fig, use_container_width=True)

        latest_period = ret_f["periodo"].max()
        latest = ret_f[ret_f["periodo"] == latest_period].sort_values("retencao", ascending=False)
        if not latest.empty:
            top = latest.iloc[0]
            bottom = latest.iloc[-1]
            c1, c2 = st.columns(2)
            c1.success(
                f"Melhor retenção no último mês ({latest_period.date()}): "
                f"**{top['Box']}** — {format_pct(top['retencao'])}"
            )
            c2.error(
                f"Pior retenção no último mês ({latest_period.date()}): "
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
    st.plotly_chart(fig, use_container_width=True)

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
    st.header("Melhores e piores horários")
    hour_base = aulas_f.dropna(subset=["Hora", "Ocupacao Pct"]).copy()
    hour_base["Hora"] = hour_base["Hora"].astype(int)

    network_slots = (
        hour_base.groupby(["Dia Semana", "Dia Semana EN", "Hora"])
        .agg(
            ocupacao_media=("Ocupacao Pct", "mean"),
            aulas=("Ocupacao Pct", "count"),
        )
        .reset_index()
    )
    network_slots = network_slots[network_slots["aulas"] >= 3]

    pivot = network_slots.pivot(index="Dia Semana", columns="Hora", values="ocupacao_media")
    ordered_pt = [WEEKDAY_PT[d] for d in WEEKDAY_ORDER if WEEKDAY_PT[d] in pivot.index]
    pivot = pivot.reindex(ordered_pt)
    fig = px.imshow(
        pivot,
        aspect="auto",
        text_auto=".0%",
        title="Heatmap rede — ocupação média por dia e horário",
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
        .agg(ocupacao_media=("Ocupacao Pct", "mean"), aulas=("Ocupacao Pct", "count"))
        .reset_index()
    )
    box_slots = box_slots[box_slots["aulas"] >= 2]
    network_lookup = network_slots.set_index(["Dia Semana", "Hora"])["ocupacao_media"]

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
            subset = subset.sort_values("delta_vs_rede", ascending=(mode != "best"))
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
        st.dataframe(slot_highlights(best_slots, "best"), use_container_width=True, hide_index=True)
    with h2:
        st.markdown("**Boxes abaixo da média nos piores horários**")
        st.dataframe(slot_highlights(worst_slots, "worst"), use_container_width=True, hide_index=True)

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
            "boxes": selected_boxes,
        }
    )
