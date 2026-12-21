"""Deterministic analytics, lineage, artifact and Filtering operations.

This module has no model/runtime dependency. Natural-language work enters through
the OpenCode harness; explicit Filtering reuses stored canonical plans here.
"""

import json
from collections import defaultdict
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Dict, List, Optional

from .analytics_compiler import (
    compile_lineage_query,
    compile_plan,
    compile_scope_count,
    result_contract,
    row_mark_key,
)
from .canonical_plan import (
    CanonicalPlan,
    PlanValidationError,
    canonical_plan_from_dict,
)
from .canonical_presentation import describe_plan
from .db import connect, read_database_config


def reconcile_metric_evidence(
    plan: CanonicalPlan,
    rows: List[Dict[str, Any]],
    lineage: List[tuple[str, str]],
) -> Dict[str, Any]:
    """Reconcile displayed distinct-work metrics with one set-based lineage result."""
    count_measures = [
        measure for measure in plan.measures
        if measure.measure == "work_count" and measure.aggregation == "count_distinct"
    ]
    if not count_measures:
        return {
            "status": "not_applicable",
            "reason": "No COUNT(DISTINCT work_id) result metric is present.",
        }

    memberships: Dict[str, set[str]] = defaultdict(set)
    for mark_key, work_id in lineage:
        memberships[mark_key].add(work_id)

    per_mark: List[Dict[str, Any]] = []
    mismatches: List[Dict[str, Any]] = []
    for row in rows:
        mark_key = row_mark_key(plan, row)
        lineage_count = len(memberships.get(mark_key, set()))
        for measure in count_measures:
            reported = int(row[measure.alias])
            item = {
                "markKey": mark_key,
                "metric": measure.alias,
                "reportedDistinctWorkCount": reported,
                "lineageDistinctWorkCount": lineage_count,
                "matches": reported == lineage_count,
            }
            if len(per_mark) < 50:
                per_mark.append(item)
            if reported != lineage_count and len(mismatches) < 20:
                mismatches.append(item)

    union_count = len({work_id for _, work_id in lineage})
    pair_count = sum(len(work_ids) for work_ids in memberships.values())
    dimension_fields = [dimension.field for dimension in plan.dimensions]
    overlapping = "author" in dimension_fields
    proven_partition = (
        len(dimension_fields) == 1
        and dimension_fields[0] in {
            "publication", "publication_year", "open_access_status", "citation_bin"
        }
        and plan.limit is None
        and not plan.having
    )
    additive_check: Dict[str, Any]
    if overlapping:
        additive_check = {
            "applied": False,
            "reason": (
                "Author groups overlap under coauthorship. The pair count is author-work pairs, "
                "not unique publications."
            ),
        }
    elif proven_partition:
        additive_check = {
            "applied": True,
            "reportedTotal": sum(int(row[count_measures[0].alias]) for row in rows),
            "expectedUnionCount": union_count,
        }
        additive_check["matches"] = (
            additive_check["reportedTotal"] == additive_check["expectedUnionCount"]
        )
        if not additive_check["matches"]:
            mismatches.append({"kind": "partition_total", **additive_check})
    else:
        additive_check = {
            "applied": False,
            "reason": (
                "The displayed groups are not proven mutually exclusive and exhaustive; "
                "ranked, truncated, filtered, or relational groups are not treated as partitions."
            ),
        }

    return {
        "status": "mismatch" if mismatches else "passed",
        "basis": "Result COUNT(DISTINCT work_id) versus set-based candidate lineage",
        "groupSemantics": (
            "overlapping_author_work_groups" if overlapping
            else "proven_partition" if proven_partition
            else "non_partition_or_subset"
        ),
        "effectiveScopeMeaning": "Distinct input works after fixed predicates and linked selection.",
        "contributingUnionMeaning": "Distinct union of represented contributing work IDs.",
        "pairCountMeaning": (
            "Represented author-work pairs; coauthored works can occur once for each author."
            if overlapping else "Represented mark-work memberships."
        ),
        "contributingWorkCount": union_count,
        "representedPairCount": pair_count,
        "perMark": per_mark,
        "mismatches": mismatches,
        "additiveCheck": additive_check,
        "truncated": len(rows) > 50,
    }


def normalize_selection(selection: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if selection is None:
        return None
    if not isinstance(selection, dict) or not selection:
        raise ValueError("Selection must be a non-empty object")
    keys = set(selection)
    if keys == {"categoryKeys"}:
        values = selection["categoryKeys"]
        if (
            not isinstance(values, list) or not 1 <= len(values) <= 50
            or any(not isinstance(value, str) or not value for value in values)
        ):
            raise ValueError("Invalid category selection")
        return {"categoryKeys": list(dict.fromkeys(values))}
    if not keys.issubset({"startYear", "endYear", "minCitations", "maxCitations"}):
        raise ValueError("Selection contains unsupported fields")
    normalized: Dict[str, Any] = {}
    for lower, upper, minimum in (
        ("startYear", "endYear", 2020),
        ("minCitations", "maxCitations", 0),
    ):
        if lower not in keys and upper not in keys:
            continue
        left, right = selection.get(lower), selection.get(upper)
        if (
            isinstance(left, bool) or not isinstance(left, int)
            or isinstance(right, bool) or not isinstance(right, int)
            or left < minimum or left > right
            or (lower == "startYear" and right > 2025)
        ):
            raise ValueError(f"Invalid {lower} selection range")
        normalized.update({lower: left, upper: right})
    if not normalized:
        raise ValueError("Selection has no supported bounds")
    return normalized


def dataset_context() -> Dict[str, Any]:
    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT COUNT(*) AS work_count, MIN(publication_year) AS min_year, "
            "MAX(publication_year) AS max_year, MIN(cited_by_count) AS min_citations, "
            "MAX(cited_by_count) AS max_citations FROM works"
        )
        availability = cursor.fetchone()
        cursor.close()
    return {
        "scope": {"kind": "works", "artifact_id": None},
        "linkedSelection": None,
        "datasetAvailability": availability,
        "datasetProvenance": {
            "population": "FSU publication snapshot imported from OpenAlex",
            "fsuOnly": True,
            "availableYearDomain": [availability.get("min_year"), availability.get("max_year")],
        },
        "root": None,
    }


def root_context(
    root_artifact_id: str, selection: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    normalized = normalize_selection(selection)
    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT kind, plan_json FROM analysis_artifacts WHERE id = %s",
            [root_artifact_id],
        )
        root = cursor.fetchone()
        if root is None or root["kind"] != "root":
            cursor.close()
            raise ValueError("Children can only be created from an existing Root")
        stored = root["plan_json"]
        if isinstance(stored, str):
            stored = json.loads(stored)
        cursor.execute(
            """
            SELECT COUNT(DISTINCT scope.work_id) AS work_count,
                   MIN(work.publication_year) AS min_year,
                   MAX(work.publication_year) AS max_year,
                   MIN(work.cited_by_count) AS min_citations,
                   MAX(work.cited_by_count) AS max_citations
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
            """,
            [root_artifact_id],
        )
        availability = cursor.fetchone()
        cursor.execute(
            "SELECT mark_key, COUNT(DISTINCT work_id) AS work_count "
            "FROM artifact_mark_membership WHERE artifact_id = %s "
            "GROUP BY mark_key ORDER BY mark_key LIMIT 50",
            [root_artifact_id],
        )
        semantic_values = cursor.fetchall()
        cursor.close()
    return {
        "scope": {"kind": "root_membership", "artifact_id": root_artifact_id},
        "linkedSelection": normalized,
        "datasetAvailability": availability,
        "datasetProvenance": {
            "population": "Represented works from an immutable FSU Root artifact",
            "fsuOnly": True,
            "availableYearDomain": [availability.get("min_year"), availability.get("max_year")],
        },
        "root": {
            "artifactId": root_artifact_id,
            "originalQuestion": stored.get("originalQuestion"),
            "resolvedIntent": stored.get("resolvedIntent"),
            "canonicalPlan": stored.get("canonicalPlan"),
            "representedDimensions": stored.get("dimension"),
            "accessibleAttributes": [
                "publication_year", "cited_by_count", "open_access_status",
                "research_field", "author", "authorship.is_fsu_affiliated",
            ],
            "semanticValues": stored.get("representedSemanticValues", semantic_values),
        },
    }


def execute_candidate(
    plan: CanonicalPlan, root_scope_count: Optional[int] = None
) -> Dict[str, Any]:
    started_at = perf_counter()
    compiled = compile_plan(plan)
    lineage_compiled = compile_lineage_query(plan)
    scope_sql, scope_parameters = compile_scope_count(plan)
    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(compiled.sql, compiled.parameters)
        rows = cursor.fetchall()
        cursor.execute(scope_sql, scope_parameters)
        effective_count = int(cursor.fetchone()["work_count"])
        cursor.execute(lineage_compiled.sql, lineage_compiled.parameters)
        raw_lineage = cursor.fetchall()
        cursor.close()
    represented = {
        tuple(row[item.alias] for item in plan.dimensions): row_mark_key(plan, row)
        for row in rows
    }
    represented_mark_keys = set(represented.values())
    lineage = [
        (represented[key], str(item["work_id"]))
        for item in raw_lineage
        if (key := tuple(item[dimension.alias] for dimension in plan.dimensions)) in represented
    ]
    metric_evidence = reconcile_metric_evidence(plan, rows, lineage)
    root_count = effective_count if root_scope_count is None else root_scope_count
    return {
        "resultFields": [
            {"id": field.field_id, "type": field.value_type, "role": field.role}
            for field in compiled.fields
        ],
        "rowCount": len(rows),
        "effectiveScopeCount": effective_count,
        "rootScopeCount": root_count,
        "sql": " ".join(compiled.sql.split()),
        "parameters": compiled.parameters,
        "scopeContained": effective_count <= root_count,
        "lineageValidated": (
            all(key in represented_mark_keys for key, _ in lineage)
            and metric_evidence.get("status") != "mismatch"
        ),
        "contributingWorkCount": len({work_id for _, work_id in lineage}),
        "metricReconciliation": metric_evidence,
        "elapsedMs": round((perf_counter() - started_at) * 1000, 2),
        "_compiled": compiled,
        "_rows": rows,
        "_lineage": lineage,
    }


def compatibility_data(plan: CanonicalPlan, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    encoding = plan.visualization.encodings
    if plan.visualization.chart_type == "line":
        return [
            {
                "year": int(row[encoding["x"]]),
                "publicationCount": None if row[encoding["y"]] is None else float(row[encoding["y"]]),
                **({"series": str(row[encoding["color"]])} if "color" in encoding else {}),
            }
            for row in rows
        ]
    if plan.visualization.chart_type == "scatter":
        return [
            {
                "key": str(row[encoding["key"]]), "label": str(row[encoding["label"]]),
                "publicationYear": int(row[encoding["x"]]),
                "citationCount": float(row[encoding["y"]]),
            }
            for row in rows
        ]
    values = [None if row[encoding["value"]] is None else float(row[encoding["value"]]) for row in rows]
    total = sum(value for value in values if value is not None)
    return [
        {
            "key": str(row[encoding["key"]]), "label": str(row[encoding["label"]]),
            "value": values[index],
            **({"series": str(row[encoding["color"]])} if "color" in encoding else {}),
            **({"percentage": 0 if total == 0 or values[index] is None else values[index] * 100 / total} if plan.visualization.chart_type == "donut" else {}),
        }
        for index, row in enumerate(rows)
    ]


def stored_plan(
    plan: CanonicalPlan, prompt: str, intent: Dict[str, Any], rows: List[Dict[str, Any]]
) -> Dict[str, Any]:
    dimensions = ",".join(item.field for item in plan.dimensions)
    metrics = ",".join(f"{item.aggregation}:{item.measure}" for item in plan.measures)
    return {
        "planVersion": 2, "canonicalPlan": plan.to_dict(),
        "source": "root_scope" if plan.scope.kind == "root_membership" else "works",
        "toolId": None, "dimension": dimensions, "metric": metrics,
        "chartType": plan.visualization.chart_type,
        "fixedPredicates": plan.to_dict()["predicates"],
        "linkedDimension": None, "linkedSelection": plan.linked_selection,
        "sort": plan.to_dict()["sort"], "limit": plan.limit,
        "operations": ["scope", "filter", "join", "group", "aggregate", "having", "sort", "limit"],
        "originalQuestion": prompt, "resolvedIntent": intent,
        "representedSemanticValues": [
            {
                alias: row.get(alias)
                for dimension in plan.dimensions
                for alias in ([dimension.alias, dimension.label_alias] if dimension.label_alias else [dimension.alias])
            }
            for row in rows[:50]
        ],
        "valueTitle": metrics, "valueFormat": ".2f",
    }


def insert_lineage(cursor: Any, artifact_id: str, lineage: List[tuple[str, str]]) -> int:
    for offset in range(0, len(lineage), 1000):
        cursor.executemany(
            "INSERT IGNORE INTO artifact_mark_membership (artifact_id, mark_key, work_id) VALUES (%s, %s, %s)",
            [(artifact_id, key, work_id) for key, work_id in lineage[offset:offset + 1000]],
        )
    cursor.execute(
        "SELECT COUNT(DISTINCT work_id) AS work_count FROM artifact_mark_membership WHERE artifact_id = %s",
        [artifact_id],
    )
    return int(cursor.fetchone()["work_count"])


def delete_child_artifact(artifact_id: str) -> Dict[str, Any]:
    """Remove an active Child while retaining its node ID as a numbering tombstone."""
    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT node_id, kind, plan_json FROM analysis_artifacts WHERE id = %s",
            [artifact_id],
        )
        artifact = cursor.fetchone()
        if artifact is None:
            cursor.close()
            raise ValueError("Unknown analysis artifact")
        if artifact["kind"] != "child":
            cursor.close()
            raise ValueError("Only Child BM artifacts can be deleted")
        stored = artifact["plan_json"]
        if isinstance(stored, str):
            stored = json.loads(stored)
        already_deleted = bool(stored.get("deletedAt"))
        if not already_deleted:
            stored = {
                **stored,
                "deletedAt": datetime.now(timezone.utc).isoformat(),
            }
            cursor.execute(
                "DELETE FROM artifact_mark_membership WHERE artifact_id = %s",
                [artifact_id],
            )
            cursor.execute(
                "UPDATE analysis_artifacts SET plan_json = %s WHERE id = %s",
                [json.dumps(stored), artifact_id],
            )
            connection.commit()
        cursor.close()
    return {
        "artifactId": artifact_id,
        "nodeId": artifact["node_id"],
        "deleted": True,
        "alreadyDeleted": already_deleted,
    }


def filter_children(root_artifact_id: str, selection: Dict[str, Any]) -> Dict[str, Any]:
    started_at = perf_counter()
    context = root_context(root_artifact_id, selection)
    normalized = context["linkedSelection"]
    if normalized is None:
        raise ValueError("Filtering requires an explicit selection")
    updates: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, node_id, plan_json FROM analysis_artifacts "
            "WHERE parent_id = %s ORDER BY created_at, id", [root_artifact_id],
        )
        children = cursor.fetchall()
        for child in children:
            stored = child["plan_json"]
            if isinstance(stored, str):
                stored = json.loads(stored)
            if stored.get("deletedAt"):
                continue
            canonical = stored.get("canonicalPlan")
            if not isinstance(canonical, dict):
                raise ValueError("A Child artifact has no canonical plan")
            try:
                plan = canonical_plan_from_dict(
                    {**canonical, "linkedSelection": normalized},
                    trusted_scope_id=root_artifact_id,
                )
                outcome = execute_candidate(
                    plan, int(context["datasetAvailability"]["work_count"])
                )
            except PlanValidationError as error:
                skipped.append(
                    {
                        "artifactId": child["id"],
                        "nodeId": child["node_id"],
                        "reason": str(error),
                    }
                )
                continue
            if outcome["metricReconciliation"].get("status") == "mismatch":
                raise ValueError(
                    f"Filtering produced mismatched metrics for {child['node_id']}"
                )
            cursor.execute("DELETE FROM artifact_mark_membership WHERE artifact_id = %s", [child["id"]])
            contributing_count = insert_lineage(cursor, child["id"], outcome["_lineage"])
            updated_plan = {**stored, "canonicalPlan": plan.to_dict(), "linkedSelection": normalized}
            cursor.execute(
                "UPDATE analysis_artifacts SET plan_json = %s WHERE id = %s",
                [json.dumps(updated_plan), child["id"]],
            )
            presentation = describe_plan(plan, len(outcome["_rows"]))
            updates.append(
                {
                    "artifactId": child["id"], "nodeId": child["node_id"],
                    "title": presentation["title"], "description": presentation["description"],
                    "sourceLabel": "Deterministic MySQL filtering",
                    "data": compatibility_data(plan, outcome["_rows"]),
                    "result": result_contract(outcome["_compiled"], outcome["_rows"], plan),
                    "plan": updated_plan, "linkedSelection": normalized,
                    "diagnostics": {
                        "validation": "passed", "rootScopeCount": outcome["rootScopeCount"],
                        "effectiveScopeCount": outcome["effectiveScopeCount"],
                        "contributingWorkCount": contributing_count,
                        "metricReconciliation": outcome["metricReconciliation"],
                        "sql": outcome["sql"], "parameters": outcome["parameters"],
                        "agentDelegations": 0, "toolCallCount": 0,
                        "analysisQueryCount": 3,
                    },
                }
            )
        connection.commit()
        cursor.close()
    return {
        "selection": normalized, "children": updates, "skipped": skipped,
        "diagnostics": {
            "childCount": len(updates), "analysisQueryCount": len(updates) * 3,
            "skippedCount": len(skipped),
            "elapsedMs": round((perf_counter() - started_at) * 1000, 2),
            "agentDelegations": 0, "toolCallCount": 0,
        },
        **(
            {
                "message": (
                    "No child analyses to filter; agent delegations: 0; "
                    "harness tool calls: 0."
                )
            }
            if not updates and not skipped else {}
        ),
    }
