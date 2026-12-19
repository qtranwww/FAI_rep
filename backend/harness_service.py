from typing import Any, Dict, Optional

from .agent_runtime import run_harness
from .db import read_database_config
from .harness_engine import public_run, start_run
from .harness_store import record_event


def _run_and_result(run_id: str) -> Dict[str, Any]:
    execution = run_harness(
        run_id, database_password=read_database_config().password
    )
    record_event(run_id, "opencode", "orchestrator_session", True, execution.trace())
    state = public_run(run_id, include_events=True)
    if state["status"] == "finalized" and state["artifact"]:
        artifact = dict(state["artifact"])
        delegation_count = sum(
            1 for tool in execution.tool_calls
            if tool == "subagent" or "subagent" in tool or tool == "task"
        )
        artifact["diagnostics"] = {
            **artifact.get("diagnostics", {}),
            "orchestrator": execution.trace(),
            "harnessTrace": state["events"],
            "harnessElapsedMs": execution.elapsed_ms,
            "toolCallCount": len(execution.tool_calls),
            "agentDelegations": delegation_count,
        }
        return artifact
    evaluation = state.get("evaluation") or {}
    issues = evaluation.get("issues") or []
    reason = "; ".join(issues) or (state.get("error") or {}).get("message")
    raise ValueError(reason or f"Analysis run stopped at {state['status']}")


def create_harness_root(prompt: str) -> Dict[str, Any]:
    return _run_and_result(start_run("root", prompt))


def create_harness_child(
    root_artifact_id: str,
    prompt: str,
    selection: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    return _run_and_result(
        start_run(
            "child", prompt,
            root_artifact_id=root_artifact_id,
            selection=selection,
        )
    )
