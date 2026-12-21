import json
from datetime import datetime
from time import perf_counter, sleep
from typing import Any, Dict, Optional

import mysql.connector

from .analytics_compiler import compile_plan, result_contract
from .canonical_plan import canonical_plan_from_dict
from .canonical_presentation import describe_plan
from .artifact_engine import (
    compatibility_data,
    dataset_context,
    execute_candidate,
    insert_lineage,
    root_context,
    stored_plan,
)
from .db import connect, read_database_config
from .harness_store import (
    CoordinationError,
    claim_execution,
    claim_finalization,
    commit_chart,
    commit_evaluation,
    commit_plan,
    complete_execution,
    complete_finalization,
    create_run,
    fail_execution,
    fail_finalization,
    get_events,
    get_run,
    get_run_summary,
    issue_evidence_ref,
    record_event,
)
from .semantic_catalog import capability_description
from .field_resolver import resolve_operation_values
from .operation_plan import (
    analytical_signature,
    assemble_operations,
    compact_operations,
)


MAX_INVALID_PLANNER_ATTEMPTS = 3
TRANSIENT_MYSQL_ERRNOS = {1205, 1213, 2003, 2006, 2013}


def start_run(
    kind: str,
    question: str,
    *,
    root_artifact_id: Optional[str] = None,
    selection: Optional[Dict[str, Any]] = None,
) -> str:
    context = (
        dataset_context()
        if kind == "root"
        else root_context(str(root_artifact_id), selection)
    )
    return create_run(kind, question, context)


def public_run(run_id: str, *, include_events: bool = False) -> Dict[str, Any]:
    run = get_run(run_id)
    candidate = run["candidate"]
    candidate_summary = None
    if candidate:
        candidate_summary = {
            key: value for key, value in candidate.items()
            if key not in {"rows", "lineage", "sql", "parameters"}
        }
    result = {
        "runId": run["id"], "kind": run["kind"], "status": run["status"],
        "question": run["question"], "context": run["context"],
        "draft": run["draft"], "candidate": candidate_summary,
        "chart": run["chart"], "evaluation": run["evaluation"],
        "artifact": run["artifact"], "error": run["error"],
        "version": run["version"],
    }
    if include_events:
        result["events"] = get_events(run_id)
    return result


def compact_status(run_id: str) -> Dict[str, Any]:
    return get_run_summary(run_id)


def catalog() -> Dict[str, Any]:
    value = capability_description()
    value["analysisShape"] = {
        "planVersion": 2,
        "scope": "Server-owned. Use context.scope exactly.",
        "grain": ["group", "work"],
        "dimensions": {
            "type": "array", "minItems": 1, "maxItems": 3,
            "itemKeys": ["field", "alias", "label_alias", "bin_edges"],
        },
        "measures": {
            "type": "array", "minItems": 1, "maxItems": 4,
            "itemKeys": ["measure", "aggregation", "alias", "denominator_dimensions"],
        },
        "relationships": {"type": "array", "items": "catalog relationship IDs"},
        "predicates": {
            "type": "array", "maxItems": 8,
            "itemKeys": ["field", "operator", "value", "source", "question_evidence"],
            "semantics": (
                "Only independently requested question constraints. Root membership and "
                "linkedSelection are server-owned and must never be copied here."
            ),
        },
        "linkedSelection": (
            "Server-owned mutable visual selection. It is interpreted as current scope but is "
            "not a fixed question predicate and is replaced by deterministic Filtering."
        ),
        "having": {
            "type": "array", "maxItems": 4,
            "itemKeys": ["measure_alias", "operator", "value"],
        },
        "sort": {
            "type": "array", "maxItems": 4,
            "itemKeys": ["field", "direction"],
        },
        "limit": "Optional integer 1-50",
        "derivedPopulation": (
            "Optional single_ranked_fsu_author work population; never use for ordinary Top N ranking"
        ),
        "visualization": {
            "keys": ["chart_type", "encodings", "selection_fields"],
            "encodingChannels": ["x", "y", "color", "key", "label", "value"],
            "note": "Encoding values are result aliases, not catalog field IDs unless identical.",
        },
    }
    return value


def planning_task(run_id: str) -> Dict[str, Any]:
    """Return one compact trusted task packet for the Planner."""
    run = get_run(run_id)
    capabilities = capability_description()
    result = {
        "runId": run["id"],
        "kind": run["kind"],
        "question": run["question"],
        "scope": run["context"]["scope"],
        "linkedSelection": run["context"].get("linkedSelection"),
        "datasetAvailability": run["context"].get("datasetAvailability"),
        "root": run["context"].get("root"),
        "constraintSemantics": {
            "rootMembership": (
                "Immutable server-owned membership; never duplicate its bounds or categories as filters."
            ),
            "linkedSelection": (
                "Mutable server-owned visual selection and authoritative current scope for a selected "
                "Ask. Apply it even when the question does not repeat its year, citation, or category "
                "values. Never copy those values into filters or ask the Planner to remove them; only "
                "deterministic Filtering can replace linkedSelection."
            ),
            "fixedFilters": (
                "Only constraints independently requested by the question or a meaningful resolved "
                "question reference. Every Child filter requires concise question_evidence."
            ),
        },
        "capabilities": {
            "fields": capabilities["fields"],
            "measures": capabilities["measures"],
            "relationships": capabilities["relationships"],
            "operators": capabilities["operators"],
            "chartTypes": capabilities["chartTypes"],
            "specializedOperations": capabilities["specializedOperations"],
            "countEvidenceSemantics": capabilities["countEvidenceSemantics"],
            "blocked": capabilities["blocked"],
        },
    }
    if run["status"] == "evaluation_revise" and run["draft"]:
        current_plan = canonical_plan_from_dict(
            run["draft"],
            trusted_scope_id=run["context"]["scope"].get("artifact_id"),
        )
        candidate = run.get("candidate") or {}
        evaluation = run.get("evaluation") or {}
        result["revision"] = {
            "currentOperations": compact_operations(current_plan),
            "candidateSummary": {
                key: candidate.get(key)
                for key in (
                    "rowCount", "resultFields", "effectiveScopeCount",
                    "contributingWorkCount", "scopeContained", "lineageValidated",
                    "metricReconciliation", "planRef",
                )
            },
            "issues": evaluation.get("issues", []),
            "instruction": evaluation.get("revisionInstruction"),
        }
    return result


def submit_operations(
    run_id: str, operations: Dict[str, Any], actor: str
) -> Dict[str, Any]:
    """Assemble, validate and compiler-check one compact operation batch."""
    started_at = perf_counter()
    run = get_run(run_id)
    if run["status"] not in {"created", "planned", "evaluation_revise", "execution_failed"}:
        raise CoordinationError(
            "Planner stage is not ready",
            actual=run["status"],
            expected=["created", "planned", "evaluation_revise", "execution_failed"],
        )
    invalid_attempts = sum(
        1 for event in get_events(run_id)
        if event["action"] == "submit_operations" and not event["ok"]
    )
    if invalid_attempts >= MAX_INVALID_PLANNER_ATTEMPTS:
        raise ValueError(
            "Planner operation attempt budget exhausted; inspect the last field-specific error"
        )
    try:
        resolved_operations = resolve_operation_values(operations)
        plan = assemble_operations(
            resolved_operations,
            scope=run["context"]["scope"],
            linked_selection=run["context"].get("linkedSelection"),
            run_kind=run["kind"],
        )
        compiled = compile_plan(plan)
        revision_changes: list[str] = []
        if run["status"] == "evaluation_revise" and run["draft"]:
            previous = canonical_plan_from_dict(
                run["draft"],
                trusted_scope_id=run["context"]["scope"].get("artifact_id"),
            )
            before = analytical_signature(previous)
            after = analytical_signature(plan)
            if before == after:
                raise ValueError(
                    "Analytical revision is a no-op; change the operation identified by the evaluator "
                    "or route a chart-only correction to the Visualizer"
                )
            revision_changes = [
                key for key in sorted(set(before) | set(after))
                if before.get(key) != after.get(key)
            ]
    except (TypeError, ValueError) as error:
        record_event(
            run_id, actor, "submit_operations", False,
            {
                "message": str(error),
                "attempt": invalid_attempts + 1,
                "maxAttempts": MAX_INVALID_PLANNER_ATTEMPTS,
                "durationMs": round((perf_counter() - started_at) * 1000, 2),
            },
        )
        raise
    try:
        stored = commit_plan(
            run_id, plan.to_dict(), expected_version=run["version"],
            expected_status=run["status"],
        )
    except CoordinationError as error:
        record_event(
            run_id, actor, "submit_operations_not_ready", False,
            {"message": str(error), **error.detail()},
        )
        raise
    summary = {
        "ok": True,
        "status": "planned",
        "planRef": {"runId": run_id, "version": stored["version"]},
        "resultFields": [field.field_id for field in compiled.fields],
        "chart": {
            "type": plan.visualization.chart_type,
            "encodings": compiled.encodings,
        },
        **({"revisionChanges": revision_changes} if revision_changes else {}),
    }
    record_event(
        run_id, actor, "submit_operations", True,
        {
            "resultFields": summary["resultFields"],
            "chartType": plan.visualization.chart_type,
            "revisionChanges": revision_changes,
            "durationMs": round((perf_counter() - started_at) * 1000, 2),
        },
    )
    return summary


def save_draft(run_id: str, plan_payload: Dict[str, Any], actor: str) -> Dict[str, Any]:
    run = get_run(run_id)
    if run["status"] not in {"created", "planned", "evaluation_revise", "execution_failed"}:
        raise CoordinationError(
            "Planner stage is not ready",
            actual=run["status"],
            expected=["created", "planned", "evaluation_revise", "execution_failed"],
        )
    payload = dict(plan_payload)
    payload["scope"] = run["context"]["scope"]
    payload["linkedSelection"] = run["context"].get("linkedSelection")
    try:
        plan = canonical_plan_from_dict(
            payload,
            trusted_scope_id=(
                run["context"]["scope"].get("artifact_id")
                if run["kind"] == "child" else None
            ),
        )
    except ValueError as error:
        record_event(run_id, actor, "save_draft", False, {"message": str(error)})
        raise
    commit_plan(
        run_id, plan.to_dict(), expected_version=run["version"],
        expected_status=run["status"],
    )
    record_event(run_id, actor, "save_draft", True, {"planVersion": 2})
    return {"ok": True, "status": "planned", "plan": plan.to_dict()}


def validate_draft(run_id: str, actor: str) -> Dict[str, Any]:
    run = get_run(run_id)
    if not run["draft"]:
        raise ValueError("No draft analysis exists")
    try:
        plan = canonical_plan_from_dict(
            run["draft"],
            trusted_scope_id=run["context"]["scope"].get("artifact_id"),
        )
        compiled = compile_plan(plan)
    except ValueError as error:
        record_event(run_id, actor, "validate_draft", False, {"message": str(error)})
        raise
    result = {
        "ok": True,
        "resultFields": [
            {"id": field.field_id, "type": field.value_type, "role": field.role}
            for field in compiled.fields
        ],
        "chart": {
            "type": plan.visualization.chart_type,
            "encodings": compiled.encodings,
        },
    }
    record_event(run_id, actor, "validate_draft", True, result)
    return result


def execute_draft(run_id: str, actor: str) -> Dict[str, Any]:
    started_at = perf_counter()
    try:
        run = claim_execution(run_id)
    except CoordinationError as error:
        record_event(
            run_id, actor, "execute_draft", False,
            {"message": str(error), **error.detail()},
        )
        raise
    token = run["claimToken"]
    plan = canonical_plan_from_dict(
        run["draft"], trusted_scope_id=run["context"]["scope"].get("artifact_id")
    )
    root_count = None
    if run["kind"] == "child":
        root_count = int(run["context"]["datasetAvailability"]["work_count"])
    try:
        for attempt in range(3):
            try:
                evidence = execute_candidate(plan, root_count)
                break
            except mysql.connector.Error as error:
                if error.errno not in TRANSIENT_MYSQL_ERRNOS or attempt == 2:
                    raise
                sleep(0.5 * (2 ** attempt))
    except Exception as error:
        fail_execution(run_id, token, str(error))
        record_event(
            run_id, actor, "execute_draft", False,
            {
                "message": str(error),
                "durationMs": round((perf_counter() - started_at) * 1000, 2),
            },
        )
        raise
    candidate = {
        "rows": evidence["_rows"],
        "lineage": evidence["_lineage"],
        "rowCount": evidence["rowCount"],
        "resultFields": evidence["resultFields"],
        "effectiveScopeCount": evidence["effectiveScopeCount"],
        "rootScopeCount": evidence["rootScopeCount"],
        "contributingWorkCount": evidence["contributingWorkCount"],
        "scopeContained": evidence["scopeContained"],
        "lineageValidated": evidence["lineageValidated"],
        "metricReconciliation": evidence.get("metricReconciliation"),
        "sql": evidence["sql"],
        "parameters": evidence["parameters"],
        "elapsedMs": evidence["elapsedMs"],
        "planRef": {
            "runId": run_id, "planGeneration": run["plan_generation"]
        },
    }
    chart_review_needed = len(plan.dimensions) > 2 or len(plan.measures) > 1
    candidate["chartReviewNeeded"] = chart_review_needed
    chart = {
            "chartType": plan.visualization.chart_type,
            "encodings": plan.visualization.encodings,
            "selectionFields": list(plan.visualization.selection_fields),
        }
    stored = complete_execution(
        run_id, token, run["plan_generation"], candidate, chart
    )
    candidate = stored["candidate"]
    summary = {
        key: candidate[key]
        for key in (
            "rowCount", "resultFields", "effectiveScopeCount",
            "contributingWorkCount", "scopeContained", "lineageValidated",
            "metricReconciliation", "elapsedMs",
        )
    }
    summary["sampleRows"] = candidate["rows"][:12]
    summary["planRef"] = candidate["planRef"]
    summary["chartReviewNeeded"] = chart_review_needed
    summary["candidateId"] = stored["candidate_id"]
    record_event(run_id, actor, "execute_draft", True, summary)
    return {"ok": True, **summary}


def inspect_candidate(run_id: str, actor: str) -> Dict[str, Any]:
    run = get_run(run_id)
    if run["status"] not in {"executed", "visualized", "evaluation_revise"}:
        error = CoordinationError(
            "Only an executed candidate can be inspected",
            actual=run["status"], expected=["executed", "visualized"],
        )
        record_event(
            run_id, actor, "inspect_candidate", False,
            {"message": str(error), **error.detail()},
        )
        raise error
    candidate = run["candidate"]
    if not candidate:
        raise ValueError("No executed candidate exists")
    evidence_ref = issue_evidence_ref(run_id, actor)
    result = {
        "question": run["question"], "draft": run["draft"],
        "chart": run["chart"],
        **evidence_ref,
        "evidence": {
            key: value for key, value in candidate.items()
            if key not in {"rows", "lineage", "sql", "parameters"}
        },
        "sampleRows": candidate["rows"][:20],
    }
    record_event(
        run_id, actor, "inspect_candidate", True,
        {"rowCount": candidate["rowCount"], **evidence_ref},
    )
    return result


def set_chart(
    run_id: str,
    chart_type: str,
    encodings: Dict[str, str],
    selection_fields: list[str],
    actor: str,
    evidence_ref: str,
) -> Dict[str, Any]:
    run = get_run(run_id)
    if run["status"] not in {"executed", "visualized", "evaluation_revise"}:
        raise CoordinationError(
            "Chart configuration is not ready",
            actual=run["status"], expected=["executed", "visualized", "evaluation_revise"],
        )
    if not run["candidate"]:
        raise ValueError("Execute the analysis before configuring its chart")
    payload = dict(run["draft"])
    payload["visualization"] = {
        "chart_type": chart_type,
        "encodings": encodings,
        "selection_fields": selection_fields,
    }
    plan = canonical_plan_from_dict(
        payload, trusted_scope_id=run["context"]["scope"].get("artifact_id")
    )
    compile_plan(plan)
    chart = {
        "chartType": chart_type, "encodings": encodings,
        "selectionFields": selection_fields,
    }
    revision = commit_chart(run_id, evidence_ref, plan.to_dict(), chart)
    record_event(
        run_id, actor, "set_chart", True,
        {**chart, **revision, "evidenceRef": evidence_ref},
    )
    return {"ok": True, "chart": chart, **revision}


def submit_evaluation(
    run_id: str,
    decision: str,
    issues: list[str],
    revision_instruction: Optional[str],
    actor: str,
    evidence_ref: str,
    revision_kind: Optional[str] = None,
) -> Dict[str, Any]:
    started_at = perf_counter()
    if decision not in {"accept", "revise", "reject"}:
        raise ValueError("Decision must be accept, revise, or reject")
    if any(not isinstance(issue, str) or not issue.strip() for issue in issues):
        raise ValueError("Evaluation issues must be text")
    if not isinstance(evidence_ref, str) or not evidence_ref:
        raise ValueError("Evaluation requires a candidate evidence reference")
    if revision_kind not in {None, "analysis", "chart"}:
        raise ValueError("Revision kind must be analysis or chart")
    run = get_run(run_id)
    if not run["candidate"]:
        raise CoordinationError(
            "No candidate exists to evaluate",
            actual=run["status"], expected=["executed", "visualized"],
        )
    if run["status"] not in {"executed", "visualized"}:
        raise CoordinationError(
            "Only an executed candidate can be evaluated",
            actual=run["status"], expected=["executed", "visualized"],
        )
    reconciliation = run["candidate"].get("metricReconciliation") or {}
    if decision == "accept" and reconciliation.get("status") == "mismatch":
        raise ValueError(
            "Cannot accept a candidate whose per-mark distinct-work counts disagree with lineage"
        )
    if decision == "revise":
        revision_count = sum(
            1 for event in get_events(run_id)
            if event["action"] == "submit_evaluation"
            and event["detail"].get("decision") == "revise"
        )
        if revision_count >= 1:
            decision = "reject"
            issues = [*issues, "The bounded revision limit was reached"]
            revision_instruction = None
    if decision == "accept" and issues:
        raise ValueError("An accepted candidate cannot have issues")
    if decision == "revise" and not revision_instruction:
        raise ValueError("Revision requires a targeted instruction")
    if decision == "revise" and revision_kind is None:
        raise ValueError("Revision requires an analysis or chart kind")
    evaluation = {
        "decision": decision, "issues": issues,
        "revisionInstruction": revision_instruction,
        "revisionKind": revision_kind if decision == "revise" else None,
    }
    try:
        evaluation = commit_evaluation(run_id, evidence_ref, evaluation)
    except CoordinationError as error:
        record_event(
            run_id, actor, "submit_evaluation", False,
            {"message": str(error), "evidenceRef": evidence_ref, **error.detail()},
        )
        raise
    record_event(
        run_id, actor, "submit_evaluation", True,
        {**evaluation, "durationMs": round((perf_counter() - started_at) * 1000, 2)},
    )
    return {"ok": True, **evaluation}


def finalize_run(run_id: str, actor: str) -> Dict[str, Any]:
    started_at = perf_counter()
    claim = claim_finalization(run_id)
    if claim["reused"]:
        return {
            "ok": True, "status": "finalized",
            "artifactId": claim["artifact"]["artifactId"], "reused": True,
        }
    token = claim["token"]
    try:
        run = get_run(run_id)
        plan = canonical_plan_from_dict(
            run["draft"], trusted_scope_id=run["context"]["scope"].get("artifact_id")
        )
        candidate = run["candidate"]
        rows = candidate["rows"]
        if not rows:
            raise ValueError("The accepted analysis returned no rows")
        compiled = compile_plan(plan)
        events = get_events(run_id)
        revision_events = [
            event for event in events
            if event["action"] == "submit_operations"
            and event["ok"]
            and event["detail"].get("revisionChanges")
        ]
        artifact_id = token
        parent_id = run["context"]["scope"].get("artifact_id")
        kind = run["kind"]
        intent = {"source": "tool-driven-agent-harness", "question": run["question"]}
        stored = stored_plan(plan, run["question"], intent, rows)
        provenance = None
        persistence_started_at = perf_counter()
        with connect(read_database_config()) as connection:
            cursor = connection.cursor(dictionary=True)
            if kind == "root":
                node_id = "BM1"
            else:
                cursor.execute(
                    "SELECT COUNT(*) AS count FROM analysis_artifacts WHERE parent_id = %s",
                    [parent_id],
                )
                node_id = f"BM{int(cursor.fetchone()['count']) + 2}"
            cursor.execute(
                "INSERT INTO analysis_artifacts "
                "(id, node_id, kind, parent_id, tool_id, plan_json, created_at) "
                "VALUES (%s, %s, %s, %s, NULL, %s, %s)",
                [artifact_id, node_id, kind, parent_id, json.dumps(stored), datetime.now()],
            )
            contributing_count = insert_lineage(
                cursor, artifact_id, [tuple(item) for item in candidate["lineage"]]
            )
            if contributing_count == 0:
                raise ValueError("The accepted analysis has no contributing works")
            if kind == "root":
                cursor.execute(
                    "SELECT provider, institution_id, institution_ror, requested_from_year, "
                    "requested_to_year, completed_at, imported_work_count, source_filter "
                    "FROM snapshot_imports WHERE status = 'completed' "
                    "ORDER BY completed_at DESC, id DESC LIMIT 1"
                )
                snapshot = cursor.fetchone()
                if snapshot:
                    completed = snapshot["completed_at"]
                    provenance = {
                        "provider": snapshot["provider"],
                        "institutionId": snapshot["institution_id"],
                        "institutionRor": snapshot["institution_ror"],
                        "fromYear": snapshot["requested_from_year"],
                        "toYear": snapshot["requested_to_year"],
                        "completedAt": completed.isoformat() if completed else None,
                        "importedWorkCount": snapshot["imported_work_count"],
                        "sourceFilter": snapshot["source_filter"],
                    }
            connection.commit()
            cursor.close()
    except Exception as error:
        fail_finalization(run_id, token, str(error))
        record_event(
            run_id, actor, "finalize_run", False,
            {
                "message": str(error),
                "durationMs": round((perf_counter() - started_at) * 1000, 2),
            },
        )
        raise
    presentation = describe_plan(plan, len(rows))
    artifact = {
        "artifactId": artifact_id,
        "title": presentation["title"],
        "description": presentation["description"],
        "sourceLabel": "OpenCode harness / deterministic MySQL",
        "data": compatibility_data(plan, rows),
        "result": result_contract(compiled, rows, plan),
        "plan": stored,
        "diagnostics": {
            "validation": "passed",
            "runId": run_id,
            "rootScopeCount": candidate["rootScopeCount"],
            "effectiveScopeCount": candidate["effectiveScopeCount"],
            "contributingWorkCount": contributing_count,
            "sql": candidate["sql"],
            "parameters": candidate["parameters"],
            "executionElapsedMs": candidate["elapsedMs"],
            "artifactPersistenceMs": round(
                (perf_counter() - persistence_started_at) * 1000, 2
            ),
            "executedPlanRef": candidate.get("planRef"),
            "revisionCount": len(revision_events),
            "revisionChanges": (
                revision_events[-1]["detail"]["revisionChanges"]
                if revision_events else []
            ),
            "harnessTrace": events,
        },
        "adaptationNotice": None,
    }
    if kind == "child":
        artifact.update(
            {
                "nodeId": node_id,
                "parentArtifactId": parent_id,
                "linkedSelection": plan.linked_selection,
            }
        )
    elif provenance is not None:
        artifact["provenance"] = provenance
    complete_finalization(run_id, token, claim["candidateId"], artifact)
    record_event(
        run_id, actor, "finalize_run", True,
        {
            "artifactId": artifact_id,
            "durationMs": round((perf_counter() - started_at) * 1000, 2),
        },
    )
    return {"ok": True, "status": "finalized", "artifactId": artifact_id}
