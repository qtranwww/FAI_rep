from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple

from .canonical_plan import CanonicalPlan, DimensionSpec, PlanValidationError


@dataclass(frozen=True)
class ResultField:
    field_id: str
    value_type: str
    role: str


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    parameters: List[Any]
    fields: Tuple[ResultField, ...]
    encodings: Dict[str, str]
    selection_fields: Tuple[str, ...]


OPERATOR_SQL = {
    "eq": "=",
    "gte": ">=",
    "gt": ">",
    "lte": "<=",
    "lt": "<",
}
MAX_RECORD_ROWS = 50000


def row_mark_key(plan: CanonicalPlan, row: Dict[str, Any]) -> str:
    publication = next(
        (dimension for dimension in plan.dimensions if dimension.field == "publication"),
        None,
    )
    if publication is not None:
        return str(row[publication.alias])
    values = [row[dimension.alias] for dimension in plan.dimensions]
    if len(values) == 1:
        return str(values[0])
    encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _scope_sql(plan: CanonicalPlan) -> tuple[str, List[Any]]:
    parameters: List[Any] = []
    clauses: List[str] = []
    if plan.scope.kind == "root_membership":
        source = """
            SELECT DISTINCT scope.work_id
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
        """
        parameters.append(plan.scope.artifact_id)
    else:
        source = """
            SELECT work.openalex_id AS work_id
            FROM works work
            WHERE 1 = 1
        """

    for predicate in plan.predicates:
        if predicate.field == "research_field" and predicate.source == "relationship":
            values = predicate.value if predicate.operator == "in" else [predicate.value]
            placeholders = ", ".join(["%s"] * len(values))
            clauses.append(
                "AND EXISTS (SELECT 1 FROM work_primary_fields scope_field "
                "WHERE scope_field.work_id = work.openalex_id "
                f"AND scope_field.field_id IN ({placeholders}))"
            )
            parameters.extend(values)
            continue
        if predicate.source != "fixed":
            continue
        column = {
            "publication_year": "work.publication_year",
            "cited_by_count": "work.cited_by_count",
            "open_access_status": "work.is_open_access",
        }.get(predicate.field)
        if column is None:
            raise PlanValidationError("Predicate is not valid at work scope")
        if predicate.field == "open_access_status":
            values = predicate.value if predicate.operator == "in" else [predicate.value]
            access_clauses = {
                "open": "work.is_open_access = TRUE",
                "closed": "work.is_open_access = FALSE",
                "unknown": "work.is_open_access IS NULL",
            }
            clauses.append(
                "AND (" + " OR ".join(access_clauses[value] for value in values) + ")"
            )
        elif predicate.operator == "between":
            clauses.append(f"AND {column} BETWEEN %s AND %s")
            parameters.extend(predicate.value)
        elif predicate.operator == "in":
            placeholders = ", ".join(["%s"] * len(predicate.value))
            clauses.append(f"AND {column} IN ({placeholders})")
            parameters.extend(predicate.value)
        else:
            clauses.append(f"AND {column} {OPERATOR_SQL[predicate.operator]} %s")
            parameters.append(predicate.value)

    selection = plan.linked_selection or {}
    if "startYear" in selection:
        clauses.append("AND work.publication_year BETWEEN %s AND %s")
        parameters.extend([selection["startYear"], selection["endYear"]])
    if "minCitations" in selection:
        clauses.append("AND work.cited_by_count BETWEEN %s AND %s")
        parameters.extend([selection["minCitations"], selection["maxCitations"]])
    if "categoryKeys" in selection:
        if plan.scope.kind != "root_membership":
            raise PlanValidationError("Category selection requires Root membership")
        placeholders = ", ".join(["%s"] * len(selection["categoryKeys"]))
        clauses.append(f"AND scope.mark_key IN ({placeholders})")
        parameters.extend(selection["categoryKeys"])
    return source + "\n" + "\n".join(clauses), parameters


def _joins_and_conditions(plan: CanonicalPlan) -> tuple[List[str], List[str]]:
    joins: List[str] = []
    conditions: List[str] = []
    relationships = set(plan.relationships)
    if "primary_field" in relationships and any(
        dimension.field == "research_field" for dimension in plan.dimensions
    ):
        joins.extend(
            [
                "JOIN work_primary_fields field_relation ON field_relation.work_id = scope.work_id",
                "JOIN research_fields field_entity ON field_entity.openalex_id = field_relation.field_id",
            ]
        )
    if "authorship" in relationships or "fsu_collaboration" in relationships:
        joins.extend(
            [
                "JOIN work_authors author_relation ON author_relation.work_id = scope.work_id",
                "JOIN authors author_entity ON author_entity.openalex_id = author_relation.author_id",
            ]
        )
    if "fsu_collaboration" in relationships:
        conditions.extend(
            [
                "author_relation.is_fsu_affiliated = FALSE",
                "EXISTS (SELECT 1 FROM work_authors fsu_relation "
                "WHERE fsu_relation.work_id = scope.work_id "
                "AND fsu_relation.is_fsu_affiliated = TRUE)",
            ]
        )
    for predicate in plan.predicates:
        if predicate.source != "relationship":
            continue
        if predicate.field == "research_field":
            continue
        if predicate.field != "authorship.is_fsu_affiliated" or predicate.operator != "eq":
            raise PlanValidationError("Unsupported relationship predicate")
        conditions.append(
            "author_relation.is_fsu_affiliated = "
            + ("TRUE" if predicate.value else "FALSE")
        )
    return joins, conditions


def _dimension_expression(
    dimension: DimensionSpec,
    parameters: List[Any],
) -> tuple[str, Optional[str], str]:
    if dimension.field == "publication_year":
        return "work.publication_year", None, "integer"
    if dimension.field == "publication":
        return "work.openalex_id", "COALESCE(work.title, work.openalex_id)", "text"
    if dimension.field == "research_field":
        return "field_entity.openalex_id", "field_entity.display_name", "text"
    if dimension.field == "author":
        return "author_entity.openalex_id", "author_entity.display_name", "text"
    if dimension.field == "open_access_status":
        key = (
            "CASE WHEN work.is_open_access = TRUE THEN 'open' "
            "WHEN work.is_open_access = FALSE THEN 'closed' ELSE 'unknown' END"
        )
        label = (
            "CASE WHEN work.is_open_access = TRUE THEN 'Open access' "
            "WHEN work.is_open_access = FALSE THEN 'Closed access' ELSE 'Unknown' END"
        )
        return key, label, "text"
    if dimension.field == "citation_bin":
        edges = dimension.bin_edges
        cases: List[str] = []
        for index in range(len(edges) - 1):
            lower, upper = edges[index], edges[index + 1]
            cases.append(
                "WHEN work.cited_by_count >= %s AND work.cited_by_count < %s "
                "THEN %s"
            )
            parameters.extend([lower, upper, f"{lower}-{upper - 1}"])
        cases.append("ELSE %s")
        parameters.append(f"{edges[-1]}+")
        expression = "CASE " + " ".join(cases) + " END"
        return expression, expression, "text"
    raise PlanValidationError("Unsupported dimension expression")


def _result_fields(plan: CanonicalPlan) -> Tuple[ResultField, ...]:
    fields: List[ResultField] = []
    for dimension in plan.dimensions:
        value_type = "integer" if dimension.field == "publication_year" else "text"
        fields.append(ResultField(dimension.alias, value_type, "dimension"))
        if dimension.label_alias:
            fields.append(ResultField(dimension.label_alias, "text", "label"))
    for measure in plan.measures:
        fields.append(ResultField(measure.alias, "number", "measure"))
    return tuple(fields)


def _effective_year_bounds(plan: CanonicalPlan) -> tuple[int, int]:
    starts = [2020]
    ends = [2025]
    for predicate in plan.predicates:
        if predicate.field != "publication_year":
            continue
        if predicate.operator == "between":
            starts.append(int(predicate.value[0])); ends.append(int(predicate.value[1]))
        elif predicate.operator == "eq":
            starts.append(int(predicate.value)); ends.append(int(predicate.value))
        elif predicate.operator == "gte":
            starts.append(int(predicate.value))
        elif predicate.operator == "gt":
            starts.append(int(predicate.value) + 1)
        elif predicate.operator == "lte":
            ends.append(int(predicate.value))
        elif predicate.operator == "lt":
            ends.append(int(predicate.value) - 1)
        elif predicate.operator == "in":
            starts.append(min(int(value) for value in predicate.value))
            ends.append(max(int(value) for value in predicate.value))
    selection = plan.linked_selection or {}
    if "startYear" in selection:
        starts.append(int(selection["startYear"]))
        ends.append(int(selection["endYear"]))
    start, end = max(starts), min(ends)
    if start > end:
        raise PlanValidationError("Effective year interval is empty")
    return start, end


def _compile_growth(
    plan: CanonicalPlan,
) -> CompiledQuery:
    year_dimension = next(
        dimension for dimension in plan.dimensions if dimension.field == "publication_year"
    )
    group_dimensions = [
        dimension for dimension in plan.dimensions if dimension.field != "publication_year"
    ]
    if len(plan.measures) != 1 or len(group_dimensions) > 1:
        raise PlanValidationError("Growth supports one measure and at most one group dimension")
    output_start_year, end_year = _effective_year_bounds(plan)
    scope_plan = plan
    selection = plan.linked_selection or {}
    selection_start = selection.get("startYear")
    if isinstance(selection_start, int) and selection_start > 2020:
        scope_plan = replace(
            plan,
            linked_selection={**selection, "startYear": selection_start - 1},
        )
    start_year, _ = _effective_year_bounds(scope_plan)
    scope_source, scope_parameters = _scope_sql(scope_plan)
    joins, conditions = _joins_and_conditions(plan)
    select_parameters: List[Any] = []
    where_sql = " AND " + " AND ".join(conditions) if conditions else ""
    join_sql = "\n".join(joins)
    measure_alias = plan.measures[0].alias
    post_conditions = [f"{year_dimension.alias} >= %s", *[
        f"{condition.measure_alias} {OPERATOR_SQL[condition.operator]} %s"
        for condition in plan.having
    ]]
    post_where = "WHERE " + " AND ".join(post_conditions)
    order_parts = [f"{item.field} {item.direction.upper()}" for item in plan.sort]
    stable = [dimension.alias for dimension in plan.dimensions if dimension.alias not in {item.field for item in plan.sort}]
    order_parts.extend(f"{alias} ASC" for alias in stable)
    order_sql = "ORDER BY " + ", ".join(order_parts)
    limit_sql = f"LIMIT {plan.limit}" if plan.limit is not None else ""
    post_parameters = [
        output_start_year,
        *[condition.value for condition in plan.having],
    ]

    if group_dimensions:
        group = group_dimensions[0]
        key_expression, label_expression, _ = _dimension_expression(group, select_parameters)
        label_select = f", {label_expression} AS group_label" if label_expression else ""
        label_group = f", {label_expression}" if label_expression else ""
        sql = f"""
            WITH RECURSIVE effective_scope AS ({scope_source}),
            year_domain AS (
                SELECT %s AS year
                UNION ALL SELECT year + 1 FROM year_domain WHERE year < %s
            ), group_domain AS (
                SELECT DISTINCT {key_expression} AS group_key{label_select}
                FROM effective_scope scope
                JOIN works work ON work.openalex_id = scope.work_id
                {join_sql}
                WHERE 1 = 1 {where_sql}
            ), observed AS (
                SELECT work.publication_year AS year,
                       {key_expression} AS group_key{label_select},
                       COUNT(DISTINCT scope.work_id) AS work_count
                FROM effective_scope scope
                JOIN works work ON work.openalex_id = scope.work_id
                {join_sql}
                WHERE 1 = 1 {where_sql}
                GROUP BY work.publication_year, {key_expression}{label_group}
            ), calendar_counts AS (
                SELECT domain.year, groups.group_key, groups.group_label,
                       COALESCE(observed.work_count, 0) AS work_count
                FROM year_domain domain CROSS JOIN group_domain groups
                LEFT JOIN observed ON observed.year = domain.year
                  AND observed.group_key = groups.group_key
            ), with_previous AS (
                SELECT *, LAG(work_count) OVER (
                    PARTITION BY group_key ORDER BY year
                ) AS previous_count
                FROM calendar_counts
            )
            , computed AS (
            SELECT year AS {year_dimension.alias},
                   group_key AS {group.alias},
                   group_label AS {group.label_alias},
                   CASE WHEN previous_count IS NULL OR previous_count = 0 THEN NULL
                        ELSE ROUND((work_count - previous_count) * 100.0 / previous_count, 2)
                   END AS {measure_alias}
            FROM with_previous)
            SELECT * FROM computed
            {post_where}
            {order_sql}
            {limit_sql}
        """
        parameters = [*scope_parameters, start_year, end_year, *select_parameters, *select_parameters, *post_parameters]
    else:
        sql = f"""
            WITH RECURSIVE effective_scope AS ({scope_source}),
            year_domain AS (
                SELECT %s AS year
                UNION ALL SELECT year + 1 FROM year_domain WHERE year < %s
            ), observed AS (
                SELECT work.publication_year AS year,
                       COUNT(DISTINCT scope.work_id) AS work_count
                FROM effective_scope scope
                JOIN works work ON work.openalex_id = scope.work_id
                {join_sql}
                WHERE 1 = 1 {where_sql}
                GROUP BY work.publication_year
            ), calendar_counts AS (
                SELECT domain.year, COALESCE(observed.work_count, 0) AS work_count
                FROM year_domain domain
                LEFT JOIN observed ON observed.year = domain.year
            ), with_previous AS (
                SELECT *, LAG(work_count) OVER (ORDER BY year) AS previous_count
                FROM calendar_counts
            )
            , computed AS (
            SELECT year AS {year_dimension.alias},
                   CASE WHEN previous_count IS NULL OR previous_count = 0 THEN NULL
                        ELSE ROUND((work_count - previous_count) * 100.0 / previous_count, 2)
                   END AS {measure_alias}
            FROM with_previous)
            SELECT * FROM computed
            {post_where}
            {order_sql}
            {limit_sql}
        """
        parameters = [*scope_parameters, start_year, end_year, *post_parameters]
    return CompiledQuery(
        sql,
        parameters,
        _result_fields(plan),
        plan.visualization.encodings,
        plan.visualization.selection_fields,
    )


def compile_plan(plan: CanonicalPlan) -> CompiledQuery:
    if any(measure.aggregation == "growth" for measure in plan.measures):
        return _compile_growth(plan)
    scope_source, scope_parameters = _scope_sql(plan)

    select_parameters: List[Any] = []
    joins, conditions = _joins_and_conditions(plan)
    dimension_parts: List[str] = []
    group_expressions: List[str] = []
    dimension_expressions: Dict[str, str] = {}
    for dimension in plan.dimensions:
        key, label, _ = _dimension_expression(dimension, select_parameters)
        dimension_parts.append(f"{key} AS {dimension.alias}")
        dimension_expressions[dimension.alias] = key
        group_expressions.append(key)
        if dimension.label_alias:
            if label is None:
                raise PlanValidationError("This dimension has no label")
            if dimension.field == "citation_bin":
                _, label, _ = _dimension_expression(dimension, select_parameters)
            dimension_parts.append(f"{label} AS {dimension.label_alias}")
            dimension_expressions[dimension.label_alias] = label
            group_expressions.append(label)

    measure_parts: List[str] = []
    for measure in plan.measures:
        if measure.aggregation == "count_distinct":
            expression = "COUNT(DISTINCT scope.work_id)"
        elif measure.aggregation == "avg":
            expression = "ROUND(AVG(work.cited_by_count), 2)"
        elif measure.aggregation == "sum":
            expression = "SUM(work.cited_by_count)"
        elif measure.aggregation == "raw":
            expression = "work.cited_by_count"
        elif measure.aggregation == "percentage":
            partition = ", ".join(
                dimension_expressions[alias]
                for alias in measure.denominator_dimensions
            )
            window = f"PARTITION BY {partition}" if partition else ""
            expression = (
                "ROUND(COUNT(DISTINCT scope.work_id) * 100.0 / "
                "NULLIF(SUM(COUNT(DISTINCT scope.work_id)) OVER "
                f"({window}), 0), 2)"
            )
        else:
            raise PlanValidationError("Unsupported measure compiler")
        measure_parts.append(f"{expression} AS {measure.alias}")

    population_cte = ""
    population_join = ""
    if plan.population is not None:
        direction = plan.population.direction.upper()
        population_cte = f""",
            selected_population AS (
                SELECT relation.author_id
                FROM effective_scope population_scope
                JOIN work_authors relation ON relation.work_id = population_scope.work_id
                WHERE relation.is_fsu_affiliated = TRUE
                GROUP BY relation.author_id
                ORDER BY COUNT(DISTINCT population_scope.work_id) {direction}, relation.author_id ASC
                LIMIT 1
            )"""
        population_join = (
            "JOIN selected_population selected_entity "
            "ON selected_entity.author_id = author_relation.author_id"
        )

    where_sql = " AND ".join(conditions) if conditions else "1 = 1"
    group_aliases = [
        alias
        for dimension in plan.dimensions
        for alias in ([dimension.alias, dimension.label_alias] if dimension.label_alias else [dimension.alias])
    ]
    group_sql = (
        "GROUP BY " + ", ".join(group_aliases)
        if plan.grain == "group" and group_aliases
        else ""
    )
    having_parameters: List[Any] = []
    having_parts: List[str] = []
    for condition in plan.having:
        having_parts.append(
            f"{condition.measure_alias} {OPERATOR_SQL[condition.operator]} %s"
        )
        having_parameters.append(condition.value)
    having_sql = "HAVING " + " AND ".join(having_parts) if having_parts else ""
    order_parts = [f"{item.field} {item.direction.upper()}" for item in plan.sort]
    sorted_fields = {item.field for item in plan.sort}
    for dimension in plan.dimensions:
        if dimension.label_alias and dimension.label_alias not in sorted_fields:
            order_parts.append(f"{dimension.label_alias} ASC")
        if dimension.alias not in sorted_fields:
            order_parts.append(f"{dimension.alias} ASC")
    order_sql = "ORDER BY " + ", ".join(order_parts) if order_parts else ""
    limit_sql = (
        f"LIMIT {plan.limit}"
        if plan.limit is not None
        else f"LIMIT {MAX_RECORD_ROWS}"
        if plan.grain == "work"
        else ""
    )
    select_sql = ",\n                   ".join([*dimension_parts, *measure_parts])
    sql = f"""
        WITH effective_scope AS ({scope_source})
        {population_cte}
        SELECT {select_sql}
        FROM effective_scope scope
        JOIN works work ON work.openalex_id = scope.work_id
        {' '.join(joins)}
        {population_join}
        WHERE {where_sql}
        {group_sql}
        {having_sql}
        {order_sql}
        {limit_sql}
    """
    parameters = [*scope_parameters, *select_parameters, *having_parameters]
    return CompiledQuery(
        sql,
        parameters,
        _result_fields(plan),
        plan.visualization.encodings,
        plan.visualization.selection_fields,
    )


def compile_lineage_query(plan: CanonicalPlan) -> CompiledQuery:
    """Compile one set-based query containing every eligible work and mark dimension.

    Computed marks contain the represented period/group's contributing works;
    a previous growth baseline is intentionally not exposed as mark membership.
    """
    scope_source, scope_parameters = _scope_sql(plan)
    expression_parameters: List[Any] = []
    joins, conditions = _joins_and_conditions(plan)
    dimension_parts: List[str] = []
    for dimension in plan.dimensions:
        expression, _label, _type = _dimension_expression(dimension, expression_parameters)
        dimension_parts.append(f"{expression} AS {dimension.alias}")

    population_cte = ""
    population_join = ""
    if plan.population is not None:
        direction = plan.population.direction.upper()
        population_cte = f""",
            selected_population AS (
                SELECT relation.author_id
                FROM effective_scope population_scope
                JOIN work_authors relation ON relation.work_id = population_scope.work_id
                WHERE relation.is_fsu_affiliated = TRUE
                GROUP BY relation.author_id
                ORDER BY COUNT(DISTINCT population_scope.work_id) {direction}, relation.author_id ASC
                LIMIT 1
            )"""
        population_join = (
            "JOIN selected_population selected_entity "
            "ON selected_entity.author_id = author_relation.author_id"
        )
    where_sql = " AND ".join(conditions) if conditions else "1 = 1"
    sql = f"""
        WITH effective_scope AS ({scope_source})
        {population_cte}
        SELECT DISTINCT scope.work_id, {', '.join(dimension_parts)}
        FROM effective_scope scope
        JOIN works work ON work.openalex_id = scope.work_id
        {' '.join(joins)}
        {population_join}
        WHERE {where_sql}
    """
    return CompiledQuery(
        sql, [*scope_parameters, *expression_parameters], tuple(), {}, tuple()
    )


def compile_membership_queries(
    plan: CanonicalPlan,
    rows: List[Dict[str, Any]],
) -> List[Tuple[str, str, List[Any]]]:
    scope_source, scope_parameters = _scope_sql(plan)
    joins, conditions = _joins_and_conditions(plan)
    queries: List[Tuple[str, str, List[Any]]] = []
    for row in rows:
        expression_parameters: List[Any] = []
        row_conditions = list(conditions)
        row_values: List[Any] = []
        for dimension in plan.dimensions:
            expression, _, _ = _dimension_expression(
                dimension, expression_parameters
            )
            row_conditions.append(f"{expression} <=> %s")
            row_values.append(row[dimension.alias])
        where_sql = " AND ".join(row_conditions) if row_conditions else "1 = 1"
        sql = f"""
            WITH effective_scope AS ({scope_source})
            SELECT DISTINCT scope.work_id
            FROM effective_scope scope
            JOIN works work ON work.openalex_id = scope.work_id
            {' '.join(joins)}
            WHERE {where_sql}
        """
        queries.append(
            (
                row_mark_key(plan, row),
                sql,
                [*scope_parameters, *expression_parameters, *row_values],
            )
        )
    return queries


def compile_scope_count(plan: CanonicalPlan) -> Tuple[str, List[Any]]:
    scope_source, parameters = _scope_sql(plan)
    return (
        f"WITH effective_scope AS ({scope_source}) "
        "SELECT COUNT(DISTINCT work_id) AS work_count FROM effective_scope",
        parameters,
    )


def result_contract(
    compiled: CompiledQuery,
    rows: List[Dict[str, Any]],
    plan: Optional[CanonicalPlan] = None,
) -> Dict[str, Any]:
    def json_value(value: Any) -> Any:
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        return value

    return {
        "schemaVersion": 1,
        "fields": [
            {
                "id": field.field_id,
                "type": field.value_type,
                "role": field.role,
            }
            for field in compiled.fields
        ],
        "rows": [
            {
                **{key: json_value(value) for key, value in row.items()},
                **({"markKey": row_mark_key(plan, row)} if plan else {}),
            }
            for row in rows
        ],
        "encodings": compiled.encodings,
        "selectionFields": list(compiled.selection_fields),
    }
