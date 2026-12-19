from typing import Any, Dict

from .canonical_plan import CanonicalPlan


FIELD_LABELS = {
    "publication": "publication",
    "publication_year": "publication year",
    "research_field": "research field",
    "author": "author",
    "open_access_status": "open-access status",
    "citation_bin": "citation range",
}

MEASURE_LABELS = {
    ("work_count", "count_distinct"): "distinct publications",
    ("citation", "raw"): "citations",
    ("citation", "avg"): "average citations",
    ("citation", "sum"): "total citations",
    ("open_access_percentage", "percentage"): "open-access percentage",
    ("publication_growth", "growth"): "publication growth",
}


def describe_plan(plan: CanonicalPlan, row_count: int) -> Dict[str, Any]:
    dimension_label = ", ".join(
        FIELD_LABELS[dimension.field] for dimension in plan.dimensions
    )
    metric_label = ", ".join(
        MEASURE_LABELS[(measure.measure, measure.aggregation)]
        for measure in plan.measures
    )
    title = (
        f"{metric_label.capitalize()} by {dimension_label}"
        if dimension_label
        else metric_label.capitalize()
    )
    scope_label = (
        "finalized Root membership"
        if plan.scope.kind == "root_membership"
        else "OpenAlex snapshot works"
    )
    constraint_count = len(plan.predicates) + (1 if plan.linked_selection else 0)
    result_label = "No matching rows" if row_count == 0 else f"Returned {row_count} rows"
    description = (
        f"{metric_label.capitalize()} over {scope_label}; "
        f"{constraint_count} active constraint(s). {result_label}."
    )
    return {
        "title": title,
        "description": description,
        "scopeLabel": scope_label,
        "metricLabel": metric_label,
    }
