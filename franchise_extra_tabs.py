"""Abas extras do comparativo (Coortes, Base, Risco, Receita) + helpers de UI."""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from analytics.churn_risk import at_risk_students, churn_rate_by_frequency_drop
from analytics.cohorts import (
    cohort_activity_matrix,
    cohort_retention_summary,
    survival_curve,
)
from analytics.occupancy_slots import (
    classify_box_slots,
    missing_peak_slots,
    slot_occupancy_heatmap,
)
from analytics.pass_conversion import pass_to_contract_conversions
from analytics.peer_groups import nearest_peer_boxes, peer_benchmark_metrics
from analytics.revenue_sim import simulate_monthly_revenue
from analytics.student_base import monthly_base_flow


def _complete_only(df, month_col, month_is_complete, include_partial):
    if df.empty or include_partial:
        return df
    return df[df[month_col].map(month_is_complete)]


@st.cache_data(show_spinner=False)
def cached_cohort_matrix(_hash, checkins: pd.DataFrame, max_offset: int = 6, canal: str = "Todos"):
    work = checkins
    if canal == "Contrato":
        work = checkins[checkins["Origem Grupo"] == "Contrato Box"]
    elif canal == "Pass":
        work = checkins[checkins["Origem Grupo"].isin(["Gympass", "Total Pass"])]
    return cohort_activity_matrix(work, max_offset=max_offset)


@st.cache_data(show_spinner=False)
def cached_base_flow(_hash, checkins: pd.DataFrame):
    return monthly_base_flow(checkins)


@st.cache_data(show_spinner=False)
def cached_churn_rates(_hash, checkins: pd.DataFrame):
    return churn_rate_by_frequency_drop(checkins)


@st.cache_data(show_spinner=False)
def cached_pass_conversion(_hash, checkins: pd.DataFrame):
    return pass_to_contract_conversions(checkins)


@st.cache_data(show_spinner=False)
def cached_revenue(_hash, checkins: pd.DataFrame, ticket, gym, tp):
    return simulate_monthly_revenue(checkins, ticket, gym, tp)


def _frame_hash(df: pd.DataFrame) -> str:
    return f"{len(df)}|{df['Box'].nunique() if 'Box' in df.columns else 0}|{df['Data Base'].min() if 'Data Base' in df.columns else ''}|{df['Data Base'].max() if 'Data Base' in df.columns else ''}"


def render_cohorts_tab(
    *,
    checkins_f,
    minha_box,
    selected_boxes,
    month_is_complete,
    include_partial_month,
    format_pct,
    format_num,
    apply_theme,
    style_box_traces,
    color_minha,
    color_rede,
    color_other,
):
    st.header("Coortes de novos alunos")
    st.caption(
        "Coorte = mês do **primeiro check-in** na box (ignorando o 1º mês da base). "
        "Celula = % da coorte ainda ativo naquele offset. Use o seletor para ver o heatmap "
        "de qualquer box; barras e curva comparam a rede."
    )

    base = checkins_f[checkins_f["Box"].isin(selected_boxes)].copy()
    if base.empty:
        st.info("Sem check-ins no filtro.")
        return

    canal = st.radio(
        "Canal da coorte",
        options=["Todos", "Contrato", "Pass"],
        horizontal=True,
        key="cohort_canal",
    )
    matrix = cached_cohort_matrix(_frame_hash(base), base, max_offset=6, canal=canal)
    if matrix.empty:
        st.info("Sem coortes calculáveis (base curta demais?).")
        return
    matrix = _complete_only(matrix, "coorte", month_is_complete, include_partial_month)

    box_opts = sorted(matrix["Box"].unique())
    focus = st.selectbox(
        "Box do heatmap",
        options=box_opts,
        index=box_opts.index(minha_box) if minha_box in box_opts else 0,
        key="cohort_heatmap_box",
    )
    heat = matrix[matrix["Box"] == focus]
    if not heat.empty:
        pivot = heat.pivot_table(
            index="coorte", columns="offset", values="pct_ativo", aggfunc="mean"
        )
        pivot.index = pd.to_datetime(pivot.index).strftime("%Y-%m")
        fig = px.imshow(
            pivot,
            aspect="auto",
            color_continuous_scale="YlOrRd",
            labels=dict(x="Meses desde entrada", y="Coorte", color="% ativo"),
            title=f"Heatmap de coortes — {focus} ({canal})",
            text_auto=".0%",
        )
        apply_theme(fig)
        st.plotly_chart(fig, use_container_width=True)

    summary = cohort_retention_summary(matrix, offset=3)
    if not summary.empty:
        summary = summary.sort_values("pct_ativo", ascending=True)
        colors = [color_minha if b == minha_box else color_other for b in summary["Box"]]
        fig = go.Figure(
            go.Bar(
                x=summary["pct_ativo"],
                y=summary["Box"],
                orientation="h",
                marker_color=colors,
                text=[format_pct(v) for v in summary["pct_ativo"]],
                textposition="outside",
            )
        )
        fig.add_vline(
            x=summary["pct_ativo"].mean(),
            line_dash="dash",
            line_color=color_rede,
            annotation_text="média rede",
        )
        fig.update_layout(
            title="% ativo em M+3 por box",
            xaxis_tickformat=".0%",
            xaxis_title="",
            yaxis_title="",
        )
        apply_theme(fig)
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Barra destacada = Minha box; linha tracejada = média da rede.")

    # sobrevivência Minha box vs rede
    my_mat = matrix[matrix["Box"] == minha_box]
    rede_curve = survival_curve(matrix)
    my_curve = survival_curve(my_mat) if not my_mat.empty else pd.DataFrame()
    fig = go.Figure()
    if not rede_curve.empty:
        fig.add_trace(
            go.Scatter(
                name="P75 rede",
                x=rede_curve["offset"],
                y=rede_curve["p75"],
                mode="lines",
                line=dict(width=0),
                showlegend=False,
            )
        )
        fig.add_trace(
            go.Scatter(
                name="Faixa P25–P75",
                x=rede_curve["offset"],
                y=rede_curve["p25"],
                mode="lines",
                line=dict(width=0),
                fill="tonexty",
                fillcolor="rgba(31,78,121,0.15)",
            )
        )
        fig.add_trace(
            go.Scatter(
                name="Mediana rede",
                x=rede_curve["offset"],
                y=rede_curve["mediana"],
                mode="lines+markers",
                line=dict(color=color_rede, dash="dash"),
            )
        )
    if not my_curve.empty:
        fig.add_trace(
            go.Scatter(
                name=minha_box,
                x=my_curve["offset"],
                y=my_curve["mediana"],
                mode="lines+markers",
                line=dict(color=color_minha, width=3.5),
            )
        )
    fig.update_layout(
        title="Curva de sobrevivência (M0–M6)",
        xaxis_title="Meses desde entrada",
        yaxis_title="% ativo",
        yaxis_tickformat=".0%",
    )
    apply_theme(fig)
    st.plotly_chart(fig, use_container_width=True)


def render_base_tab(
    *,
    checkins_f,
    minha_box,
    selected_boxes,
    month_is_complete,
    include_partial_month,
    data_max_real,
    format_pct,
    format_num,
    apply_theme,
    color_minha,
    color_rede,
    color_other,
):
    st.header("Base de alunos — entradas e saídas")
    st.caption(
        "Novos = 1º check-in na box no mês (exceto 1º mês da base). "
        "Saídas = ativos em M-1 sem check-in em M. Retornos = voltam após gap. "
        "Barras divergentes para Minha box; tabela = média dos últimos 6 meses completos."
    )
    base_chk = checkins_f[checkins_f["Box"].isin(selected_boxes)]
    flow = cached_base_flow(_frame_hash(base_chk), base_chk)
    if flow.empty:
        st.info("Sem fluxo calculável.")
        return
    flow = _complete_only(flow, "Mês", month_is_complete, include_partial_month)
    my = flow[flow["Box"] == minha_box].sort_values("Mês")
    if my.empty:
        st.warning("Minha box sem dados de fluxo no filtro.")
    else:
        fig = go.Figure()
        fig.add_trace(
            go.Bar(
                name="Novos",
                x=my["Mês"],
                y=my["novos"],
                marker_color="#2E7D32",
            )
        )
        fig.add_trace(
            go.Bar(
                name="Retornos",
                x=my["Mês"],
                y=my["retornos"],
                marker_color="#66BB6A",
            )
        )
        fig.add_trace(
            go.Bar(
                name="Saídas",
                x=my["Mês"],
                y=-my["saidas"],
                marker_color="#C62828",
            )
        )
        fig.add_trace(
            go.Scatter(
                name="Base ativos",
                x=my["Mês"],
                y=my["base_final"],
                mode="lines+markers",
                yaxis="y2",
                line=dict(color=color_minha, width=3),
            )
        )
        fig.update_layout(
            barmode="relative",
            title=f"Entradas e saídas — {minha_box}",
            yaxis=dict(title="Fluxo"),
            yaxis2=dict(title="Base ativos", overlaying="y", side="right"),
        )
        apply_theme(fig)
        st.plotly_chart(fig, use_container_width=True)

    # últimos 6 meses completos
    months = sorted(flow["Mês"].unique())
    last6 = months[-6:] if len(months) >= 6 else months
    recent = flow[flow["Mês"].isin(last6)]
    cmp = (
        recent.groupby("Box", as_index=False)
        .agg(
            novos_media=("novos", "mean"),
            taxa_saida=("taxa_saida", "mean"),
            saldo_liquido=("entrada_liquida", "mean"),
            novos_pct_base=("novos_pct_base", "mean"),
            base_media=("base_final", "mean"),
        )
        .sort_values("novos_pct_base", ascending=False)
    )
    st.subheader("Comparativo — últimos 6 meses completos")
    show = cmp.copy()
    show.insert(
        0,
        "destaque",
        show["Box"].map(lambda b: "★" if b == minha_box else ""),
    )
    st.dataframe(
        show.assign(
            novos_media=lambda d: d["novos_media"].map(lambda v: format_num(v, 1)),
            taxa_saida=lambda d: d["taxa_saida"].map(format_pct),
            saldo_liquido=lambda d: d["saldo_liquido"].map(lambda v: format_num(v, 1)),
            novos_pct_base=lambda d: d["novos_pct_base"].map(format_pct),
            base_media=lambda d: d["base_media"].map(lambda v: format_num(v, 0)),
        ),
        use_container_width=True,
        hide_index=True,
    )
    if minha_box in cmp["Box"].values:
        row = cmp[cmp["Box"] == minha_box].iloc[0]
        st.metric(
            "Novos/mês como % da base (Minha box)",
            format_pct(row["novos_pct_base"]),
        )


def render_risco_tab(
    *,
    checkins_f,
    checkins_hist,
    minha_box,
    selected_boxes,
    format_pct,
    format_num,
    apply_theme,
    color_minha,
    color_other,
):
    st.header("Risco de saída — queda de frequência")
    st.caption(
        "Compara check-ins/semana nas últimas 4 semanas vs as 4 anteriores. "
        "Barras = taxa de saída no mês seguinte por faixa de queda. "
        "Lista acionável só da Minha box."
    )
    drop_thr = st.slider(
        "Limite de queda para lista acionável",
        min_value=0.25,
        max_value=0.8,
        value=0.5,
        step=0.05,
        key="risco_drop_thr",
    )
    with st.spinner("Calculando faixas de queda…"):
        base_chk = checkins_f[checkins_f["Box"].isin(selected_boxes)]
        rates = cached_churn_rates(_frame_hash(base_chk), base_chk)
    if rates.empty:
        st.info("Sem dados suficientes para risco de saída.")
    else:
        rede_rows = []
        for bucket, g in rates.groupby("bucket"):
            w = g["alunos"]
            rede_rows.append(
                {
                    "bucket": bucket,
                    "taxa_saida": float(np.average(g["taxa_saida"], weights=w))
                    if w.sum()
                    else np.nan,
                    "alunos": int(w.sum()),
                }
            )
        rede = pd.DataFrame(rede_rows)
        my_rates = rates[rates["Box"] == minha_box]
        c1, c2 = st.columns(2)
        with c1:
            fig = px.bar(
                rede,
                x="bucket",
                y="taxa_saida",
                title="Taxa de saída por faixa — Rede",
                text=rede["taxa_saida"].map(format_pct),
            )
            fig.update_layout(yaxis_tickformat=".0%", xaxis_title="", yaxis_title="")
            apply_theme(fig)
            st.plotly_chart(fig, use_container_width=True)
        with c2:
            if my_rates.empty:
                st.info("Sem faixas para Minha box.")
            else:
                fig = px.bar(
                    my_rates,
                    x="bucket",
                    y="taxa_saida",
                    title=f"Taxa de saída por faixa — {minha_box}",
                    text=my_rates["taxa_saida"].map(format_pct),
                    color_discrete_sequence=[color_minha],
                )
                fig.update_layout(yaxis_tickformat=".0%", xaxis_title="", yaxis_title="")
                apply_theme(fig)
                st.plotly_chart(fig, use_container_width=True)

    st.subheader(f"Lista acionável — {minha_box}")
    risk = at_risk_students(
        checkins_hist[checkins_hist["Box"] == minha_box],
        box=minha_box,
        drop_threshold=drop_thr,
    )
    if risk.empty:
        st.info("Nenhum aluno ativo com queda acima do limite.")
    else:
        st.dataframe(
            risk.assign(
                queda_pct=lambda d: d["queda_pct"].map(format_pct),
                freq_anterior=lambda d: d["freq_anterior"].map(lambda v: format_num(v, 2)),
                freq_atual=lambda d: d["freq_atual"].map(lambda v: format_num(v, 2)),
            ),
            use_container_width=True,
            hide_index=True,
        )
        csv = risk.to_csv(index=False).encode("utf-8")
        st.download_button(
            "Exportar CSV",
            data=csv,
            file_name=f"risco_saida_{minha_box.replace(' ', '_').lower()}.csv",
            mime="text/csv",
            key="risco_csv",
        )


def render_receita_tab(
    *,
    checkins_f,
    selected_boxes,
    month_is_complete,
    include_partial_month,
    ticket_contrato,
    repasse_gympass,
    repasse_totalpass,
    format_pct,
    format_num,
    apply_theme,
    minha_box,
    color_minha,
    color_other,
):
    st.header("Receita (simulação)")
    st.info(
        "O export SFRC **não traz valor de plano nem repasse Pass**. "
        "Os números abaixo usam os parâmetros do sidebar e são **estimativas**."
    )
    base_chk = checkins_f[checkins_f["Box"].isin(selected_boxes)]
    rev = cached_revenue(
        _frame_hash(base_chk),
        base_chk,
        ticket_contrato,
        repasse_gympass,
        repasse_totalpass,
    )
    if rev.empty:
        st.warning("Sem dados para simular.")
        return
    rev = _complete_only(rev, "Mês", month_is_complete, include_partial_month)
    by_box = (
        rev.groupby("Box", as_index=False)
        .agg(
            receita_total=("receita_total", "mean"),
            receita_contrato=("receita_contrato", "mean"),
            receita_pass=("receita_pass", "mean"),
            receita_por_aluno_contrato=("receita_por_aluno_contrato", "mean"),
            receita_por_aluno_pass=("receita_por_aluno_pass", "mean"),
            receita_por_checkin_pass=("receita_por_checkin_pass", "mean"),
        )
        .sort_values("receita_total", ascending=True)
    )
    colors = [color_minha if b == minha_box else color_other for b in by_box["Box"]]
    fig = go.Figure(
        go.Bar(
            x=by_box["receita_total"],
            y=by_box["Box"],
            orientation="h",
            marker_color=colors,
            text=[format_num(v, 0) for v in by_box["receita_total"]],
            textposition="outside",
        )
    )
    fig.update_layout(title="Receita mensal média estimada por box", xaxis_title="R$")
    apply_theme(fig)
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(
        by_box.assign(
            receita_total=lambda d: d["receita_total"].map(lambda v: format_num(v, 0)),
            receita_contrato=lambda d: d["receita_contrato"].map(lambda v: format_num(v, 0)),
            receita_pass=lambda d: d["receita_pass"].map(lambda v: format_num(v, 0)),
            receita_por_aluno_contrato=lambda d: d["receita_por_aluno_contrato"].map(
                lambda v: format_num(v, 0)
            ),
            receita_por_aluno_pass=lambda d: d["receita_por_aluno_pass"].map(
                lambda v: format_num(v, 0)
            ),
            receita_por_checkin_pass=lambda d: d["receita_por_checkin_pass"].map(
                lambda v: format_num(v, 1)
            ),
        ),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(
        f"Ticket contrato simulado R$ {ticket_contrato:.0f} · "
        f"repasse Gympass R$ {repasse_gympass:.2f}/check-in · "
        f"Total Pass R$ {repasse_totalpass:.2f}/check-in (teto 12 check-ins)."
    )


def render_pass_conversion_section(
    *,
    checkins_f,
    selected_boxes,
    minha_box,
    format_pct,
    format_num,
    apply_theme,
    color_minha,
    color_other,
):
    st.subheader("Pass como porta de entrada → Contrato")
    base_chk = checkins_f[checkins_f["Box"].isin(selected_boxes)]
    summary, aviso = cached_pass_conversion(_frame_hash(base_chk), base_chk)
    st.info(aviso)
    if summary.empty:
        st.warning("Sem conversões calculáveis.")
        return
    plot = summary.dropna(subset=["taxa_conversao"]).sort_values(
        "taxa_conversao", ascending=True
    )
    colors = [color_minha if b == minha_box else color_other for b in plot["Box"]]
    fig = go.Figure(
        go.Bar(
            x=plot["taxa_conversao"],
            y=plot["Box"],
            orientation="h",
            marker_color=colors,
            text=[format_pct(v) for v in plot["taxa_conversao"]],
            textposition="outside",
        )
    )
    fig.update_layout(
        title="Taxa de conversão Pass → Contrato",
        xaxis_tickformat=".0%",
    )
    apply_theme(fig)
    st.plotly_chart(fig, use_container_width=True)

    details = summary.attrs.get("details", pd.DataFrame())
    if details is not None and not details.empty:
        fig = px.histogram(
            details,
            x="dias_ate_conversao",
            nbins=20,
            title="Tempo até conversão (dias)",
        )
        apply_theme(fig)
        st.plotly_chart(fig, use_container_width=True)
    st.dataframe(
        summary.assign(
            taxa_conversao=lambda d: d["taxa_conversao"].map(format_pct),
            dias_ate_conversao_media=lambda d: d["dias_ate_conversao_media"].map(
                lambda v: format_num(v, 0)
            ),
            checkins_antes_media=lambda d: d["checkins_antes_media"].map(
                lambda v: format_num(v, 1)
            ),
        ),
        use_container_width=True,
        hide_index=True,
    )


def render_hours_capacity_section(
    *,
    aulas_f,
    minha_box,
    format_pct,
    apply_theme,
):
    st.subheader("Ocupação vs capacidade")
    heat = slot_occupancy_heatmap(aulas_f, weekdays_only=True)
    if heat.empty:
        st.info("Sem aulas para heatmap.")
        return
    if heat.attrs.get("has_capacity"):
        st.caption("Ocupação = check-ins / capacidade da aula (quando disponível).")
    else:
        st.info("Capacidade ausente em parte dos dados — usando Ocupacao Pct já calculada.")

    for label, subset in [
        ("Rede", heat),
        (minha_box, heat[heat["Box"] == minha_box]),
    ]:
        if subset.empty:
            continue
        pivot = (
            subset.groupby(["Dia Semana", "Hora"])
            .agg(ocupacao_media=("ocupacao_media", "mean"), aulas=("aulas", "sum"))
            .reset_index()
        )
        # order weekdays
        order = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta"]
        mat = pivot.pivot(index="Dia Semana", columns="Hora", values="ocupacao_media")
        mat = mat.reindex([d for d in order if d in mat.index])
        fig = px.imshow(
            mat,
            aspect="auto",
            color_continuous_scale="YlOrRd",
            title=f"Heatmap ocupação — {label}",
            text_auto=".0%",
        )
        apply_theme(fig)
        st.plotly_chart(fig, use_container_width=True)

    classified = classify_box_slots(aulas_f, minha_box)
    if not classified.empty:
        st.markdown(f"**Classificação de horários — {minha_box}**")
        st.dataframe(
            classified.assign(
                ocupacao_media=lambda d: d["ocupacao_media"].map(format_pct),
                slot=lambda d: d["Dia Semana"] + " " + d["Hora"].astype(str) + "h",
            )[["slot", "ocupacao_media", "meses_altos", "meses_baixos", "acao"]],
            use_container_width=True,
            hide_index=True,
        )
    missing = missing_peak_slots(aulas_f, minha_box)
    if missing.empty:
        st.caption("Nenhum horário quente em outras boxes que a Minha box não ofereça.")
    else:
        st.markdown("**Horários que lotam em outras boxes e a Minha box não oferece**")
        st.dataframe(
            missing.assign(
                ocupacao_media_outras=lambda d: d["ocupacao_media_outras"].map(format_pct),
                slot=lambda d: d["Dia Semana"] + " " + d["Hora"].astype(str) + "h",
            )[["slot", "boxes_quentes", "ocupacao_media_outras"]],
            use_container_width=True,
            hide_index=True,
        )


def build_peer_features(ranking, ocup_coverage, checkins_f, pass_stats=None):
    """Monta features para peers: alunos/mês, % pass, aulas/dia."""
    feats = ranking[["Box", "media_alunos_unicos_mes"]].copy()
    feats = feats.rename(columns={"media_alunos_unicos_mes": "alunos_ativos_mes"})
    if ocup_coverage is not None and not ocup_coverage.empty:
        feats = feats.merge(
            ocup_coverage[["Box", "aulas_por_dia_media"]], on="Box", how="left"
        )
    else:
        feats["aulas_por_dia_media"] = np.nan

    # % pass aproximado no período
    if "Origem Grupo" in checkins_f.columns:
        tot = checkins_f.groupby("Box")["Cliente Limpo"].nunique()
        pas = (
            checkins_f[checkins_f["Origem Grupo"].isin(["Gympass", "Total Pass"])]
            .groupby("Box")["Cliente Limpo"]
            .nunique()
        )
        pct = (pas / tot).rename("pct_pass").reset_index()
        feats = feats.merge(pct, on="Box", how="left")
    else:
        feats["pct_pass"] = np.nan
    return feats


def render_peers_on_minha_box(
    *,
    ranking,
    ocup_coverage,
    checkins_f,
    minha_box,
    compare_scope,
    peer_boxes,
    format_pct,
    format_num,
    apply_theme,
    color_minha,
    color_rede,
):
    st.subheader("Benchmark com boxes parecidas")
    feats = build_peer_features(ranking, ocup_coverage, checkins_f)
    peers = nearest_peer_boxes(feats, minha_box, n=4)
    if peers.empty:
        st.info("Não foi possível montar o grupo de pares.")
        return peers
    st.markdown("**Pares mais próximos** (alunos/mês, % Pass, aulas/dia):")
    st.dataframe(peers, use_container_width=True, hide_index=True)

    metric_cols = [
        c
        for c in [
            "retencao_media",
            "media_alunos_unicos_mes",
            "media_checkins_dia",
            "ocupacao_media",
        ]
        if c in ranking.columns
    ]
    bench = peer_benchmark_metrics(
        ranking,
        minha_box,
        peer_boxes if compare_scope == "Boxes parecidas" else ranking["Box"].tolist(),
        metric_cols,
    )
    if bench.empty:
        return peers
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name=minha_box,
            x=bench["metrica"],
            y=bench["minha_box"],
            marker_color=color_minha,
        )
    )
    fig.add_trace(
        go.Bar(
            name="Mediana referência",
            x=bench["metrica"],
            y=bench["mediana_pares"],
            marker_color=color_rede,
        )
    )
    fig.update_layout(barmode="group", title=f"Minha box vs {compare_scope}")
    apply_theme(fig)
    st.plotly_chart(fig, use_container_width=True)
    return peers
