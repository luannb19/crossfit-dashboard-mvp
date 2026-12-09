"""Testes de coortes: NaN em meses incompletos, filtros e conversão experimental."""

from __future__ import annotations

import numpy as np
import pandas as pd

from analytics.cohorts import (
    cohort_activity_matrix,
    cohort_retention_summary,
    experimental_to_student_conversion,
    is_experimental_name,
    prepare_cohort_checkins,
    strip_experimental_tag,
    survival_curve,
)


def _df(rows):
    df = pd.DataFrame(rows)
    df["Data Base"] = pd.to_datetime(df["Data Base"])
    return df


def test_experimental_name_helpers():
    assert is_experimental_name("ANA [EXPERIMENTAL]")
    assert is_experimental_name("ANA [AULA EXPERIMENTAL]")
    assert not is_experimental_name("ANA SILVA")
    assert strip_experimental_tag("ANA [EXPERIMENTAL]") == "ANA"
    assert strip_experimental_tag("VITORIA GARCIA [AULA EXPERIMENTAL]") == "VITORIA GARCIA"


def test_unobserved_offsets_are_nan_not_zero():
    # dados até 15/mar — mar incompleto; abr+ ainda não observados
    checkins = _df(
        [
            {"Box": "A", "Cliente Limpo": "SEED1", "Data Base": "2025-01-05", "Cliente": "SEED1"},
            {"Box": "A", "Cliente Limpo": "SEED2", "Data Base": "2025-01-06", "Cliente": "SEED2"},
            {"Box": "A", "Cliente Limpo": "BOB", "Data Base": "2025-02-05", "Cliente": "BOB"},
            {"Box": "A", "Cliente Limpo": "BOB", "Data Base": "2025-03-05", "Cliente": "BOB"},
        ]
    )
    data_max = pd.Timestamp("2025-03-15")
    mat = cohort_activity_matrix(checkins, max_offset=3, data_max=data_max)
    # coorte fev (BOB): M+0=fev completo, M+1=mar incompleto → NaN, M+2=abr → NaN
    bob = mat[(mat["coorte"] == pd.Timestamp("2025-02-01"))].sort_values("offset")
    assert not bob.empty
    m0 = bob[bob["offset"] == 0].iloc[0]
    assert m0["observado"] is True or m0["observado"] == True
    assert m0["pct_ativo"] == 1.0
    m1 = bob[bob["offset"] == 1].iloc[0]
    assert m1["observado"] is False or m1["observado"] == False
    assert pd.isna(m1["pct_ativo"])
    m2 = bob[bob["offset"] == 2].iloc[0]
    assert pd.isna(m2["pct_ativo"])


def test_survival_and_summary_skip_nan_weighted():
    mat = pd.DataFrame(
        [
            {
                "Box": "A",
                "coorte": pd.Timestamp("2025-01-01"),
                "offset": 3,
                "tamanho_coorte": 10,
                "ativos": 5,
                "pct_ativo": 0.5,
                "observado": True,
            },
            {
                "Box": "A",
                "coorte": pd.Timestamp("2025-02-01"),
                "offset": 3,
                "tamanho_coorte": 30,
                "ativos": np.nan,
                "pct_ativo": np.nan,
                "observado": False,
            },
            {
                "Box": "B",
                "coorte": pd.Timestamp("2025-01-01"),
                "offset": 3,
                "tamanho_coorte": 20,
                "ativos": 10,
                "pct_ativo": 0.5,
                "observado": True,
            },
        ]
    )
    summary = cohort_retention_summary(mat, offset=3)
    assert list(summary["Box"]) == ["A", "B"] or set(summary["Box"]) == {"A", "B"}
    a = summary[summary["Box"] == "A"].iloc[0]
    assert a["coortes"] == 1
    assert a["alunos"] == 10
    assert abs(a["pct_ativo"] - 0.5) < 1e-9

    # curva: offset 3 só com linhas observadas
    curve_src = pd.concat(
        [
            mat,
            pd.DataFrame(
                [
                    {
                        "Box": "A",
                        "coorte": pd.Timestamp("2025-01-01"),
                        "offset": 1,
                        "tamanho_coorte": 10,
                        "ativos": 8,
                        "pct_ativo": 0.8,
                        "observado": True,
                    },
                    {
                        "Box": "A",
                        "coorte": pd.Timestamp("2025-02-01"),
                        "offset": 1,
                        "tamanho_coorte": 30,
                        "ativos": 15,
                        "pct_ativo": 0.5,
                        "observado": True,
                    },
                ]
            ),
        ],
        ignore_index=True,
    )
    curve = survival_curve(curve_src)
    m1 = curve[curve["offset"] == 1].iloc[0]
    # média ponderada: (0.8*10 + 0.5*30) / 40 = 0.575
    assert abs(m1["media"] - 0.575) < 1e-9
    assert m1["coortes"] == 2
    assert m1["alunos"] == 40


def test_sem_experimentais_uses_first_non_exp_entry():
    checkins = _df(
        [
            {
                "Box": "A",
                "Cliente Limpo": "ANA [EXPERIMENTAL]",
                "Cliente": "ANA [EXPERIMENTAL]",
                "Data Base": "2025-02-01",
                "Origem Grupo": "Contrato Box",
            },
            {
                "Box": "A",
                "Cliente Limpo": "ANA",
                "Cliente": "ANA",
                "Data Base": "2025-03-10",
                "Origem Grupo": "Contrato Box",
            },
            {
                "Box": "A",
                "Cliente Limpo": "SEED",
                "Cliente": "SEED",
                "Data Base": "2025-01-05",
                "Origem Grupo": "Contrato Box",
            },
        ]
    )
    work = prepare_cohort_checkins(checkins, "Sem experimentais")
    assert not work["Cliente"].map(is_experimental_name).any()
    assert set(work["Cliente Limpo"]) == {"ANA", "SEED"}

    data_max = pd.Timestamp("2025-06-30")
    mat = cohort_activity_matrix(work, max_offset=1, data_max=data_max)
    # jan é 1º mês da box → descartado; ANA entra em mar
    assert set(pd.to_datetime(mat["coorte"]).dt.strftime("%Y-%m")) == {"2025-03"}


def test_prepare_so_pass_filter():
    checkins = _df(
        [
            {
                "Box": "A",
                "Cliente Limpo": "A",
                "Cliente": "A",
                "Data Base": "2025-02-01",
                "Origem Grupo": "Gympass",
            },
            {
                "Box": "A",
                "Cliente Limpo": "B",
                "Cliente": "B",
                "Data Base": "2025-02-01",
                "Origem Grupo": "Contrato Box",
            },
            {
                "Box": "A",
                "Cliente Limpo": "C",
                "Cliente": "C",
                "Data Base": "2025-02-01",
                "Origem Grupo": "Total Pass",
            },
        ]
    )
    work = prepare_cohort_checkins(checkins, "Só Pass")
    assert set(work["Origem Grupo"]) == {"Gympass", "Total Pass"}


def test_experimental_conversion_within_30_days():
    checkins = _df(
        [
            # converte em 10 dias
            {
                "Box": "A",
                "Cliente": "JOAO [EXPERIMENTAL]",
                "Cliente Limpo": "JOAO [EXPERIMENTAL]",
                "Data Base": "2025-03-01",
            },
            {
                "Box": "A",
                "Cliente": "JOAO",
                "Cliente Limpo": "JOAO",
                "Data Base": "2025-03-11",
            },
            # experimental sem conversão
            {
                "Box": "A",
                "Cliente": "MARIA [EXPERIMENTAL]",
                "Cliente Limpo": "MARIA [EXPERIMENTAL]",
                "Data Base": "2025-03-05",
            },
            # conversão fora da janela (40 dias)
            {
                "Box": "A",
                "Cliente": "PEDRO [AULA EXPERIMENTAL]",
                "Cliente Limpo": "PEDRO [AULA EXPERIMENTAL]",
                "Data Base": "2025-03-01",
            },
            {
                "Box": "A",
                "Cliente": "PEDRO",
                "Cliente Limpo": "PEDRO",
                "Data Base": "2025-04-10",
            },
        ]
    )
    out = experimental_to_student_conversion(checkins, window_days=30)
    mar = out[(out["Box"] == "A") & (out["Mês"] == pd.Timestamp("2025-03-01"))].iloc[0]
    assert mar["experimentais"] == 3
    assert mar["convertidos"] == 1
    assert abs(mar["taxa_conversao"] - 1 / 3) < 1e-9
