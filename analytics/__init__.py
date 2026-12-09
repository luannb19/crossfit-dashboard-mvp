"""Cálculos reutilizáveis do comparativo de franquias SFRC."""

from analytics.student_base import (
    active_students_by_month,
    first_seen_by_student,
    is_churned_month,
    is_new_month,
    is_returning_month,
    monthly_base_flow,
)
from analytics.cohorts import (
    cohort_activity_matrix,
    cohort_retention_summary,
    experimental_to_student_conversion,
    prepare_cohort_checkins,
    survival_curve,
)
from analytics.churn_risk import (
    at_risk_students,
    churn_rate_by_frequency_drop,
    frequency_drop_features,
)
from analytics.occupancy_slots import (
    classify_box_slots,
    missing_peak_slots,
    slot_occupancy_heatmap,
)
from analytics.pass_conversion import pass_to_contract_conversions
from analytics.revenue_sim import simulate_monthly_revenue
from analytics.peer_groups import nearest_peer_boxes, peer_benchmark_metrics

__all__ = [
    "active_students_by_month",
    "first_seen_by_student",
    "is_churned_month",
    "is_new_month",
    "is_returning_month",
    "monthly_base_flow",
    "cohort_activity_matrix",
    "cohort_retention_summary",
    "experimental_to_student_conversion",
    "prepare_cohort_checkins",
    "survival_curve",
    "frequency_drop_features",
    "churn_rate_by_frequency_drop",
    "at_risk_students",
    "slot_occupancy_heatmap",
    "classify_box_slots",
    "missing_peak_slots",
    "pass_to_contract_conversions",
    "simulate_monthly_revenue",
    "nearest_peer_boxes",
    "peer_benchmark_metrics",
]
