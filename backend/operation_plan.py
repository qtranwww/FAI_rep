"""Assemble a compact agent-facing operation request into Canonical Plan v2.

Agents choose analytical meaning. Internal aliases, grain, relationship paths,
chart mappings, scope and linked selection remain backend-owned mechanics.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable

from .canonical_plan import PLAN_VERSION, CanonicalPlan, canonical_plan_from_dict
from .semantic_catalog import FIELDS, MEASURES, RELATIONSHIPS


OPERATION_KEYS = {
    "dimensions", "metrics", "filters", "relationships", "having", "sort",
    "limit", "derived_population", "chart",
}


def _items(value: Any, name: str, minimum: int, maximum: int) -> list[Dict[str, Any]]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError(f"{name} must contain {minimum} to {maximum} operation(s)")
    if any(not isinstance(item, dict) for item in value):
        raise ValueError(f"Each {name} operation must be an object")
    return value


def _unique_ref(preferred: str, used: set[str], label: str) -> str:
    if preferred in used:
        raise ValueError(f"Duplicate {label} reference '{preferred}'; provide distinct ref values")
    used.add(preferred)
    return preferred


def _resolve(reference: Any, references: Dict[str, str], label: str) -> str:
    if not isinstance(reference, str) or reference not in references:
        choices = ", ".join(sorted(references))
        raise ValueError(f"Unknown {label} reference '{reference}'; use one of: {choices}")
    return references[reference]


def _default_measure_ref(measure: str, aggregation: str) -> str:
    return {
        ("work_count", "count_distinct"): "work_count",
        ("citation", "raw"): "citation_count",
        ("citation", "avg"): "average_citations",
        ("citation", "sum"): "total_citations",
        ("open_access_percentage", "percentage"): "open_access_percentage",
        ("publication_growth", "growth"): "publication_growth",
    }.get((measure, aggregation), f"{aggregation}_{measure}")


def _required_relationships(
    dimensions: Iterable[Dict[str, Any]],
    filters: Iterable[Dict[str, Any]],
) -> set[str]:
    required = {
        FIELDS[item["field"]].relationship
        for item in dimensions
        if item.get("field") in FIELDS and FIELDS[item["field"]].relationship
    }
    required.update(
        FIELDS[item["field"]].relationship
        for item in filters
        if item.get("field") in FIELDS and FIELDS[item["field"]].relationship
    )
    return {value for value in required if value}


def assemble_operations(
    operations: Dict[str, Any],
    *,
    scope: Dict[str, Any],
    linked_selection: Dict[str, Any] | None,
    run_kind: str,
):
    if not isinstance(operations, dict):
        raise ValueError("Operations must be an object")
    unknown = set(operations) - OPERATION_KEYS
    if unknown:
        raise ValueError(f"Unknown operation field(s): {', '.join(sorted(unknown))}")

    dimension_ops = _items(operations.get("dimensions"), "dimensions", 1, 3)
    metric_ops = _items(operations.get("metrics"), "metrics", 1, 4)
    filter_ops = _items(operations.get("filters", []), "filters", 0, 8)
    used: set[str] = set()
    references: Dict[str, str] = {}
    dimension_aliases: Dict[str, tuple[str, str | None]] = {}
    dimensions: list[Dict[str, Any]] = []

    for item in dimension_ops:
        allowed = {"field", "ref", "bin_edges"}
        if set(item) - allowed:
            raise ValueError(f"Dimension '{item.get('field')}' has unsupported arguments")
        field = item.get("field")
        if field not in FIELDS or FIELDS[field].role not in {"dimension", "derived_dimension"}:
            raise ValueError(f"Unsupported dimension '{field}'")
        ref = item.get("ref", field)
        if not isinstance(ref, str):
            raise ValueError("Dimension ref must be text")
        alias = _unique_ref(ref, used, "result")
        label_alias = f"{alias}_label" if field in {
            "publication", "research_field", "author", "open_access_status"
        } else None
        if label_alias:
            _unique_ref(label_alias, used, "result")
        dimension = {"field": field, "alias": alias}
        if label_alias:
            dimension["label_alias"] = label_alias
        if "bin_edges" in item:
            dimension["bin_edges"] = item["bin_edges"]
        dimensions.append(dimension)
        dimension_aliases[ref] = (alias, label_alias)
        references[ref] = alias
        references.setdefault(field, alias)

    measures: list[Dict[str, Any]] = []
    measure_aliases: Dict[str, str] = {}
    for item in metric_ops:
        allowed = {"measure", "aggregation", "ref", "denominator_by"}
        if set(item) - allowed:
            raise ValueError(f"Metric '{item.get('measure')}' has unsupported arguments")
        measure = item.get("measure")
        aggregation = item.get("aggregation")
        if measure not in MEASURES:
            raise ValueError(f"Unsupported metric '{measure}'")
        if aggregation not in MEASURES[measure].aggregations:
            allowed_values = ", ".join(MEASURES[measure].aggregations)
            raise ValueError(
                f"Metric '{measure}' does not support aggregation '{aggregation}'; use {allowed_values}"
            )
        ref = item.get("ref", _default_measure_ref(measure, aggregation))
        if not isinstance(ref, str):
            raise ValueError("Metric ref must be text")
        alias = _unique_ref(ref, used, "result")
        denominator = item.get("denominator_by", [])
        if not isinstance(denominator, list):
            raise ValueError("denominator_by must be an array of dimension references")
        denominator_aliases = [
            _resolve(value, {key: val[0] for key, val in dimension_aliases.items()}, "denominator")
            for value in denominator
        ]
        measures.append(
            {
                "measure": measure,
                "aggregation": aggregation,
                "alias": alias,
                "denominator_dimensions": denominator_aliases,
            }
        )
        measure_aliases[ref] = alias
        references[ref] = alias
        references.setdefault(measure, alias)

    predicates: list[Dict[str, Any]] = []
    for item in filter_ops:
        allowed = {"field", "operator", "value", "source", "question_evidence"}
        if set(item) - allowed or not {"field", "operator", "value"}.issubset(item):
            raise ValueError("Each filter requires field, operator and value")
        if run_kind == "child" and (
            not isinstance(item.get("question_evidence"), str)
            or not item["question_evidence"].strip()
        ):
            raise ValueError(
                "Child fixed filters require question_evidence from the user's question; "
                "do not copy Root scope or linkedSelection values into filters"
            )
        predicate = dict(item)
        if "source" not in predicate and FIELDS[predicate["field"]].relationship:
            predicate["source"] = "relationship"
        predicates.append(predicate)

    explicit_relationships = operations.get("relationships", [])
    if not isinstance(explicit_relationships, list) or any(
        value not in RELATIONSHIPS for value in explicit_relationships
    ):
        raise ValueError("relationships must contain supported catalog identifiers")
    relationships = set(explicit_relationships) | _required_relationships(dimension_ops, filter_ops)

    having_ops = _items(operations.get("having", []), "having", 0, 4)
    having = []
    for item in having_ops:
        if set(item) != {"metric", "operator", "value"}:
            raise ValueError("Each having operation requires metric, operator and value")
        having.append(
            {
                "measure_alias": _resolve(item["metric"], measure_aliases, "metric"),
                "operator": item["operator"],
                "value": item["value"],
            }
        )

    sort_ops = _items(operations.get("sort", []), "sort", 0, 4)
    sort = []
    for item in sort_ops:
        if set(item) != {"by", "direction"}:
            raise ValueError("Each sort operation requires by and direction")
        sort.append(
            {
                "field": _resolve(item["by"], references, "sort"),
                "direction": item["direction"],
            }
        )

    population = None
    population_op = operations.get("derived_population")
    if population_op is not None:
        if not isinstance(population_op, dict) or set(population_op) - {
            "operation", "direction"
        }:
            raise ValueError("Invalid derived_population operation")
        if population_op.get("operation") != "single_ranked_fsu_author":
            raise ValueError("Only single_ranked_fsu_author is currently supported")
        if any(item["field"] == "author" for item in dimensions):
            raise ValueError(
                "single_ranked_fsu_author selects one author's works and cannot rank an author result dimension; "
                "for Top N authors use dimension author, work_count, descending sort and top-level limit"
            )
        relationships.add("authorship")
        population = {
            "operation": "top_related_entity",
            "relationship": "authorship",
            "entity_field": "author",
            "measure": "work_count",
            "direction": population_op.get("direction", "desc"),
            "limit": 1,
        }

    raw_measure = next(
        (measure for measure in measures if measure["aggregation"] == "raw"), None
    )
    grain = "work" if raw_measure else "group"
    first_dimension = dimensions[0]
    first_measure = measures[0]["alias"]
    year = next((item for item in dimensions if item["field"] == "publication_year"), None)
    publication = next((item for item in dimensions if item["field"] == "publication"), None)

    chart_op = operations.get("chart") or {}
    if isinstance(chart_op, str):
        chart_op = {"type": chart_op}
    if not isinstance(chart_op, dict) or set(chart_op) - {"type", "encodings"}:
        raise ValueError("chart must be a chart type or an object with type/encodings")
    chart_type = chart_op.get("type")
    if chart_type is None:
        if raw_measure and year and publication:
            chart_type = "scatter"
        elif any(measure["aggregation"] == "percentage" for measure in measures):
            chart_type = "donut"
        elif year:
            chart_type = "line"
        else:
            chart_type = "bar"

    primary_label = first_dimension.get("label_alias") or first_dimension["alias"]
    if chart_type == "line":
        x_alias = year["alias"] if year else first_dimension["alias"]
        encodings: Dict[str, str] = {"x": x_alias, "y": first_measure}
        series = next((item for item in dimensions if item["alias"] != x_alias), None)
        if series:
            encodings["color"] = series.get("label_alias") or series["alias"]
    elif chart_type == "scatter":
        if not year or not publication or not raw_measure:
            raise ValueError(
                "A scatter chart requires publication and publication_year dimensions plus a raw metric"
            )
        encodings = {
            "key": publication["alias"],
            "label": publication.get("label_alias") or publication["alias"],
            "x": year["alias"],
            "y": raw_measure["alias"],
        }
    else:
        encodings = {
            "key": first_dimension["alias"],
            "label": primary_label,
            "value": first_measure,
        }
        if len(dimensions) > 1:
            series = dimensions[1]
            encodings["color"] = series.get("label_alias") or series["alias"]

    supplied_encodings = chart_op.get("encodings", {})
    if not isinstance(supplied_encodings, dict):
        raise ValueError("chart.encodings must be an object")
    for channel, reference in supplied_encodings.items():
        if channel == "label" and reference in dimension_aliases:
            alias, label_alias = dimension_aliases[reference]
            encodings[channel] = label_alias or alias
        else:
            encodings[channel] = _resolve(reference, references, f"chart {channel}")

    selection_fields: list[str] = []
    if run_kind == "root":
        if chart_type == "scatter":
            selection_fields = [encodings["x"], encodings["y"]]
        elif chart_type == "line":
            selection_fields = [encodings["x"]]
        else:
            selection_fields = [encodings["key"]]

    payload = {
        "planVersion": PLAN_VERSION,
        "scope": scope,
        "grain": grain,
        "dimensions": dimensions,
        "measures": measures,
        "relationships": sorted(relationships),
        "predicates": predicates,
        "linkedSelection": linked_selection,
        "having": having,
        "sort": sort,
        "limit": operations.get("limit"),
        "population": population,
        "visualization": {
            "chart_type": chart_type,
            "encodings": encodings,
            "selection_fields": selection_fields,
        },
    }
    return canonical_plan_from_dict(
        payload,
        trusted_scope_id=scope.get("artifact_id") if run_kind == "child" else None,
    )


def compact_operations(plan: CanonicalPlan) -> Dict[str, Any]:
    """Represent an authoritative plan in the agent-facing operation vocabulary."""
    dimensions = [
        {
            "field": item.field,
            "ref": item.alias,
            **({"bin_edges": list(item.bin_edges)} if item.bin_edges else {}),
        }
        for item in plan.dimensions
    ]
    metrics = [
        {
            "measure": item.measure,
            "aggregation": item.aggregation,
            "ref": item.alias,
            **(
                {"denominator_by": list(item.denominator_dimensions)}
                if item.denominator_dimensions else {}
            ),
        }
        for item in plan.measures
    ]
    value: Dict[str, Any] = {
        "dimensions": dimensions,
        "metrics": metrics,
        "filters": [
            {
                "field": item.field,
                "operator": item.operator,
                "value": item.value,
                **({"source": item.source} if item.source != "fixed" else {}),
                **(
                    {"question_evidence": item.question_evidence}
                    if item.question_evidence else {}
                ),
            }
            for item in plan.predicates
        ],
        "relationships": list(plan.relationships),
        "having": [
            {
                "metric": item.measure_alias,
                "operator": item.operator,
                "value": item.value,
            }
            for item in plan.having
        ],
        "sort": [
            {"by": item.field, "direction": item.direction}
            for item in plan.sort
        ],
        "limit": plan.limit,
        "chart": plan.visualization.chart_type,
    }
    if plan.population is not None:
        value["derived_population"] = {
            "operation": "single_ranked_fsu_author",
            "direction": plan.population.direction,
        }
    return value


def analytical_signature(plan: CanonicalPlan) -> Dict[str, Any]:
    """Return only query-affecting state for revision no-op detection."""
    value = plan.to_dict()
    value.pop("visualization", None)
    value.pop("planVersion", None)
    return value
