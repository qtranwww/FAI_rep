from typing import Any, Dict

from .analytics_compiler import compile_plan, result_contract
from .canonical_plan import canonical_plan_from_dict
from .canonical_presentation import describe_plan
from .db import connect, read_database_config


def preview_canonical_analysis(
    root_artifact_id: str,
    plan_payload: Dict[str, Any],
) -> Dict[str, Any]:
    if not isinstance(root_artifact_id, str) or not root_artifact_id:
        raise ValueError("A Root artifact ID is required")
    if not isinstance(plan_payload, dict):
        raise ValueError("A canonical plan object is required")
    scope = plan_payload.get("scope")
    if not isinstance(scope, dict) or scope.get("kind") != "root_membership":
        raise ValueError("Canonical previews must use server-owned Root membership")
    if scope.get("artifact_id") != root_artifact_id:
        raise ValueError("Canonical plan scope does not match the requested Root")

    plan = canonical_plan_from_dict(
        plan_payload,
        trusted_scope_id=root_artifact_id,
    )
    compiled = compile_plan(plan)
    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT kind FROM analysis_artifacts WHERE id = %s",
            [root_artifact_id],
        )
        artifact = cursor.fetchone()
        if artifact is None or artifact["kind"] != "root":
            cursor.close()
            raise ValueError("Canonical previews require an existing Root artifact")
        cursor.execute(compiled.sql, compiled.parameters)
        rows = cursor.fetchall()
        cursor.close()
    return {
        "plan": plan.to_dict(),
        "result": result_contract(compiled, rows),
        "presentation": describe_plan(plan, len(rows)),
        "diagnostics": {
            "validation": "passed",
            "sql": " ".join(compiled.sql.split()),
            "parameters": compiled.parameters,
            "agentDelegations": 0,
            "toolCallCount": 0,
        },
    }
