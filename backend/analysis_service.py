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
    revise_child_plan,
    revise_root_plan,
    root_plan_payload,
)
from .db import connect, read_database_config
from .query_builder import (
    ChildAnalysisPlan,
    build_child_analysis_query,
    build_publication_count_query,
)


TOOL_METADATA = {
    "author_productivity": {
        "title": "Most productive FSU authors",
        "description": (
            "Top authors with an FSU affiliation on the publication, "
            "ranked by distinct works in scope."
        ),
        "dimension": "author",
    },
    "research_fields": {
        "title": "Leading research fields",
        "description": "Top primary research fields by distinct publications in scope.",
        "dimension": "research_field",
    },
}


def compact_sql(sql: str) -> str:
    return " ".join(sql.split())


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


def replace_linked_selection(
    stored_plan: Dict[str, Any],
    selection: Dict[str, int],
) -> Dict[str, Any]:
    return {**stored_plan, "linkedSelection": {**selection}}


def replace_child_lineage(
    cursor: Any,
    child_id: str,
    root_artifact_id: str,
    tool_id: str,
    from_year: Optional[int],
    to_year: Optional[int],
    category_keys: List[str],
) -> None:
    cursor.execute(
        "DELETE FROM artifact_mark_membership WHERE artifact_id = %s",
        [child_id],
    )
    if not category_keys:
        return

    placeholders = ", ".join(["%s"] * len(category_keys))
    relation_table = (
        "work_authors" if tool_id == "author_productivity" else "work_primary_fields"
    )
    relation_key = "author_id" if tool_id == "author_productivity" else "field_id"
    lineage_parameters: List[Any] = [child_id, root_artifact_id]
    lineage_selection = ""
    lineage_relationship = (
        "AND relation.is_fsu_affiliated = TRUE"
        if tool_id == "author_productivity"
        else ""
    )
    if from_year is not None and to_year is not None:
        lineage_selection = "AND work.publication_year BETWEEN %s AND %s"
        lineage_parameters.extend([from_year, to_year])
    lineage_parameters.extend(category_keys)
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
          AND relation.{relation_key} IN ({placeholders})
        """,
        lineage_parameters,
    )


def create_root_analysis(prompt: str) -> Dict[str, Any]:
    resolved_request = resolve_root_request(prompt)
    plan = resolved_request.plan
    executions = list(resolved_request.executions)
    rows: List[Dict[str, Any]] = []
    provenance: Dict[str, Any]

    for revision_index in range(MAX_EVALUATION_REVISIONS + 1):
        executor_executions = authorize_root_execution(plan)
        executions.extend(executor_executions)
        sql, parameters = build_publication_count_query(plan)

        with connect(read_database_config()) as connection:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(sql, parameters)
            rows = cursor.fetchall()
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

        total_work_count = sum(int(row["publication_count"]) for row in rows)
        if total_work_count == 0:
            raise RuntimeError("The Root analysis has no work membership")
        evaluation = evaluate_creation(
            prompt=prompt,
            request_kind="root",
            intent=resolved_request.intent,
            plan=root_plan_payload(plan),
            execution_command=executor_executions[-1].output,
            result_summary={
                "rowCount": len(rows),
                "nonzeroGroupCount": len(rows),
                "totalDistinctWorks": total_work_count,
                "resultColumns": ["year", "publication_count"],
                "sort": "year_asc",
            },
            adaptation=resolved_request.adaptation,
            revision_available=revision_index < MAX_EVALUATION_REVISIONS,
        )
        executions.extend(evaluation.executions)
        if evaluation.verdict == "pass":
            break
        if evaluation.verdict == "fail" or not evaluation.revision_instruction:
            raise evaluation_error(evaluation)
        plan, planner_executions = revise_root_plan(
            prompt,
            resolved_request.intent,
            evaluation.revision_instruction,
        )
        executions.extend(planner_executions)
    else:
        raise RuntimeError("The bounded Root revision loop did not finish")

    artifact_id = str(uuid4())
    root_plan = {
        "source": plan.source,
        "dimension": plan.dimension,
        "metric": plan.metric,
        "chartType": "line",
        "fixedPredicates": [
            {
                "field": "publication_year",
                "operator": "between",
                "value": {
                    "startYear": plan.from_year,
                    "endYear": plan.to_year,
                },
            }
        ],
        "linkedDimension": None,
    }

    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            INSERT INTO analysis_artifacts
                (id, node_id, kind, parent_id, tool_id, plan_json, created_at)
            VALUES (%s, 'BM1', 'root', NULL, NULL, %s, %s)
            """,
            [artifact_id, json.dumps(root_plan), datetime.now()],
        )
        cursor.execute(
            """
            INSERT INTO artifact_mark_membership (artifact_id, mark_key, work_id)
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
        connection.commit()
        cursor.close()

    counts = {int(row["year"]): int(row["publication_count"]) for row in rows}
    data: List[Dict[str, int]] = [
        {"year": year, "publicationCount": counts.get(year, 0)}
        for year in range(plan.from_year, plan.to_year + 1)
    ]
    completed_at = provenance["completed_at"]

    return {
        "artifactId": artifact_id,
        "title": "FSU publications by year",
        "description": (
            f"Distinct works in the local OpenAlex snapshot from "
            f"{plan.from_year} to {plan.to_year}."
        ),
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
        "adaptationNotice": resolved_request.adaptation,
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
    limit: int = 10,
    executions: Optional[List[Any]] = None,
    adaptation_notice: Optional[str] = None,
) -> Dict[str, Any]:
    metadata = TOOL_METADATA.get(tool_id)
    if metadata is None:
        raise ValueError("Unsupported analysis tool")

    from_year, to_year = selection_bounds(selection)

    plan = ChildAnalysisPlan(
        tool_id=tool_id,
        root_artifact_id=root_artifact_id,
        from_year=from_year,
        to_year=to_year,
        limit=limit,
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
        validate_root_selection(root_plan, from_year, to_year)

        prepared_relation = (
            "work_authors"
            if tool_id == "author_productivity"
            else "work_primary_fields"
        )
        cursor.execute(f"SELECT COUNT(*) AS count FROM {prepared_relation}")
        if int(cursor.fetchone()["count"]) == 0:
            cursor.close()
            raise RuntimeError(
                "Analysis data is not prepared. Run: "
                "python -m backend.prepare_analysis_data"
            )

        cursor.execute(sql, parameters)
        rows = cursor.fetchall()
        cursor.execute(
            """
            SELECT COUNT(DISTINCT scope.work_id) AS work_count
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              AND (%s IS NULL OR work.publication_year BETWEEN %s AND %s)
            """,
            [root_artifact_id, from_year, from_year, to_year],
        )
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
            "metric": "distinct_work_count",
            "chartType": "bar",
            "fixedPredicates": [],
            "linkedDimension": "publication_year",
            "linkedSelection": selection,
            "sort": "value_desc",
            "limit": plan.limit,
            "fieldConvention": (
                "single_primary_field" if tool_id == "research_fields" else None
            ),
            "populationConvention": (
                "fsu_affiliation_on_each_work"
                if tool_id == "author_productivity"
                else "works_with_a_primary_field"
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
        category_keys = [str(row["category_key"]) for row in rows]
        replace_child_lineage(
            cursor,
            child_id,
            root_artifact_id,
            tool_id,
            from_year,
            to_year,
            category_keys,
        )
        connection.commit()
        cursor.close()

    scope_label = (
        f"{from_year}-{to_year}" if from_year is not None else "full Root Scope"
    )
    return {
        "artifactId": child_id,
        "nodeId": node_id,
        "parentArtifactId": root_artifact_id,
        "title": metadata["title"],
        "description": f"{metadata['description']} Scope: {scope_label}.",
        "sourceLabel": "Deterministic MySQL tool",
        "data": [
            {
                "key": str(row["category_key"]),
                "label": row["label"],
                "value": int(row["value"]),
            }
            for row in rows
        ],
        "plan": child_plan,
        "linkedSelection": selection,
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

    from_year, to_year = selection_bounds(selection)
    root_plan = root["plan_json"]
    if isinstance(root_plan, str):
        root_plan = json.loads(root_plan)
    validate_root_selection(root_plan, from_year, to_year)

    resolved_request = resolve_child_request(prompt)
    tool_id = resolved_request.tool_id
    limit = resolved_request.limit
    executions = list(resolved_request.executions)

    for revision_index in range(MAX_EVALUATION_REVISIONS + 1):
        executor_executions = authorize_child_execution(tool_id, limit)
        executions.extend(executor_executions)
        preview_plan = ChildAnalysisPlan(
            tool_id=tool_id,
            root_artifact_id=root_artifact_id,
            from_year=from_year,
            to_year=to_year,
            limit=limit,
        )
        preview_sql, preview_parameters = build_child_analysis_query(preview_plan)
        with connect(read_database_config()) as connection:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(preview_sql, preview_parameters)
            preview_rows = cursor.fetchall()
            cursor.close()
        values = [int(row["value"]) for row in preview_rows]
        evaluation = evaluate_creation(
            prompt=prompt,
            request_kind="child",
            intent=resolved_request.intent,
            plan=child_plan_payload(tool_id, limit),
            execution_command=executor_executions[-1].output,
            result_summary={
                "rowCount": len(preview_rows),
                "resultColumns": ["category_key", "label", "value"],
                "metric": "distinct_work_count",
                "sort": "value_desc",
                "highestValue": max(values) if values else None,
                "lowestDisplayedValue": min(values) if values else None,
                "selection": selection,
            },
            adaptation=resolved_request.adaptation,
            revision_available=revision_index < MAX_EVALUATION_REVISIONS,
        )
        executions.extend(evaluation.executions)
        if evaluation.verdict == "pass":
            break
        if evaluation.verdict == "fail" or not evaluation.revision_instruction:
            raise evaluation_error(evaluation)
        tool_id, limit, planner_executions = revise_child_plan(
            prompt,
            resolved_request.intent,
            evaluation.revision_instruction,
        )
        executions.extend(planner_executions)
    else:
        raise RuntimeError("The bounded Child revision loop did not finish")

    return create_child_analysis(
        root_artifact_id,
        tool_id,
        selection,
        limit=limit,
        executions=executions,
        adaptation_notice=resolved_request.adaptation,
    )


def filter_child_analyses(
    root_artifact_id: str,
    selection: Dict[str, Any],
) -> Dict[str, Any]:
    from_year, to_year = selection_bounds(selection, required=True)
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
        validate_root_selection(root_plan, from_year, to_year)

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
        cursor.execute(
            """
            SELECT COUNT(DISTINCT scope.work_id) AS work_count
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              AND work.publication_year BETWEEN %s AND %s
            """,
            [root_artifact_id, from_year, to_year],
        )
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
            limit = int(stored_plan.get("limit", 10))
            query_plan = ChildAnalysisPlan(
                tool_id=tool_id,
                root_artifact_id=root_artifact_id,
                from_year=from_year,
                to_year=to_year,
                limit=limit,
            )
            sql, parameters = build_child_analysis_query(query_plan)
            cursor.execute(sql, parameters)
            rows = cursor.fetchall()

            updated_plan = replace_linked_selection(stored_plan, selection)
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
                [str(row["category_key"]) for row in rows],
            )
            updates.append(
                {
                    "artifactId": child["id"],
                    "nodeId": child["node_id"],
                    "title": metadata["title"],
                    "description": (
                        f"{metadata['description']} "
                        f"Scope: {from_year}-{to_year}."
                    ),
                    "sourceLabel": "Deterministic MySQL tool",
                    "data": [
                        {
                            "key": str(row["category_key"]),
                            "label": row["label"],
                            "value": int(row["value"]),
                        }
                        for row in rows
                    ],
                    "plan": updated_plan,
                    "linkedSelection": selection,
                    "diagnostics": {
                        "validation": "passed",
                        "rootScopeCount": root_scope_count,
                        "effectiveScopeCount": effective_scope_count,
                        "sql": compact_sql(sql),
                        "parameters": parameters,
                        "modelCalls": 0,
                    },
                }
            )

        connection.commit()
        cursor.close()

    return {
        "selection": selection,
        "children": updates,
        "diagnostics": {
            "childCount": len(updates),
            "analysisQueryCount": len(updates),
            "elapsedMs": round((perf_counter() - started_at) * 1000, 2),
            "modelCalls": 0,
        },
    }
