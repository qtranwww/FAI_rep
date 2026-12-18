import json
from datetime import datetime
from time import perf_counter
from typing import Any, Dict, List, Optional
from uuid import uuid4

from .agent_service import (
    MAX_EVALUATION_REVISIONS,
    agent_diagnostics,
    authorize_child_execution,
    authorize_root_execution,
    child_plan_payload,
    evaluate_creation,
    evaluation_error,
    resolve_child_request,
    resolve_root_request,
    revise_child_request,
    revise_root_request,
    root_plan_payload,
)
from .db import connect, read_database_config
from .query_builder import (
    CategoryRootPlan,
    ChildAnalysisPlan,
    ProportionRootPlan,
    RichRootPlan,
    ScatterRootPlan,
    build_category_root_query,
    build_child_analysis_query,
    build_publication_count_query,
    build_proportion_root_query,
    build_rich_root_query,
    build_scatter_root_query,
)


TOOL_METADATA = {
    "publication_count_by_year": {
        "title": "Publications by year",
        "description": "Distinct publications grouped by publication year.",
        "dimension": "publication_year",
    },
    "author_productivity": {
        "title": "Most productive FSU authors",
        "description": (
            "Top authors with an FSU affiliation on the publication, "
            "ranked by distinct works in scope."
        ),
        "dimension": "author",
    },
    "author_citation_impact": {
        "title": "FSU authors by total citations",
        "description": (
            "FSU-affiliated authors ranked by the sum of snapshot OpenAlex "
            "cited-by counts across their distinct works in scope."
        ),
        "dimension": "author",
    },
    "research_fields": {
        "title": "Leading research fields",
        "description": "Top primary research fields by distinct publications in scope.",
        "dimension": "research_field",
    },
    "citation_impact": {
        "title": "Most cited publications",
        "description": "Publications ranked by their OpenAlex cited-by count.",
        "dimension": "publication",
    },
    "citation_scatter": {
        "title": "Publication year and citations",
        "description": "Work-level publication year versus OpenAlex cited-by count.",
        "dimension": "publication_year,cited_by_count",
    },
    "open_access_breakdown": {
        "title": "Open-access distribution",
        "description": "Publications partitioned by OpenAlex open-access status.",
        "dimension": "open_access_status",
    },
    "average_citations_by_field": {
        "title": "Average citations by research field",
        "description": (
            "Primary research fields ranked by the average OpenAlex "
            "cited-by count of distinct publications in scope."
        ),
        "dimension": "research_field",
    },
    "publication_growth": {
        "title": "Publication growth by year",
        "description": (
            "Year-over-year percentage change in distinct publication count."
        ),
        "dimension": "publication_year",
    },
    "fsu_collaborators": {
        "title": "FSU publication collaborators",
        "description": (
            "Non-FSU-affiliated coauthors ranked by distinct shared works "
            "with an FSU-affiliated author at publication time."
        ),
        "dimension": "author",
    },
    "top_author_publications": {
        "title": "Publications of the most productive FSU author",
        "description": (
            "Work-level publication year versus OpenAlex cited-by count for "
            "the derived most productive FSU-affiliated author."
        ),
        "dimension": "publication_year,cited_by_count",
    },
}


def tool_chart_type(tool_id: str) -> str:
    if tool_id in {"publication_count_by_year", "publication_growth"}:
        return "line"
    if tool_id in {"citation_scatter", "top_author_publications"}:
        return "scatter"
    if tool_id == "open_access_breakdown":
        return "donut"
    return "bar"


def tool_metric(tool_id: str) -> str:
    if tool_id == "average_citations_by_field":
        return "average_citation_count"
    if tool_id == "publication_growth":
        return "year_over_year_percent_change"
    if tool_id == "citation_impact":
        return "cited_by_count"
    if tool_id in {"citation_scatter", "top_author_publications"}:
        return "work_points"
    if tool_id == "author_citation_impact":
        return "total_citation_count"
    return "distinct_work_count"


def tool_value_display(tool_id: str) -> tuple[str, str]:
    if tool_id == "average_citations_by_field":
        return "Average citations", ".2f"
    if tool_id == "publication_growth":
        return "Growth (%)", ".2f"
    if tool_id in {"citation_impact", "top_author_publications", "author_citation_impact"}:
        return "Citations", ",d"
    return "Distinct publications", ",d"


def compact_sql(sql: str) -> str:
    return " ".join(sql.split())


def proportion_data(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    denominator = sum(int(row["value"]) for row in rows)
    return [
        {
            "key": str(row["category_key"]),
            "label": row["label"],
            "value": int(row["value"]),
            "percentage": (
                round(int(row["value"]) * 100 / denominator, 2)
                if denominator
                else 0
            ),
        }
        for row in rows
    ]


def selection_bounds(
    selection: Optional[Dict[str, Any]],
    *,
    required: bool = False,
) -> tuple[Optional[int], Optional[int]]:
    if selection is None:
        if required:
            raise ValueError("A year selection is required")
        return None, None
    if not isinstance(selection, dict):
        raise ValueError("Selection must be an object")
    from_year = selection.get("startYear")
    to_year = selection.get("endYear")
    if not isinstance(from_year, int) or not isinstance(to_year, int):
        raise ValueError("Selection requires integer year bounds")
    if from_year > to_year:
        raise ValueError("Invalid selection range")
    return from_year, to_year


def category_selection_keys(
    selection: Optional[Dict[str, Any]],
    *,
    required: bool = False,
) -> Optional[List[str]]:
    if selection is None:
        if required:
            raise ValueError("A category selection is required")
        return None
    if not isinstance(selection, dict):
        raise ValueError("Selection must be an object")
    keys = selection.get("categoryKeys")
    if not isinstance(keys, list) or not keys:
        raise ValueError("Selection requires categoryKeys")
    if not all(isinstance(key, str) and key.strip() for key in keys):
        raise ValueError("Category keys must be non-empty text")
    return list(dict.fromkeys(keys))


def citation_bounds(
    selection: Dict[str, Any],
) -> tuple[int, int]:
    minimum = selection.get("minCitations")
    maximum = selection.get("maxCitations")
    if not isinstance(minimum, int) or not isinstance(maximum, int):
        raise ValueError("Scatter selection requires integer citation bounds")
    if minimum < 0 or minimum > maximum:
        raise ValueError("Invalid citation selection range")
    return minimum, maximum


def normalize_selection(
    selection: Optional[Dict[str, Any]],
    *,
    required: bool = False,
) -> Optional[Dict[str, Any]]:
    if selection is None:
        if required:
            raise ValueError("A Root selection is required")
        return None
    if not isinstance(selection, dict):
        raise ValueError("Selection must be an object")
    if "categoryKeys" in selection:
        keys = category_selection_keys(selection, required=True)
        return {"categoryKeys": keys}
    from_year, to_year = selection_bounds(selection, required=True)
    normalized = {"startYear": from_year, "endYear": to_year}
    if "minCitations" in selection or "maxCitations" in selection:
        minimum, maximum = citation_bounds(selection)
        normalized.update(
            {"minCitations": minimum, "maxCitations": maximum}
        )
    return normalized


def validate_root_selection(
    root_plan: Dict[str, Any],
    from_year: Optional[int],
    to_year: Optional[int],
) -> None:
    if from_year is None or to_year is None:
        return
    root_bounds = root_plan["fixedPredicates"][0]["value"]
    if (
        from_year < int(root_bounds["startYear"])
        or to_year > int(root_bounds["endYear"])
    ):
        raise ValueError("Selection is outside the Root Scope")


def validate_root_linked_selection(
    root_plan: Dict[str, Any],
    selection: Optional[Dict[str, Any]],
) -> None:
    if selection is None:
        return
    chart_type = root_plan.get("chartType")
    if chart_type == "line":
        if "categoryKeys" in selection or "minCitations" in selection:
            raise ValueError("This Root requires a year selection")
        from_year, to_year = selection_bounds(selection, required=True)
        validate_root_selection(root_plan, from_year, to_year)
        return
    if chart_type == "scatter":
        if "categoryKeys" in selection or "minCitations" not in selection:
            raise ValueError("This Root requires a two-axis numeric selection")
        from_year, to_year = selection_bounds(selection, required=True)
        validate_root_selection(root_plan, from_year, to_year)
        citation_bounds(selection)
        return
    if chart_type not in {"bar", "donut"}:
        raise ValueError("Unsupported Root chart type")
    keys = category_selection_keys(selection, required=True)
    allowed_keys = {
        str(category["key"])
        for category in root_plan.get("categoryDomain", [])
        if isinstance(category, dict) and "key" in category
    }
    if not allowed_keys or any(key not in allowed_keys for key in keys or []):
        raise ValueError("Selection is outside the Root category domain")


def replace_linked_selection(
    stored_plan: Dict[str, Any],
    selection: Dict[str, Any],
) -> Dict[str, Any]:
    return {**stored_plan, "linkedSelection": {**selection}}


def replace_child_lineage(
    cursor: Any,
    child_id: str,
    root_artifact_id: str,
    tool_id: str,
    from_year: Optional[int],
    to_year: Optional[int],
    min_citations: Optional[int],
    max_citations: Optional[int],
    selection_category_keys: Optional[List[str]],
    result_category_keys: List[str],
    prompt_from_year: Optional[int] = None,
    prompt_to_year: Optional[int] = None,
) -> None:
    cursor.execute(
        "DELETE FROM artifact_mark_membership WHERE artifact_id = %s",
        [child_id],
    )
    if not result_category_keys:
        return

    result_placeholders = ", ".join(["%s"] * len(result_category_keys))
    lineage_parameters: List[Any] = [child_id, root_artifact_id]
    lineage_selection = ""
    if from_year is not None and to_year is not None:
        lineage_selection = "AND work.publication_year BETWEEN %s AND %s"
        lineage_parameters.extend([from_year, to_year])
        if min_citations is not None and max_citations is not None:
            lineage_selection += " AND work.cited_by_count BETWEEN %s AND %s"
            lineage_parameters.extend([min_citations, max_citations])
    elif selection_category_keys is not None:
        selection_placeholders = ", ".join(
            ["%s"] * len(selection_category_keys)
        )
        lineage_selection = f"AND scope.mark_key IN ({selection_placeholders})"
        lineage_parameters.extend(selection_category_keys)
    if prompt_from_year is not None and prompt_to_year is not None:
        lineage_selection += " AND work.publication_year BETWEEN %s AND %s"
        lineage_parameters.extend([prompt_from_year, prompt_to_year])

    if tool_id in {
        "citation_impact",
        "citation_scatter",
        "top_author_publications",
    }:
        lineage_parameters.extend(result_category_keys)
        cursor.execute(
            f"""
            INSERT IGNORE INTO artifact_mark_membership
                (artifact_id, mark_key, work_id)
            SELECT %s, scope.work_id, scope.work_id
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              {lineage_selection}
              AND scope.work_id IN ({result_placeholders})
            """,
            lineage_parameters,
        )
        return

    if tool_id in {"publication_count_by_year", "publication_growth"}:
        lineage_parameters.extend(result_category_keys)
        cursor.execute(
            f"""
            INSERT IGNORE INTO artifact_mark_membership
                (artifact_id, mark_key, work_id)
            SELECT %s, CAST(work.publication_year AS CHAR), scope.work_id
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              {lineage_selection}
              AND work.publication_year IN ({result_placeholders})
            """,
            lineage_parameters,
        )
        return

    if tool_id == "open_access_breakdown":
        lineage_parameters.extend(result_category_keys)
        cursor.execute(
            f"""
            INSERT IGNORE INTO artifact_mark_membership
                (artifact_id, mark_key, work_id)
            SELECT %s,
                   CASE
                       WHEN work.is_open_access = TRUE THEN 'open'
                       WHEN work.is_open_access = FALSE THEN 'closed'
                       ELSE 'unknown'
                   END,
                   scope.work_id
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              {lineage_selection}
              AND CASE
                      WHEN work.is_open_access = TRUE THEN 'open'
                      WHEN work.is_open_access = FALSE THEN 'closed'
                      ELSE 'unknown'
                  END IN ({result_placeholders})
            """,
            lineage_parameters,
        )
        return

    author_tool = tool_id in {
        "author_productivity",
        "author_citation_impact",
        "fsu_collaborators",
    }
    relation_table = "work_authors" if author_tool else "work_primary_fields"
    relation_key = "author_id" if author_tool else "field_id"
    lineage_relationship = ""
    if tool_id in {"author_productivity", "author_citation_impact"}:
        lineage_relationship = "AND relation.is_fsu_affiliated = TRUE"
    elif tool_id == "fsu_collaborators":
        lineage_relationship = """
            AND relation.is_fsu_affiliated = FALSE
            AND EXISTS (
                SELECT 1 FROM work_authors fsu_relation
                WHERE fsu_relation.work_id = scope.work_id
                  AND fsu_relation.is_fsu_affiliated = TRUE
            )
        """
    lineage_parameters.extend(result_category_keys)
    cursor.execute(
        f"""
        INSERT IGNORE INTO artifact_mark_membership
            (artifact_id, mark_key, work_id)
        SELECT %s, relation.{relation_key}, scope.work_id
        FROM artifact_mark_membership scope
        JOIN works work ON work.openalex_id = scope.work_id
        JOIN {relation_table} relation ON relation.work_id = scope.work_id
        WHERE scope.artifact_id = %s
          {lineage_selection}
          {lineage_relationship}
          AND relation.{relation_key} IN ({result_placeholders})
        """,
        lineage_parameters,
    )


def create_root_analysis(prompt: str) -> Dict[str, Any]:
    resolved_request = resolve_root_request(prompt)
    plan = resolved_request.plan
    intent = resolved_request.intent
    adaptation = resolved_request.adaptation
    executions = list(resolved_request.executions)
    rows: List[Dict[str, Any]] = []
    provenance: Dict[str, Any]

    for revision_index in range(MAX_EVALUATION_REVISIONS + 1):
        executor_executions = authorize_root_execution(plan)
        executions.extend(executor_executions)
        if isinstance(plan, CategoryRootPlan):
            sql, parameters = build_category_root_query(plan)
        elif isinstance(plan, RichRootPlan):
            sql, parameters = build_rich_root_query(plan)
        elif isinstance(plan, ProportionRootPlan):
            sql, parameters = build_proportion_root_query(plan)
        elif isinstance(plan, ScatterRootPlan):
            sql, parameters = build_scatter_root_query(plan)
        else:
            sql, parameters = build_publication_count_query(plan)

        with connect(read_database_config()) as connection:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(sql, parameters)
            rows = cursor.fetchall()
            rich_scope_count: Optional[int] = None
            if isinstance(plan, RichRootPlan):
                cursor.execute(
                    """
                    SELECT COUNT(DISTINCT openalex_id) AS work_count
                    FROM works
                    WHERE publication_year BETWEEN %s AND %s
                    """,
                    [plan.from_year, plan.to_year],
                )
                rich_scope_count = int(cursor.fetchone()["work_count"])
            cursor.execute(
                """
                SELECT provider, institution_id, institution_ror,
                       requested_from_year, requested_to_year, completed_at,
                       imported_work_count, source_filter
                FROM snapshot_imports
                WHERE status = 'completed'
                ORDER BY completed_at DESC, id DESC
                LIMIT 1
                """
            )
            provenance = cursor.fetchone()
            cursor.close()
        if provenance is None:
            raise RuntimeError("No completed OpenAlex snapshot is available")

        if isinstance(plan, RichRootPlan):
            total_work_count = rich_scope_count or 0
        elif isinstance(plan, ScatterRootPlan):
            total_work_count = len(rows)
        else:
            value_key = (
                "value"
                if isinstance(plan, (CategoryRootPlan, ProportionRootPlan))
                else "publication_count"
            )
            total_work_count = sum(int(row[value_key]) for row in rows)
        if total_work_count == 0:
            raise RuntimeError("The Root analysis has no work membership")
        result_columns = (
            ["category_key", "label", "value"]
            if isinstance(plan, (CategoryRootPlan, ProportionRootPlan))
            or (
                isinstance(plan, RichRootPlan)
                and plan.tool_id
                not in {"publication_growth", "top_author_publications"}
            )
            else (
                ["work_key", "label", "publication_year", "cited_by_count"]
                if isinstance(plan, ScatterRootPlan)
                or (
                    isinstance(plan, RichRootPlan)
                    and plan.tool_id == "top_author_publications"
                )
                else ["year", "publication_count"]
            )
        )
        evaluation = evaluate_creation(
            prompt=prompt,
            request_kind="root",
            intent=intent,
            plan=root_plan_payload(plan),
            execution_command=executor_executions[-1].output,
            result_summary={
                "rowCount": len(rows),
                "nonzeroGroupCount": len(rows),
                "totalDistinctWorks": total_work_count,
                "resultColumns": result_columns,
                "sort": (
                    "partition_order"
                    if isinstance(plan, ProportionRootPlan)
                    else f"value_{plan.sort_direction}"
                    if isinstance(plan, CategoryRootPlan)
                    else (
                        "work_grain"
                        if plan.tool_id == "top_author_publications"
                        else "year_asc"
                        if plan.tool_id == "publication_growth"
                        else f"value_{plan.sort_direction or 'desc'}"
                    )
                    if isinstance(plan, RichRootPlan)
                    else (
                        "work_grain"
                        if isinstance(plan, ScatterRootPlan)
                        else "year_asc"
                    )
                ),
            },
            adaptation=adaptation,
            revision_available=revision_index < MAX_EVALUATION_REVISIONS,
        )
        executions.extend(evaluation.executions)
        if evaluation.verdict == "pass":
            break
        if evaluation.verdict == "fail" or not evaluation.revision_instruction:
            raise evaluation_error(evaluation)
        revised_request = revise_root_request(
            prompt,
            evaluation.revision_instruction,
        )
        plan = revised_request.plan
        intent = revised_request.intent
        adaptation = revised_request.adaptation
        executions.extend(revised_request.executions)
    else:
        raise RuntimeError("The bounded Root revision loop did not finish")

    artifact_id = str(uuid4())
    year_predicate = {
        "field": "publication_year",
        "operator": "between",
        "value": {
            "startYear": plan.from_year,
            "endYear": plan.to_year,
        },
    }
    if isinstance(plan, RichRootPlan):
        metadata = TOOL_METADATA[plan.tool_id]
        category_domain = (
            [
                {"key": str(row["category_key"]), "label": row["label"]}
                for row in rows
            ]
            if plan.tool_id
            not in {"publication_growth", "top_author_publications"}
            else []
        )
        root_plan = {
            "source": "works",
            "toolId": plan.tool_id,
            "dimension": metadata["dimension"],
            "metric": tool_metric(plan.tool_id),
            "chartType": tool_chart_type(plan.tool_id),
            "fixedPredicates": [year_predicate],
            "linkedDimension": None,
            "sort": (
                "work_grain"
                if plan.tool_id == "top_author_publications"
                else "year_asc"
                if plan.tool_id == "publication_growth"
                else f"value_{plan.sort_direction or 'desc'}"
            ),
            "limit": plan.limit,
            "categoryDomain": category_domain,
            "fieldConvention": (
                "single_primary_field"
                if plan.tool_id == "average_citations_by_field"
                else None
            ),
            "populationConvention": (
                "year_over_year_change_in_distinct_works"
                if plan.tool_id == "publication_growth"
                else "fsu_affiliation_on_each_work"
                if plan.tool_id in {
                    "author_productivity",
                    "author_citation_impact",
                }
                else "non_fsu_coauthors_with_fsu_coauthor_on_each_work"
                if plan.tool_id == "fsu_collaborators"
                else "derived_top_fsu_author_then_related_works"
                if plan.tool_id == "top_author_publications"
                else "works_ranked_by_cited_by_count"
                if plan.tool_id == "citation_impact"
                else "average_snapshot_citations_by_primary_field"
            ),
            "operations": child_plan_payload(
                plan.tool_id,
                plan.limit,
                from_year=plan.from_year,
                to_year=plan.to_year,
                sort_direction=plan.sort_direction,
            )["operations"],
            "valueTitle": tool_value_display(plan.tool_id)[0],
            "valueFormat": tool_value_display(plan.tool_id)[1],
        }
        if plan.tool_id == "top_author_publications":
            root_plan.update(
                {
                    "xDimension": "publication_year",
                    "yDimension": "cited_by_count",
                    "grain": "work",
                }
            )
    elif isinstance(plan, CategoryRootPlan):
        category_domain = [
            {"key": str(row["category_key"]), "label": row["label"]}
            for row in rows
        ]
        root_plan = {
            "source": "works",
            "toolId": plan.tool_id,
            "dimension": plan.dimension,
            "metric": plan.metric,
            "chartType": "bar",
            "fixedPredicates": [year_predicate],
            "linkedDimension": None,
            "sort": f"value_{plan.sort_direction}",
            "limit": plan.limit,
            "categoryDomain": category_domain,
            "fieldConvention": "single_primary_field",
            "populationConvention": "ranked_primary_fields",
        }
    elif isinstance(plan, ProportionRootPlan):
        category_domain = [
            {"key": str(row["category_key"]), "label": row["label"]}
            for row in rows
        ]
        root_plan = {
            "source": "works",
            "toolId": plan.tool_id,
            "dimension": plan.dimension,
            "metric": plan.metric,
            "chartType": "donut",
            "fixedPredicates": [year_predicate],
            "linkedDimension": None,
            "sort": "partition_order",
            "limit": None,
            "categoryDomain": category_domain,
            "denominatorConvention": "all_distinct_works_in_root_scope",
            "unknownCategory": "unknown",
            "populationConvention": "exclusive_open_access_partition",
        }
    elif isinstance(plan, ScatterRootPlan):
        root_plan = {
            "source": "works",
            "toolId": plan.tool_id,
            "dimension": "publication_year,cited_by_count",
            "metric": "work_points",
            "chartType": "scatter",
            "fixedPredicates": [year_predicate],
            "linkedDimension": None,
            "xDimension": plan.x_dimension,
            "yDimension": plan.y_dimension,
            "grain": plan.grain,
            "populationConvention": "one_point_per_work",
        }
    else:
        root_plan = {
            "source": plan.source,
            "toolId": "publication_count_by_year",
            "dimension": plan.dimension,
            "metric": plan.metric,
            "chartType": "line",
            "fixedPredicates": [year_predicate],
            "linkedDimension": None,
        }

    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            INSERT INTO analysis_artifacts
                (id, node_id, kind, parent_id, tool_id, plan_json, created_at)
            VALUES (%s, 'BM1', 'root', NULL, %s, %s, %s)
            """,
            [
                artifact_id,
                (
                    plan.tool_id
                    if isinstance(
                        plan,
                        (
                            CategoryRootPlan,
                            ScatterRootPlan,
                            ProportionRootPlan,
                            RichRootPlan,
                        ),
                    )
                    else None
                ),
                json.dumps(root_plan),
                datetime.now(),
            ],
        )
        if isinstance(plan, RichRootPlan):
            if plan.tool_id == "publication_growth":
                cursor.execute(
                    """
                    INSERT INTO artifact_mark_membership
                        (artifact_id, mark_key, work_id)
                    SELECT %s, CAST(publication_year AS CHAR), openalex_id
                    FROM works
                    WHERE publication_year BETWEEN %s AND %s
                    """,
                    [artifact_id, plan.from_year, plan.to_year],
                )
            elif plan.tool_id in {"top_author_publications", "citation_impact"}:
                work_keys = [
                    str(
                        row[
                            "work_key"
                            if plan.tool_id == "top_author_publications"
                            else "category_key"
                        ]
                    )
                    for row in rows
                ]
                placeholders = ", ".join(["%s"] * len(work_keys))
                cursor.execute(
                    f"""
                    INSERT INTO artifact_mark_membership
                        (artifact_id, mark_key, work_id)
                    SELECT %s, openalex_id, openalex_id
                    FROM works
                    WHERE openalex_id IN ({placeholders})
                    """,
                    [artifact_id, *work_keys],
                )
            else:
                category_keys = [str(row["category_key"]) for row in rows]
                placeholders = ", ".join(["%s"] * len(category_keys))
                if plan.tool_id == "average_citations_by_field":
                    relation_table = "work_primary_fields"
                    relation_key = "field_id"
                    relation_filter = ""
                else:
                    relation_table = "work_authors"
                    relation_key = "author_id"
                    relation_filter = (
                        "AND relation.is_fsu_affiliated = TRUE"
                        if plan.tool_id
                        in {"author_productivity", "author_citation_impact"}
                        else """
                            AND relation.is_fsu_affiliated = FALSE
                            AND EXISTS (
                                SELECT 1 FROM work_authors fsu_relation
                                WHERE fsu_relation.work_id = work.openalex_id
                                  AND fsu_relation.is_fsu_affiliated = TRUE
                            )
                        """
                    )
                cursor.execute(
                    f"""
                    INSERT IGNORE INTO artifact_mark_membership
                        (artifact_id, mark_key, work_id)
                    SELECT %s, relation.{relation_key}, work.openalex_id
                    FROM works work
                    JOIN {relation_table} relation
                      ON relation.work_id = work.openalex_id
                    WHERE work.publication_year BETWEEN %s AND %s
                      {relation_filter}
                      AND relation.{relation_key} IN ({placeholders})
                    """,
                    [artifact_id, plan.from_year, plan.to_year, *category_keys],
                )
        elif isinstance(plan, CategoryRootPlan):
            category_keys = [str(row["category_key"]) for row in rows]
            placeholders = ", ".join(["%s"] * len(category_keys))
            cursor.execute(
                f"""
                INSERT IGNORE INTO artifact_mark_membership
                    (artifact_id, mark_key, work_id)
                SELECT %s, relation.field_id, work.openalex_id
                FROM works work
                JOIN work_primary_fields relation
                  ON relation.work_id = work.openalex_id
                WHERE work.publication_year BETWEEN %s AND %s
                  AND relation.field_id IN ({placeholders})
                """,
                [artifact_id, plan.from_year, plan.to_year, *category_keys],
            )
        elif isinstance(plan, ProportionRootPlan):
            cursor.execute(
                """
                INSERT INTO artifact_mark_membership
                    (artifact_id, mark_key, work_id)
                SELECT %s,
                       CASE
                           WHEN is_open_access = TRUE THEN 'open'
                           WHEN is_open_access = FALSE THEN 'closed'
                           ELSE 'unknown'
                       END,
                       openalex_id
                FROM works
                WHERE publication_year BETWEEN %s AND %s
                """,
                [artifact_id, plan.from_year, plan.to_year],
            )
        elif isinstance(plan, ScatterRootPlan):
            cursor.execute(
                """
                INSERT INTO artifact_mark_membership
                    (artifact_id, mark_key, work_id)
                SELECT %s, openalex_id, openalex_id
                FROM works
                WHERE publication_year BETWEEN %s AND %s
                """,
                [artifact_id, plan.from_year, plan.to_year],
            )
        else:
            cursor.execute(
                """
                INSERT INTO artifact_mark_membership
                    (artifact_id, mark_key, work_id)
                SELECT %s, CAST(publication_year AS CHAR), openalex_id
                FROM works
                WHERE publication_year BETWEEN %s AND %s
                """,
                [artifact_id, plan.from_year, plan.to_year],
            )
        cursor.execute(
            """
            SELECT COUNT(DISTINCT work_id) AS work_count
            FROM artifact_mark_membership
            WHERE artifact_id = %s
            """,
            [artifact_id],
        )
        root_scope_count = int(cursor.fetchone()["work_count"])
        if root_scope_count == 0:
            cursor.close()
            raise RuntimeError("The Root analysis has no work membership")
        connection.commit()
        cursor.close()

    if isinstance(plan, RichRootPlan):
        metadata = TOOL_METADATA[plan.tool_id]
        if plan.tool_id == "publication_growth":
            data = [
                {
                    "year": int(row["year"]),
                    "publicationCount": (
                        float(row["publication_count"])
                        if row["publication_count"] is not None
                        else None
                    ),
                }
                for row in rows
            ]
        elif plan.tool_id == "top_author_publications":
            data = [
                {
                    "key": str(row["work_key"]),
                    "label": row["label"],
                    "publicationYear": int(row["publication_year"]),
                    "citationCount": int(row["cited_by_count"]),
                }
                for row in rows
            ]
        else:
            data = [
                {
                    "key": str(row["category_key"]),
                    "label": row["label"],
                    "value": (
                        float(row["value"])
                        if plan.tool_id == "average_citations_by_field"
                        else int(row["value"])
                    ),
                }
                for row in rows
            ]
        title = metadata["title"]
        description = (
            f"{metadata['description']} Scope: {plan.from_year}-{plan.to_year}."
        )
    elif isinstance(plan, CategoryRootPlan):
        data: List[Dict[str, Any]] = [
            {
                "key": str(row["category_key"]),
                "label": row["label"],
                "value": int(row["value"]),
            }
            for row in rows
        ]
        title = "FSU research fields"
        description = (
            f"{plan.limit} primary research fields with the "
            f"{'fewest' if plan.sort_direction == 'asc' else 'most'} distinct works "
            f"from {plan.from_year} to {plan.to_year}."
        )
    elif isinstance(plan, ProportionRootPlan):
        data = proportion_data(rows)
        title = "Open-access distribution"
        description = (
            f"Open, closed, and unknown access status as a share of all "
            f"distinct works from {plan.from_year} to {plan.to_year}."
        )
    elif isinstance(plan, ScatterRootPlan):
        data = [
            {
                "key": str(row["work_key"]),
                "label": row["label"],
                "publicationYear": int(row["publication_year"]),
                "citationCount": int(row["cited_by_count"]),
            }
            for row in rows
        ]
        title = "Publication year and citation count"
        description = (
            f"One point per work from {plan.from_year} to {plan.to_year}; "
            "citation counts come from the local OpenAlex snapshot."
        )
    else:
        counts = {int(row["year"]): int(row["publication_count"]) for row in rows}
        data = [
            {"year": year, "publicationCount": counts.get(year, 0)}
            for year in range(plan.from_year, plan.to_year + 1)
        ]
        title = "FSU publications by year"
        description = (
            f"Distinct works in the local OpenAlex snapshot from "
            f"{plan.from_year} to {plan.to_year}."
        )
    completed_at = provenance["completed_at"]

    return {
        "artifactId": artifact_id,
        "title": title,
        "description": description,
        "sourceLabel": "OpenAlex / MySQL",
        "data": data,
        "plan": root_plan,
        "diagnostics": {
            "validation": "passed",
            "rootScopeCount": root_scope_count,
            "effectiveScopeCount": root_scope_count,
            "sql": compact_sql(sql),
            "parameters": parameters,
            **agent_diagnostics(executions),
        },
        "adaptationNotice": adaptation,
        "provenance": {
            "provider": provenance["provider"],
            "institutionId": provenance["institution_id"],
            "institutionRor": provenance["institution_ror"],
            "fromYear": provenance["requested_from_year"],
            "toYear": provenance["requested_to_year"],
            "completedAt": completed_at.isoformat() if completed_at else None,
            "importedWorkCount": provenance["imported_work_count"],
            "sourceFilter": provenance["source_filter"],
        },
    }


def create_child_analysis(
    root_artifact_id: str,
    tool_id: str,
    selection: Optional[Dict[str, Any]],
    *,
    limit: Optional[int] = 10,
    executions: Optional[List[Any]] = None,
    adaptation_notice: Optional[str] = None,
    prompt_from_year: Optional[int] = None,
    prompt_to_year: Optional[int] = None,
    sort_direction: Optional[str] = None,
) -> Dict[str, Any]:
    metadata = TOOL_METADATA.get(tool_id)
    if metadata is None:
        raise ValueError("Unsupported analysis tool")

    normalized_selection = normalize_selection(selection)
    from_year: Optional[int] = None
    to_year: Optional[int] = None
    min_citations: Optional[int] = None
    max_citations: Optional[int] = None
    selected_category_keys: Optional[List[str]] = None
    if normalized_selection is not None:
        if "categoryKeys" in normalized_selection:
            selected_category_keys = normalized_selection["categoryKeys"]
        else:
            from_year, to_year = selection_bounds(normalized_selection)
            if "minCitations" in normalized_selection:
                min_citations, max_citations = citation_bounds(
                    normalized_selection
                )

    plan = ChildAnalysisPlan(
        tool_id=tool_id,
        root_artifact_id=root_artifact_id,
        from_year=from_year,
        to_year=to_year,
        min_citations=min_citations,
        max_citations=max_citations,
        category_keys=(
            tuple(selected_category_keys)
            if selected_category_keys is not None
            else None
        ),
        limit=limit,
        prompt_from_year=prompt_from_year,
        prompt_to_year=prompt_to_year,
        sort_direction=sort_direction or "desc",
    )
    sql, parameters = build_child_analysis_query(plan)

    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, kind, plan_json FROM analysis_artifacts WHERE id = %s",
            [root_artifact_id],
        )
        root = cursor.fetchone()
        if root is None:
            cursor.close()
            raise ValueError("Root artifact does not exist")
        if root["kind"] != "root":
            cursor.close()
            raise ValueError("Children can only be created from a Root artifact")

        root_plan = root["plan_json"]
        if isinstance(root_plan, str):
            root_plan = json.loads(root_plan)
        validate_root_linked_selection(root_plan, normalized_selection)

        prepared_relation = (
            "work_authors"
            if tool_id in {
                "author_productivity",
                "author_citation_impact",
                "fsu_collaborators",
                "top_author_publications",
            }
            else "work_primary_fields"
            if tool_id in {"research_fields", "average_citations_by_field"}
            else None
        )
        if prepared_relation is not None:
            cursor.execute(f"SELECT COUNT(*) AS count FROM {prepared_relation}")
            if int(cursor.fetchone()["count"]) == 0:
                cursor.close()
                raise RuntimeError(
                    "Analysis data is not prepared. Run: "
                    "python -m backend.prepare_analysis_data"
                )

        cursor.execute(sql, parameters)
        rows = cursor.fetchall()
        effective_scope_sql = """
            SELECT COUNT(DISTINCT scope.work_id) AS work_count
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
        """
        effective_scope_parameters: List[Any] = [root_artifact_id]
        if from_year is not None and to_year is not None:
            effective_scope_sql += (
                " AND work.publication_year BETWEEN %s AND %s"
            )
            effective_scope_parameters.extend([from_year, to_year])
            if min_citations is not None and max_citations is not None:
                effective_scope_sql += (
                    " AND work.cited_by_count BETWEEN %s AND %s"
                )
                effective_scope_parameters.extend(
                    [min_citations, max_citations]
                )
        elif selected_category_keys is not None:
            placeholders = ", ".join(["%s"] * len(selected_category_keys))
            effective_scope_sql += f" AND scope.mark_key IN ({placeholders})"
            effective_scope_parameters.extend(selected_category_keys)
        if prompt_from_year is not None and prompt_to_year is not None:
            effective_scope_sql += (
                " AND work.publication_year BETWEEN %s AND %s"
            )
            effective_scope_parameters.extend(
                [prompt_from_year, prompt_to_year]
            )
        cursor.execute(effective_scope_sql, effective_scope_parameters)
        effective_scope_count = int(cursor.fetchone()["work_count"])
        cursor.execute(
            """
            SELECT COUNT(DISTINCT work_id) AS work_count
            FROM artifact_mark_membership
            WHERE artifact_id = %s
            """,
            [root_artifact_id],
        )
        root_scope_count = int(cursor.fetchone()["work_count"])
        cursor.execute(
            "SELECT COUNT(*) AS child_count FROM analysis_artifacts WHERE parent_id = %s",
            [root_artifact_id],
        )
        node_id = f"BM{int(cursor.fetchone()['child_count']) + 2}"
        child_id = str(uuid4())
        child_plan = {
            "source": "root_scope",
            "toolId": tool_id,
            "dimension": metadata["dimension"],
            "metric": tool_metric(tool_id),
            "chartType": tool_chart_type(tool_id),
            "fixedPredicates": (
                [
                    {
                        "field": "publication_year",
                        "operator": "between",
                        "value": {
                            "startYear": prompt_from_year,
                            "endYear": prompt_to_year,
                        },
                        "source": "prompt",
                    }
                ]
                if prompt_from_year is not None
                else []
            ),
            "linkedDimension": root_plan["dimension"],
            "linkedSelection": normalized_selection,
            "sort": (
                "year_asc"
                if tool_id in {"publication_count_by_year", "publication_growth"}
                else "work_grain"
                if tool_id in {"citation_scatter", "top_author_publications"}
                else "partition_order"
                if tool_id == "open_access_breakdown"
                else f"value_{sort_direction or 'desc'}"
            ),
            "limit": plan.limit,
            "fieldConvention": (
                "single_primary_field"
                if tool_id in {"research_fields", "average_citations_by_field"}
                else None
            ),
            "populationConvention": (
                "year_over_year_change_in_distinct_works"
                if tool_id == "publication_growth"
                else "distinct_works_by_year"
                if tool_id == "publication_count_by_year"
                else "one_point_per_work"
                if tool_id == "citation_scatter"
                else "exclusive_open_access_partition"
                if tool_id == "open_access_breakdown"
                else "fsu_affiliation_on_each_work"
                if tool_id in {"author_productivity", "author_citation_impact"}
                else "non_fsu_coauthors_with_fsu_coauthor_on_each_work"
                if tool_id == "fsu_collaborators"
                else "derived_top_fsu_author_then_one_point_per_related_work"
                if tool_id == "top_author_publications"
                else (
                    "works_with_a_primary_field"
                    if tool_id == "research_fields"
                    else "works_ranked_by_cited_by_count"
                )
            ),
            "operations": child_plan_payload(
                tool_id,
                limit,
                from_year=prompt_from_year,
                to_year=prompt_to_year,
                sort_direction=sort_direction,
            )["operations"],
            "valueTitle": tool_value_display(tool_id)[0],
            "valueFormat": tool_value_display(tool_id)[1],
            "denominatorConvention": (
                "all_distinct_works_in_effective_scope"
                if tool_id == "open_access_breakdown"
                else None
            ),
        }
        cursor.execute(
            """
            INSERT INTO analysis_artifacts
                (id, node_id, kind, parent_id, tool_id, plan_json, created_at)
            VALUES (%s, %s, 'child', %s, %s, %s, %s)
            """,
            [
                child_id,
                node_id,
                root_artifact_id,
                tool_id,
                json.dumps(child_plan),
                datetime.now(),
            ],
        )
        category_keys = [
            str(
                row[
                    "year"
                    if tool_id in {"publication_count_by_year", "publication_growth"}
                    else "work_key"
                    if tool_id in {"citation_scatter", "top_author_publications"}
                    else "category_key"
                ]
            )
            for row in rows
        ]
        replace_child_lineage(
            cursor,
            child_id,
            root_artifact_id,
            tool_id,
            from_year,
            to_year,
            min_citations,
            max_citations,
            selected_category_keys,
            category_keys,
            prompt_from_year,
            prompt_to_year,
        )
        connection.commit()
        cursor.close()

    if from_year is not None:
        scope_label = f"{from_year}-{to_year}"
        if min_citations is not None:
            scope_label += f", {min_citations}-{max_citations} citations"
    elif selected_category_keys is not None:
        scope_label = f"{len(selected_category_keys)} selected categories"
    else:
        scope_label = "full Root Scope"
    if prompt_from_year is not None:
        scope_label += f"; prompt years {prompt_from_year}-{prompt_to_year}"
    return {
        "artifactId": child_id,
        "nodeId": node_id,
        "parentArtifactId": root_artifact_id,
        "title": metadata["title"],
        "description": f"{metadata['description']} Scope: {scope_label}.",
        "sourceLabel": "Deterministic MySQL tool",
        "data": (
            [
                {
                    "key": str(row["work_key"]),
                    "label": row["label"],
                    "publicationYear": int(row["publication_year"]),
                    "citationCount": int(row["cited_by_count"]),
                }
                for row in rows
            ]
            if tool_id in {"citation_scatter", "top_author_publications"}
            else [
                {
                    "year": int(row["year"]),
                    "publicationCount": (
                        float(row["publication_count"])
                        if row["publication_count"] is not None
                        else None
                    ),
                }
                for row in rows
            ]
            if tool_id in {"publication_count_by_year", "publication_growth"}
            else proportion_data(rows)
            if tool_id == "open_access_breakdown"
            else [
                {
                    "key": str(row["category_key"]),
                    "label": row["label"],
                    "value": (
                        float(row["value"])
                        if tool_id == "average_citations_by_field"
                        else int(row["value"])
                    ),
                }
                for row in rows
            ]
        ),
        "plan": child_plan,
        "linkedSelection": normalized_selection,
        "diagnostics": {
            "validation": "passed",
            "rootScopeCount": root_scope_count,
            "effectiveScopeCount": effective_scope_count,
            "sql": compact_sql(sql),
            "parameters": parameters,
            **(
                agent_diagnostics(executions)
                if executions is not None
                else {"modelCalls": 0, "agentTrace": []}
            ),
        },
        "adaptationNotice": adaptation_notice,
    }


def create_child_analysis_from_prompt(
    root_artifact_id: str,
    prompt: str,
    selection: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT kind, plan_json FROM analysis_artifacts WHERE id = %s",
            [root_artifact_id],
        )
        root = cursor.fetchone()
        cursor.close()
    if root is None:
        raise ValueError("Root artifact does not exist")
    if root["kind"] != "root":
        raise ValueError("Children can only be created from a Root artifact")

    normalized_selection = normalize_selection(selection)
    from_year: Optional[int] = None
    to_year: Optional[int] = None
    min_citations: Optional[int] = None
    max_citations: Optional[int] = None
    selected_category_keys: Optional[List[str]] = None
    if normalized_selection is not None:
        if "categoryKeys" in normalized_selection:
            selected_category_keys = normalized_selection["categoryKeys"]
        else:
            from_year, to_year = selection_bounds(normalized_selection)
            if "minCitations" in normalized_selection:
                min_citations, max_citations = citation_bounds(
                    normalized_selection
                )
    root_plan = root["plan_json"]
    if isinstance(root_plan, str):
        root_plan = json.loads(root_plan)
    validate_root_linked_selection(root_plan, normalized_selection)

    resolved_request = resolve_child_request(prompt)
    intent = resolved_request.intent
    adaptation = resolved_request.adaptation
    tool_id = resolved_request.tool_id
    limit = resolved_request.limit
    prompt_from_year = resolved_request.prompt_from_year
    prompt_to_year = resolved_request.prompt_to_year
    sort_direction = resolved_request.sort_direction
    validate_root_selection(root_plan, prompt_from_year, prompt_to_year)
    executions = list(resolved_request.executions)

    for revision_index in range(MAX_EVALUATION_REVISIONS + 1):
        executor_executions = authorize_child_execution(
            tool_id,
            limit,
            from_year=prompt_from_year,
            to_year=prompt_to_year,
            sort_direction=sort_direction,
        )
        executions.extend(executor_executions)
        preview_plan = ChildAnalysisPlan(
            tool_id=tool_id,
            root_artifact_id=root_artifact_id,
            from_year=from_year,
            to_year=to_year,
            min_citations=min_citations,
            max_citations=max_citations,
            category_keys=(
                tuple(selected_category_keys)
                if selected_category_keys is not None
                else None
            ),
            limit=limit,
            prompt_from_year=prompt_from_year,
            prompt_to_year=prompt_to_year,
            sort_direction=sort_direction or "desc",
        )
        preview_sql, preview_parameters = build_child_analysis_query(preview_plan)
        with connect(read_database_config()) as connection:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(preview_sql, preview_parameters)
            preview_rows = cursor.fetchall()
            cursor.close()
        values = (
            [int(row["cited_by_count"]) for row in preview_rows]
            if tool_id in {"citation_scatter", "top_author_publications"}
            else [
                float(row["publication_count"])
                for row in preview_rows
                if row["publication_count"] is not None
            ]
            if tool_id in {"publication_count_by_year", "publication_growth"}
            else [float(row["value"]) for row in preview_rows]
        )
        evaluation = evaluate_creation(
            prompt=prompt,
            request_kind="child",
            intent=intent,
            plan=child_plan_payload(
                tool_id,
                limit,
                from_year=prompt_from_year,
                to_year=prompt_to_year,
                sort_direction=sort_direction,
            ),
            execution_command=executor_executions[-1].output,
            result_summary={
                "rowCount": len(preview_rows),
                "resultColumns": (
                    ["work_key", "label", "publication_year", "cited_by_count"]
                    if tool_id in {"citation_scatter", "top_author_publications"}
                    else ["year", "publication_count"]
                    if tool_id in {"publication_count_by_year", "publication_growth"}
                    else ["category_key", "label", "value"]
                ),
                "metric": tool_metric(tool_id),
                "sort": (
                    "work_grain"
                    if tool_id in {"citation_scatter", "top_author_publications"}
                    else "year_asc"
                    if tool_id in {"publication_count_by_year", "publication_growth"}
                    else "partition_order"
                    if tool_id == "open_access_breakdown"
                    else f"value_{sort_direction or 'desc'}"
                ),
                "highestValue": max(values) if values else None,
                "lowestDisplayedValue": min(values) if values else None,
                "selection": normalized_selection,
                "promptYearFilter": (
                    {"fromYear": prompt_from_year, "toYear": prompt_to_year}
                    if prompt_from_year is not None
                    else None
                ),
            },
            adaptation=adaptation,
            revision_available=revision_index < MAX_EVALUATION_REVISIONS,
        )
        executions.extend(evaluation.executions)
        if evaluation.verdict == "pass":
            break
        if evaluation.verdict == "fail" or not evaluation.revision_instruction:
            raise evaluation_error(evaluation)
        revised_request = revise_child_request(
            prompt,
            evaluation.revision_instruction,
        )
        intent = revised_request.intent
        adaptation = revised_request.adaptation
        tool_id = revised_request.tool_id
        limit = revised_request.limit
        prompt_from_year = revised_request.prompt_from_year
        prompt_to_year = revised_request.prompt_to_year
        sort_direction = revised_request.sort_direction
        validate_root_selection(root_plan, prompt_from_year, prompt_to_year)
        executions.extend(revised_request.executions)
    else:
        raise RuntimeError("The bounded Child revision loop did not finish")

    return create_child_analysis(
        root_artifact_id,
        tool_id,
        normalized_selection,
        limit=limit,
        executions=executions,
        adaptation_notice=adaptation,
        prompt_from_year=prompt_from_year,
        prompt_to_year=prompt_to_year,
        sort_direction=sort_direction,
    )


def filter_child_analyses(
    root_artifact_id: str,
    selection: Dict[str, Any],
) -> Dict[str, Any]:
    normalized_selection = normalize_selection(selection, required=True)
    if normalized_selection is None:
        raise ValueError("A Root selection is required")
    from_year: Optional[int] = None
    to_year: Optional[int] = None
    min_citations: Optional[int] = None
    max_citations: Optional[int] = None
    selected_category_keys: Optional[List[str]] = None
    if "categoryKeys" in normalized_selection:
        selected_category_keys = normalized_selection["categoryKeys"]
    else:
        from_year, to_year = selection_bounds(normalized_selection, required=True)
        if "minCitations" in normalized_selection:
            min_citations, max_citations = citation_bounds(
                normalized_selection
            )
    started_at = perf_counter()

    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, kind, plan_json FROM analysis_artifacts WHERE id = %s",
            [root_artifact_id],
        )
        root = cursor.fetchone()
        if root is None:
            cursor.close()
            raise ValueError("Root artifact does not exist")
        if root["kind"] != "root":
            cursor.close()
            raise ValueError("Filtering requires a Root artifact")

        root_plan = root["plan_json"]
        if isinstance(root_plan, str):
            root_plan = json.loads(root_plan)
        validate_root_linked_selection(root_plan, normalized_selection)

        cursor.execute(
            """
            SELECT id, node_id, tool_id, plan_json
            FROM analysis_artifacts
            WHERE parent_id = %s AND kind = 'child'
            ORDER BY created_at, id
            """,
            [root_artifact_id],
        )
        children = cursor.fetchall()
        if not children:
            cursor.close()
            raise ValueError("No child analyses are available to filter")

        cursor.execute(
            """
            SELECT COUNT(DISTINCT work_id) AS work_count
            FROM artifact_mark_membership
            WHERE artifact_id = %s
            """,
            [root_artifact_id],
        )
        root_scope_count = int(cursor.fetchone()["work_count"])
        effective_scope_sql = """
            SELECT COUNT(DISTINCT scope.work_id) AS work_count
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
        """
        effective_scope_parameters: List[Any] = [root_artifact_id]
        if from_year is not None and to_year is not None:
            effective_scope_sql += (
                " AND work.publication_year BETWEEN %s AND %s"
            )
            effective_scope_parameters.extend([from_year, to_year])
            if min_citations is not None and max_citations is not None:
                effective_scope_sql += (
                    " AND work.cited_by_count BETWEEN %s AND %s"
                )
                effective_scope_parameters.extend(
                    [min_citations, max_citations]
                )
        elif selected_category_keys is not None:
            placeholders = ", ".join(["%s"] * len(selected_category_keys))
            effective_scope_sql += f" AND scope.mark_key IN ({placeholders})"
            effective_scope_parameters.extend(selected_category_keys)
        cursor.execute(effective_scope_sql, effective_scope_parameters)
        effective_scope_count = int(cursor.fetchone()["work_count"])

        updates: List[Dict[str, Any]] = []
        for child in children:
            tool_id = child["tool_id"]
            metadata = TOOL_METADATA.get(tool_id)
            if metadata is None:
                cursor.close()
                raise ValueError(f"Unsupported stored tool: {tool_id}")

            stored_plan = child["plan_json"]
            if isinstance(stored_plan, str):
                stored_plan = json.loads(stored_plan)
            stored_limit = stored_plan.get("limit", 10)
            limit = int(stored_limit) if stored_limit is not None else None
            prompt_predicate = next(
                (
                    predicate
                    for predicate in stored_plan.get("fixedPredicates", [])
                    if predicate.get("source") == "prompt"
                    and predicate.get("field") == "publication_year"
                ),
                None,
            )
            prompt_value = (
                prompt_predicate.get("value", {})
                if isinstance(prompt_predicate, dict)
                else {}
            )
            prompt_from_year = prompt_value.get("startYear")
            prompt_to_year = prompt_value.get("endYear")
            stored_sort = str(stored_plan.get("sort", "value_desc"))
            sort_direction = "asc" if stored_sort.endswith("_asc") else "desc"
            query_plan = ChildAnalysisPlan(
                tool_id=tool_id,
                root_artifact_id=root_artifact_id,
                from_year=from_year,
                to_year=to_year,
                min_citations=min_citations,
                max_citations=max_citations,
                category_keys=(
                    tuple(selected_category_keys)
                    if selected_category_keys is not None
                    else None
                ),
                limit=limit,
                prompt_from_year=prompt_from_year,
                prompt_to_year=prompt_to_year,
                sort_direction=sort_direction,
            )
            sql, parameters = build_child_analysis_query(query_plan)
            cursor.execute(sql, parameters)
            rows = cursor.fetchall()

            child_effective_sql = effective_scope_sql
            child_effective_parameters = list(effective_scope_parameters)
            if prompt_from_year is not None and prompt_to_year is not None:
                child_effective_sql += (
                    " AND work.publication_year BETWEEN %s AND %s"
                )
                child_effective_parameters.extend(
                    [prompt_from_year, prompt_to_year]
                )
            cursor.execute(child_effective_sql, child_effective_parameters)
            child_effective_scope_count = int(cursor.fetchone()["work_count"])

            updated_plan = replace_linked_selection(
                stored_plan,
                normalized_selection,
            )
            cursor.execute(
                "UPDATE analysis_artifacts SET plan_json = %s WHERE id = %s",
                [json.dumps(updated_plan), child["id"]],
            )
            replace_child_lineage(
                cursor,
                child["id"],
                root_artifact_id,
                tool_id,
                from_year,
                to_year,
                min_citations,
                max_citations,
                selected_category_keys,
                [
                    str(
                        row[
                            "work_key"
                            if tool_id in {"citation_scatter", "top_author_publications"}
                            else "year"
                            if tool_id in {"publication_count_by_year", "publication_growth"}
                            else "category_key"
                        ]
                    )
                    for row in rows
                ],
                prompt_from_year,
                prompt_to_year,
            )
            scope_label = (
                f"{from_year}-{to_year}"
                if from_year is not None
                else f"{len(selected_category_keys or [])} selected categories"
            )
            if min_citations is not None:
                scope_label += f", {min_citations}-{max_citations} citations"
            updates.append(
                {
                    "artifactId": child["id"],
                    "nodeId": child["node_id"],
                    "title": metadata["title"],
                    "description": (
                        f"{metadata['description']} "
                        f"Scope: {scope_label}."
                    ),
                    "sourceLabel": "Deterministic MySQL tool",
                    "data": (
                        [
                            {
                                "key": str(row["work_key"]),
                                "label": row["label"],
                                "publicationYear": int(row["publication_year"]),
                                "citationCount": int(row["cited_by_count"]),
                            }
                            for row in rows
                        ]
                        if tool_id in {"citation_scatter", "top_author_publications"}
                        else [
                            {
                                "year": int(row["year"]),
                                "publicationCount": (
                                    float(row["publication_count"])
                                    if row["publication_count"] is not None
                                    else None
                                ),
                            }
                            for row in rows
                        ]
                        if tool_id in {"publication_count_by_year", "publication_growth"}
                        else proportion_data(rows)
                        if tool_id == "open_access_breakdown"
                        else [
                            {
                                "key": str(row["category_key"]),
                                "label": row["label"],
                                "value": (
                                    float(row["value"])
                                    if tool_id == "average_citations_by_field"
                                    else int(row["value"])
                                ),
                            }
                            for row in rows
                        ]
                    ),
                    "plan": updated_plan,
                    "linkedSelection": normalized_selection,
                    "diagnostics": {
                        "validation": "passed",
                        "rootScopeCount": root_scope_count,
                        "effectiveScopeCount": child_effective_scope_count,
                        "sql": compact_sql(sql),
                        "parameters": parameters,
                        "modelCalls": 0,
                    },
                }
            )

        connection.commit()
        cursor.close()

    return {
        "selection": normalized_selection,
        "children": updates,
        "diagnostics": {
            "childCount": len(updates),
            "analysisQueryCount": len(updates),
            "elapsedMs": round((perf_counter() - started_at) * 1000, 2),
            "modelCalls": 0,
        },
    }
