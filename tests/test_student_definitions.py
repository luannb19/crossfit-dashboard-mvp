"""Testes das definições de novo, saída e retorno."""

from __future__ import annotations

import pandas as pd

from analytics.student_base import (
    first_seen_by_student,
    is_churned_month,
    is_new_month,
    is_returning_month,
    monthly_base_flow,
)


def _df(rows):
    return pd.DataFrame(rows)


def test_is_new_month_skips_box_first_month():
    checkins = _df(
        [
            {"Box": "A", "Cliente Limpo": "ANA", "Data Base": "2025-01-10"},
            {"Box": "A", "Cliente Limpo": "BOB", "Data Base": "2025-02-05"},
            {"Box": "A", "Cliente Limpo": "BOB", "Data Base": "2025-03-01"},
        ]
    )
    checkins["Data Base"] = pd.to_datetime(checkins["Data Base"])
    checkins["Mês"] = checkins["Data Base"].dt.to_period("M").dt.to_timestamp()
    fs = first_seen_by_student(checkins)
    box_first = checkins["Mês"].min()
    assert is_new_month("A", "2025-01-01", "ANA", fs, box_first) is False
    assert is_new_month("A", "2025-02-01", "BOB", fs, box_first) is True


def test_is_churned_and_returning():
    prev = {"ANA", "BOB"}
    curr = {"ANA", "CARLA"}
    ever = {"ANA", "BOB", "CARLA"}
    assert is_churned_month(prev, curr, "BOB") is True
    assert is_churned_month(prev, curr, "ANA") is False
    assert is_returning_month(prev, curr, ever - curr, "CARLA") is False
    # CARLA was ever before but not in prev
    ever_before = {"CARLA"}
    assert is_returning_month({"ANA"}, {"ANA", "CARLA"}, ever_before, "CARLA") is True
    assert is_returning_month({"ANA"}, {"ANA", "DAN"}, ever_before, "DAN") is False


def test_monthly_base_flow_counts():
    checkins = _df(
        [
            # jan (primeiro mês da box — novos=0)
            {"Box": "A", "Cliente Limpo": "ANA", "Data Base": "2025-01-05"},
            {"Box": "A", "Cliente Limpo": "BOB", "Data Base": "2025-01-06"},
            # fev: ANA fica, BOB sai, CARLA nova
            {"Box": "A", "Cliente Limpo": "ANA", "Data Base": "2025-02-05"},
            {"Box": "A", "Cliente Limpo": "CARLA", "Data Base": "2025-02-06"},
            # mar: ANA, CARLA, BOB volta
            {"Box": "A", "Cliente Limpo": "ANA", "Data Base": "2025-03-05"},
            {"Box": "A", "Cliente Limpo": "CARLA", "Data Base": "2025-03-06"},
            {"Box": "A", "Cliente Limpo": "BOB", "Data Base": "2025-03-07"},
        ]
    )
    checkins["Data Base"] = pd.to_datetime(checkins["Data Base"])
    flow = monthly_base_flow(checkins).sort_values("Mês")
    assert list(flow["novos"]) == [0, 1, 0]
    assert list(flow["saidas"]) == [0, 1, 0]
    assert list(flow["retornos"]) == [0, 0, 1]
    assert list(flow["base_final"]) == [2, 2, 3]
