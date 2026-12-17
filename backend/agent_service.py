from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .agent_runtime import AgentExecution, AgentOutputError, run_agent
from .query_builder import PublicationCountPlan


ROOT_INTENT = "publication_count_by_year"
CHILD_INTENTS = {"author_productivity", "research_fields"}


@dataclass(frozen=True)
class ResolvedRootRequest:
    plan: PublicationCountPlan
    adaptation: Optional[str]
    executions: List[AgentExecution]


@dataclass(frozen=True)
class ResolvedChildRequest:
    tool_id: str
    limit: int
    adaptation: Optional[str]
    executions: List[AgentExecution]


def _validate_intent(
    output: Dict[str, Any],
    request_kind: str,
) -> Dict[str, Any]:
    expected_keys = {
        "status",
        "analysisKind",
        "fromYear",
        "toYear",
        "adaptation",
    }
    if set(output) != expected_keys:
        raise AgentOutputError("Intent Agent returned an invalid schema")
    if output["status"] == "unsupported":
        raise ValueError(
            output["adaptation"]
            or "This question is outside the currently supported analyses"
        )
    if output["status"] != "supported":
        raise AgentOutputError("Intent Agent returned an invalid status")
    adaptation = output["adaptation"]
    if adaptation is not None and not isinstance(adaptation, str):
        raise AgentOutputError("Intent adaptation must be text or null")

    analysis_kind = output["analysisKind"]
    if request_kind == "root":
        if analysis_kind != ROOT_INTENT:
            raise AgentOutputError("Intent is not supported for a Root analysis")
        from_year = output["fromYear"]
        to_year = output["toYear"]
        if not isinstance(from_year, int) or not isinstance(to_year, int):
            raise AgentOutputError("Root intent requires integer year bounds")
        if from_year < 2020 or to_year > 2025 or from_year > to_year:
            raise AgentOutputError("Root year bounds must be inside 2020-2025")
    else:
        if analysis_kind not in CHILD_INTENTS:
            raise AgentOutputError("Intent is not supported for a Child analysis")
        if output["fromYear"] is not None or output["toYear"] is not None:
            raise AgentOutputError("Child intent cannot define selection years")
    return output


def _validate_root_plan(
    output: Dict[str, Any],
    intent: Dict[str, Any],
) -> PublicationCountPlan:
    expected = {
        "planType": "root",
        "dimension": "publication_year",
        "metric": "distinct_work_count",
        "chartType": "line",
        "fromYear": intent["fromYear"],
        "toYear": intent["toYear"],
    }
    if output != expected:
        raise AgentOutputError("Planner Agent returned an invalid Root plan")
    return PublicationCountPlan(
        from_year=int(output["fromYear"]),
        to_year=int(output["toYear"]),
    )


def _validate_child_plan(
    output: Dict[str, Any],
    intent: Dict[str, Any],
) -> tuple[str, int]:
    expected = {
        "planType": "child",
        "toolId": intent["analysisKind"],
        "chartType": "bar",
        "limit": 10,
    }
    if output != expected:
        raise AgentOutputError("Planner Agent returned an invalid Child plan")
    return str(output["toolId"]), int(output["limit"])


def resolve_root_request(prompt: str) -> ResolvedRootRequest:
    intent_execution = run_agent(
        "academic-intent",
        {"requestKind": "root", "question": prompt},
    )
    intent = _validate_intent(intent_execution.output, "root")
    planner_execution = run_agent(
        "academic-planner",
        {"requestKind": "root", "validatedIntent": intent},
    )
    plan = _validate_root_plan(planner_execution.output, intent)
    return ResolvedRootRequest(
        plan=plan,
        adaptation=intent["adaptation"],
        executions=[intent_execution, planner_execution],
    )


def resolve_child_request(prompt: str) -> ResolvedChildRequest:
    intent_execution = run_agent(
        "academic-intent",
        {"requestKind": "child", "question": prompt},
    )
    intent = _validate_intent(intent_execution.output, "child")
    planner_execution = run_agent(
        "academic-planner",
        {"requestKind": "child", "validatedIntent": intent},
    )
    tool_id, limit = _validate_child_plan(planner_execution.output, intent)
    return ResolvedChildRequest(
        tool_id=tool_id,
        limit=limit,
        adaptation=intent["adaptation"],
        executions=[intent_execution, planner_execution],
    )


def agent_diagnostics(executions: List[AgentExecution]) -> Dict[str, Any]:
    return {
        "modelCalls": len(executions),
        "agentTrace": [execution.trace() for execution in executions],
    }
