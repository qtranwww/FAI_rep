import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .semantic_catalog import (
    CHART_TYPES,
    FIELDS,
    MEASURES,
    OPERATORS,
    RELATIONSHIPS,
)


PLAN_VERSION = 2
MAX_LIMIT = 50
ALIAS_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,47}$")


class PlanValidationError(ValueError):
    pass


@dataclass(frozen=True)
class ScopeSpec:
    kind: str
    artifact_id: Optional[str] = None


@dataclass(frozen=True)
class PredicateSpec:
    field: str
    operator: str
    value: Any
    source: str = "fixed"
    question_evidence: Optional[str] = None


@dataclass(frozen=True)
class DimensionSpec:
    field: str
    alias: str
    label_alias: Optional[str] = None
    bin_edges: Tuple[int, ...] = ()


@dataclass(frozen=True)
class MeasurePlan:
    measure: str
    aggregation: str
    alias: str
    denominator_dimensions: Tuple[str, ...] = ()


@dataclass(frozen=True)
class HavingSpec:
    measure_alias: str
    operator: str
    value: float


@dataclass(frozen=True)
class SortSpec:
    field: str
    direction: str


@dataclass(frozen=True)
class PopulationSpec:
    operation: str
    relationship: str
    entity_field: str
    measure: str
    direction: str = "desc"
    limit: int = 1


@dataclass(frozen=True)
class VisualizationSpec:
    chart_type: str
    encodings: Dict[str, str]
    selection_fields: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CanonicalPlan:
    scope: ScopeSpec
    grain: str
    dimensions: Tuple[DimensionSpec, ...]
    measures: Tuple[MeasurePlan, ...]
    relationships: Tuple[str, ...] = ()
    predicates: Tuple[PredicateSpec, ...] = ()
    linked_selection: Optional[Dict[str, Any]] = None
    having: Tuple[HavingSpec, ...] = ()
    sort: Tuple[SortSpec, ...] = ()
    limit: Optional[int] = None
    population: Optional[PopulationSpec] = None
    visualization: VisualizationSpec = field(
        default_factory=lambda: VisualizationSpec("bar", {})
    )
    plan_version: int = PLAN_VERSION

    def to_dict(self) -> Dict[str, Any]:
        def json_ready(item: Any) -> Any:
            if isinstance(item, tuple):
                return [json_ready(value) for value in item]
            if isinstance(item, dict):
                return {key: json_ready(value) for key, value in item.items()}
            return item

        value = json_ready(asdict(self))
        value["planVersion"] = value.pop("plan_version")
        value["linkedSelection"] = value.pop("linked_selection")
        return value


def _alias(value: Any, label: str) -> str:
    if not isinstance(value, str) or not ALIAS_PATTERN.fullmatch(value):
        raise PlanValidationError(f"Invalid {label} alias")
    return value


def _predicate(value: Dict[str, Any]) -> PredicateSpec:
    if not isinstance(value, dict) or set(value) - {
        "field", "operator", "value", "source", "question_evidence"
    }:
        raise PlanValidationError("Invalid predicate schema")
    field_id = value.get("field")
    operator = value.get("operator")
    source = value.get("source", "fixed")
    if field_id not in FIELDS or operator not in OPERATORS:
        raise PlanValidationError("Unsupported predicate field or operator")
    if source not in {"fixed", "relationship"}:
        raise PlanValidationError("Unsupported predicate source")
    raw = value.get("value")
    question_evidence = value.get("question_evidence")
    if question_evidence is not None and (
        not isinstance(question_evidence, str)
        or not question_evidence.strip()
        or len(question_evidence) > 240
    ):
        raise PlanValidationError("Predicate question evidence must be concise text")
    field_type = FIELDS[field_id].value_type
    if source == "fixed" and field_id not in {
        "publication_year", "cited_by_count", "open_access_status"
    }:
        raise PlanValidationError("Field is not available as a fixed work predicate")
    if source == "relationship" and field_id not in {
        "authorship.is_fsu_affiliated", "research_field"
    }:
        raise PlanValidationError("Unsupported relationship predicate")
    if source == "relationship" and (
        (field_id == "authorship.is_fsu_affiliated" and operator != "eq")
        or (field_id == "research_field" and operator not in {"eq", "in"})
    ):
        raise PlanValidationError("This relationship predicate does not support that operator")
    if operator == "between":
        if (
            field_type != "integer"
            or
            not isinstance(raw, list)
            or len(raw) != 2
            or any(isinstance(item, bool) or not isinstance(item, int) for item in raw)
            or raw[0] > raw[1]
        ):
            raise PlanValidationError("Invalid between predicate")
    elif operator == "in":
        if (
            not isinstance(raw, list)
            or not raw
            or field_type not in {"integer", "category"}
            or any(
                isinstance(item, bool)
                or (field_type == "integer" and not isinstance(item, int))
                or (field_type == "category" and not isinstance(item, str))
                for item in raw
            )
        ):
            raise PlanValidationError("Invalid in predicate")
    elif operator != "eq" and field_type in {"boolean", "category"}:
        raise PlanValidationError("This predicate type supports only equality or IN")
    elif field_type == "boolean" and not isinstance(raw, bool):
        raise PlanValidationError("Boolean predicate requires a boolean")
    elif field_type == "category" and operator == "eq" and (
        not isinstance(raw, str) or not raw
    ):
        raise PlanValidationError("Category equality requires text")
    elif field_type == "integer" and (
        isinstance(raw, bool) or not isinstance(raw, int)
    ):
        raise PlanValidationError("Numeric predicate requires a number")
    if field_id == "cited_by_count":
        values = raw if isinstance(raw, list) else [raw]
        if any(value < 0 for value in values):
            raise PlanValidationError("Citation predicates cannot be negative")
    if field_id == "publication_year":
        values = raw if isinstance(raw, list) else [raw]
        if any(value < 2020 or value > 2025 for value in values):
            raise PlanValidationError("Publication years must be inside the snapshot")
    if field_id == "open_access_status":
        values = raw if isinstance(raw, list) else [raw]
        if any(value not in {"open", "closed", "unknown"} for value in values):
            raise PlanValidationError("Invalid open-access category")
    return PredicateSpec(
        str(field_id), str(operator), raw, str(source),
        question_evidence.strip() if question_evidence is not None else None,
    )


def canonical_plan_from_dict(
    payload: Dict[str, Any],
    *,
    trusted_scope_id: Optional[str] = None,
) -> CanonicalPlan:
    if not isinstance(payload, dict):
        raise PlanValidationError("Canonical plan must be an object")
    allowed = {
        "planVersion", "scope", "grain", "dimensions", "measures",
        "relationships", "predicates", "linkedSelection", "having", "sort",
        "limit", "population", "visualization",
    }
    if set(payload) - allowed or payload.get("planVersion") != PLAN_VERSION:
        raise PlanValidationError("Unsupported canonical plan version or fields")

    scope_value = payload.get("scope")
    if not isinstance(scope_value, dict) or set(scope_value) - {"kind", "artifact_id"}:
        raise PlanValidationError("Invalid scope")
    scope = ScopeSpec(scope_value.get("kind"), scope_value.get("artifact_id"))
    if scope.kind not in {"works", "root_membership"}:
        raise PlanValidationError("Unsupported scope kind")
    if scope.kind == "works" and scope.artifact_id is not None:
        raise PlanValidationError("Works scope cannot name an artifact")
    if scope.kind == "root_membership":
        if not isinstance(scope.artifact_id, str) or not scope.artifact_id:
            raise PlanValidationError("Root membership requires an artifact")
        if trusted_scope_id is None or scope.artifact_id != trusted_scope_id:
            raise PlanValidationError("Untrusted Root scope reference")

    grain = payload.get("grain")
    if grain not in {"work", "group"}:
        raise PlanValidationError("Unsupported analysis grain")

    dimension_values = payload.get("dimensions")
    if (
        not isinstance(dimension_values, list)
        or not 1 <= len(dimension_values) <= 3
    ):
        raise PlanValidationError("Plans require one to three dimensions")
    dimensions: List[DimensionSpec] = []
    aliases: set[str] = set()
    for item in dimension_values:
        if not isinstance(item, dict) or set(item) - {
            "field", "alias", "label_alias", "bin_edges"
        }:
            raise PlanValidationError("Invalid dimension schema")
        field_id = item.get("field")
        if field_id not in FIELDS or FIELDS[field_id].role not in {
            "dimension", "derived_dimension"
        }:
            raise PlanValidationError("Unsupported dimension")
        alias = _alias(item.get("alias"), "dimension")
        label_alias = item.get("label_alias")
        if label_alias is not None:
            label_alias = _alias(label_alias, "label")
        edges = item.get("bin_edges", [])
        if field_id == "citation_bin":
            if (
                not isinstance(edges, list)
                or not 2 <= len(edges) <= 51
                or edges[0] != 0
                or any(isinstance(edge, bool) or not isinstance(edge, int) or edge < 0 for edge in edges)
                or edges != sorted(set(edges))
            ):
                raise PlanValidationError(
                    "Citation bins must start at zero and increase"
                )
        elif edges:
            raise PlanValidationError("Only citation bins accept bin edges")
        if alias in aliases or (label_alias is not None and label_alias in aliases):
            raise PlanValidationError("Result aliases must be unique")
        aliases.update([alias] + ([label_alias] if label_alias else []))
        dimensions.append(DimensionSpec(field_id, alias, label_alias, tuple(edges)))

    measure_values = payload.get("measures")
    if not isinstance(measure_values, list) or not 1 <= len(measure_values) <= 4:
        raise PlanValidationError("Plans require one to four measures")
    measures: List[MeasurePlan] = []
    for item in measure_values:
        if not isinstance(item, dict) or set(item) - {
            "measure", "aggregation", "alias", "denominator_dimensions"
        }:
            raise PlanValidationError("Invalid measure schema")
        measure_id = item.get("measure")
        aggregation = item.get("aggregation")
        if measure_id not in MEASURES or aggregation not in MEASURES[measure_id].aggregations:
            raise PlanValidationError("Unsupported measure aggregation")
        alias = _alias(item.get("alias"), "measure")
        denominator = item.get("denominator_dimensions", [])
        if not isinstance(denominator, list) or any(
            value not in {dimension.alias for dimension in dimensions}
            for value in denominator
        ):
            raise PlanValidationError("Invalid denominator dimensions")
        if alias in aliases:
            raise PlanValidationError("Result aliases must be unique")
        aliases.add(alias)
        measures.append(MeasurePlan(measure_id, aggregation, alias, tuple(denominator)))

    relationships_value = payload.get("relationships", [])
    if not isinstance(relationships_value, list) or any(
        value not in RELATIONSHIPS for value in relationships_value
    ):
        raise PlanValidationError("Unsupported relationship path")
    relationships = tuple(dict.fromkeys(relationships_value))
    predicate_values = payload.get("predicates", [])
    if not isinstance(predicate_values, list) or len(predicate_values) > 8:
        raise PlanValidationError("Predicates must be a bounded array")
    predicates = tuple(_predicate(value) for value in predicate_values)
    required_relationships = {
        FIELDS[dimension.field].relationship
        for dimension in dimensions
        if FIELDS[dimension.field].relationship
    } | {
        FIELDS[predicate.field].relationship
        for predicate in predicates
        if FIELDS[predicate.field].relationship
    }
    if not required_relationships.issubset(set(relationships)):
        raise PlanValidationError("A field requires an undeclared relationship")

    linked_selection = payload.get("linkedSelection")
    if linked_selection is not None and not isinstance(linked_selection, dict):
        raise PlanValidationError("Linked selection must be an object or null")
    if linked_selection is not None:
        keys = set(linked_selection)
        category_keys = {"categoryKeys"}
        year_keys = {"startYear", "endYear"}
        citation_keys = {"minCitations", "maxCitations"}
        if not keys or not keys.issubset(category_keys | year_keys | citation_keys):
            raise PlanValidationError("Linked selection has unsupported fields")
        if keys & category_keys:
            values = linked_selection.get("categoryKeys")
            if keys != category_keys or not isinstance(values, list) or not 1 <= len(values) <= 50 or any(
                not isinstance(value, str) or not value for value in values
            ):
                raise PlanValidationError("Invalid category selection")
        else:
            if keys & year_keys and not year_keys.issubset(keys):
                raise PlanValidationError("Year selection requires both bounds")
            if keys & citation_keys and not citation_keys.issubset(keys):
                raise PlanValidationError("Citation selection requires both bounds")
            for lower, upper in (
                ("startYear", "endYear"),
                ("minCitations", "maxCitations"),
            ):
                if lower in keys:
                    left, right = linked_selection[lower], linked_selection[upper]
                    if (
                        isinstance(left, bool)
                        or not isinstance(left, int)
                        or isinstance(right, bool)
                        or not isinstance(right, int)
                        or left > right
                        or (lower == "minCitations" and left < 0)
                        or (
                            lower == "startYear"
                            and (left < 2020 or right > 2025)
                        )
                    ):
                        raise PlanValidationError("Invalid numerical selection")

    having_values = payload.get("having", [])
    if not isinstance(having_values, list) or len(having_values) > 4:
        raise PlanValidationError("HAVING must be a bounded array")
    having: List[HavingSpec] = []
    measure_aliases = {measure.alias for measure in measures}
    for item in having_values:
        if not isinstance(item, dict) or set(item) != {"measure_alias", "operator", "value"}:
            raise PlanValidationError("Invalid HAVING schema")
        if item["measure_alias"] not in measure_aliases or item["operator"] not in {
            "gte", "gt", "lte", "lt", "eq"
        } or isinstance(item["value"], bool) or not isinstance(item["value"], (int, float)):
            raise PlanValidationError("Invalid HAVING condition")
        having.append(HavingSpec(item["measure_alias"], item["operator"], item["value"]))

    sort_values = payload.get("sort", [])
    if not isinstance(sort_values, list) or len(sort_values) > 4:
        raise PlanValidationError("Sort must be a bounded array")
    sort: List[SortSpec] = []
    for item in sort_values:
        if not isinstance(item, dict) or set(item) != {"field", "direction"}:
            raise PlanValidationError("Invalid sort schema")
        if item["field"] not in aliases or item["direction"] not in {"asc", "desc"}:
            raise PlanValidationError("Invalid sort field or direction")
        sort.append(SortSpec(item["field"], item["direction"]))

    limit = payload.get("limit")
    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT
    ):
        raise PlanValidationError("Invalid result limit")

    population_value = payload.get("population")
    population = None
    if population_value is not None:
        required_population = {
            "operation", "relationship", "entity_field", "measure", "direction", "limit"
        }
        if not isinstance(population_value, dict) or set(population_value) != required_population:
            raise PlanValidationError("Invalid derived-population schema")
        if (
            population_value["operation"] != "top_related_entity"
            or population_value["relationship"] != "authorship"
            or population_value["entity_field"] != "author"
            or population_value["measure"] != "work_count"
            or population_value["direction"] not in {"asc", "desc"}
            or population_value["limit"] != 1
        ):
            raise PlanValidationError("Unsupported derived population")
        population = PopulationSpec(**population_value)

    visualization_value = payload.get("visualization")
    if not isinstance(visualization_value, dict) or set(visualization_value) - {
        "chart_type", "encodings", "selection_fields"
    }:
        raise PlanValidationError("Invalid visualization")
    chart_type = visualization_value.get("chart_type")
    encodings = visualization_value.get("encodings")
    selection_fields = visualization_value.get("selection_fields", [])
    if chart_type not in CHART_TYPES or not isinstance(encodings, dict):
        raise PlanValidationError("Unsupported visualization")
    if any(channel not in {"x", "y", "color", "label", "key", "value"} for channel in encodings):
        raise PlanValidationError("Unsupported encoding channel")
    if any(field_id not in aliases for field_id in encodings.values()):
        raise PlanValidationError("Visualization references an unknown result field")
    if not isinstance(selection_fields, list) or any(
        field_id not in aliases for field_id in selection_fields
    ):
        raise PlanValidationError("Selection references an unknown result field")
    required_channels = {
        "line": {"x", "y"},
        "scatter": {"x", "y", "key", "label"},
        "bar": {"key", "label", "value"},
        "donut": {"key", "label", "value"},
    }[chart_type]
    if not required_channels.issubset(encodings):
        raise PlanValidationError("Visualization is missing required encodings")
    dimension_aliases = {
        alias
        for dimension in dimensions
        for alias in (
            [dimension.alias, dimension.label_alias]
            if dimension.label_alias
            else [dimension.alias]
        )
    }
    measure_aliases = {measure.alias for measure in measures}
    selectable_measure_aliases = {
        measure.alias for measure in measures if measure.aggregation == "raw"
    }
    if any(
        field_id not in dimension_aliases | selectable_measure_aliases
        for field_id in selection_fields
    ):
        raise PlanValidationError(
            "Selections must reference dimensions or raw record attributes"
        )
    if chart_type in {"line", "scatter"} and encodings["y"] not in measure_aliases:
        raise PlanValidationError("Chart y encoding must reference a measure")
    if chart_type in {"bar", "donut"} and encodings["value"] not in measure_aliases:
        raise PlanValidationError("Chart value encoding must reference a measure")
    if "color" in encodings and encodings["color"] not in dimension_aliases:
        raise PlanValidationError("Chart color encoding must reference a dimension")

    if any(measure.aggregation == "raw" for measure in measures):
        if grain != "work" or len(measures) != 1:
            raise PlanValidationError("Raw measures require work grain")
    if grain == "work" and any(
        dimension.field not in {"publication", "publication_year"}
        for dimension in dimensions
    ):
        raise PlanValidationError("Work-grain plans cannot group through relationships")
    uses_author_dimension = any(
        dimension.field == "author" for dimension in dimensions
    )
    has_duplicate_sensitive_measure = any(
        measure.aggregation in {"avg", "sum", "raw"} for measure in measures
    )
    if (
        "authorship" in relationships
        and has_duplicate_sensitive_measure
        and not uses_author_dimension
        and population is None
    ):
        raise PlanValidationError(
            "Authorship would duplicate a work-level citation measure"
        )
    if "fsu_collaboration" in relationships and not uses_author_dimension:
        raise PlanValidationError("Collaboration analysis requires an author dimension")
    if any(measure.aggregation == "growth" for measure in measures):
        if not any(dimension.field == "publication_year" for dimension in dimensions):
            raise PlanValidationError("Growth requires publication year")
        if len(measures) != 1 or len(dimensions) > 2:
            raise PlanValidationError("Growth supports one measure and at most one series")
        if any(dimension.field == "citation_bin" for dimension in dimensions):
            raise PlanValidationError("Citation-bin growth is not supported")
        growth_series = [
            dimension
            for dimension in dimensions
            if dimension.field != "publication_year"
        ]
        if growth_series and growth_series[0].label_alias is None:
            raise PlanValidationError("A growth series requires a label alias")
    if any(measure.aggregation == "percentage" for measure in measures):
        if not any(dimension.field == "open_access_status" for dimension in dimensions):
            raise PlanValidationError("Open-access percentage requires access status")
    if population is not None and "authorship" not in relationships:
        raise PlanValidationError("Derived author population requires authorship")
    if population is not None and uses_author_dimension:
        raise PlanValidationError(
            "A single-author derived population cannot also rank/group by author; "
            "use author dimension, metric sort and result limit for Top N authors"
        )

    return CanonicalPlan(
        scope=scope,
        grain=grain,
        dimensions=tuple(dimensions),
        measures=tuple(measures),
        relationships=relationships,
        predicates=predicates,
        linked_selection=linked_selection,
        having=tuple(having),
        sort=tuple(sort),
        limit=limit,
        population=population,
        visualization=VisualizationSpec(chart_type, dict(encodings), tuple(selection_fields)),
    )
