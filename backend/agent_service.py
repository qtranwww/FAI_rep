from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union

from .agent_runtime import AgentExecution, AgentOutputError, run_agent
from .query_builder import (
    CategoryRootPlan,
    ProportionRootPlan,
    PublicationCountPlan,
    ScatterRootPlan,
)


ROOT_INTENTS = {
    "publication_count_by_year",
    "research_fields",
    "citation_scatter",
    "open_access_breakdown",
}
CHILD_INTENTS = {
    "publication_count_by_year",
    "author_productivity",
    "research_fields",
    "citation_impact",
    "citation_scatter",
    "open_access_breakdown",
}
SUPPORTED_LIMITS = {3, 5, 10, 20}
MAX_OUTPUT_REPAIRS = 1
MAX_EVALUATION_REVISIONS = 1
RootPlan = Union[
    PublicationCountPlan,
    CategoryRootPlan,
    ScatterRootPlan,
    ProportionRootPlan,
]


@dataclass(frozen=True)
class ResolvedRootRequest:
    intent: Dict[str, Any]
    plan: RootPlan
    adaptation: Optional[str]
    executions: List[AgentExecution]


@dataclass(frozen=True)
class ResolvedChildRequest:
    intent: Dict[str, Any]
    tool_id: str
    limit: Optional[int]
    adaptation: Optional[str]
    executions: List[AgentExecution]


@dataclass(frozen=True)
class EvaluationOutcome:
    verdict: str
    issues: List[str]
    revision_instruction: Optional[str]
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
        "limit",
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
    if isinstance(adaptation, str) and adaptation.strip().lower() in {
        "none",
        "null",
        "no adaptation",
    }:
        output = {**output, "adaptation": None}

    analysis_kind = output["analysisKind"]
    if request_kind == "root":
        if analysis_kind not in ROOT_INTENTS:
            raise AgentOutputError("Intent is not supported for a Root analysis")
        from_year = output["fromYear"]
        to_year = output["toYear"]
        if not isinstance(from_year, int) or not isinstance(to_year, int):
            raise AgentOutputError("Root intent requires integer year bounds")
        if from_year < 2020 or to_year > 2025 or from_year > to_year:
            raise AgentOutputError("Root year bounds must be inside 2020-2025")
        if analysis_kind in {
            "publication_count_by_year",
            "citation_scatter",
            "open_access_breakdown",
        }:
            if output["limit"] is not None:
                raise AgentOutputError("This Root cannot define a result limit")
        elif output["limit"] not in SUPPORTED_LIMITS:
            raise AgentOutputError("Categorical Root limit is not supported")
    else:
        if analysis_kind not in CHILD_INTENTS:
            raise AgentOutputError("Intent is not supported for a Child analysis")
        if output["fromYear"] is not None or output["toYear"] is not None:
            raise AgentOutputError("Child intent cannot define selection years")
        if analysis_kind in {
            "publication_count_by_year",
            "citation_scatter",
            "open_access_breakdown",
        }:
            if output["limit"] is not None:
                raise AgentOutputError("A scatter Child cannot define a limit")
        elif output["limit"] not in SUPPORTED_LIMITS:
            raise AgentOutputError("Child result limit is not supported")
    return output


def _run_intent(
    request_kind: str,
    prompt: str,
) -> Tuple[Dict[str, Any], List[AgentExecution]]:
    executions: List[AgentExecution] = []
    feedback: Optional[str] = None
    for attempt in range(MAX_OUTPUT_REPAIRS + 1):
        payload: Dict[str, Any] = {
            "requestKind": request_kind,
            "question": prompt,
        }
        if feedback:
            payload["validationFeedback"] = feedback
        execution = run_agent("academic-intent", payload)
        executions.append(execution)
        try:
            return _validate_intent(execution.output, request_kind), executions
        except AgentOutputError as error:
            if attempt >= MAX_OUTPUT_REPAIRS:
                raise
            feedback = str(error)
    raise AgentOutputError("Intent Agent could not produce a valid intent")


def _validate_root_plan(
    output: Dict[str, Any],
    intent: Dict[str, Any],
) -> RootPlan:
    if intent["analysisKind"] == "publication_count_by_year":
        expected = {
            "planType": "root",
            "toolId": "publication_count_by_year",
            "dimension": "publication_year",
            "metric": "distinct_work_count",
            "chartType": "line",
            "fromYear": intent["fromYear"],
            "toYear": intent["toYear"],
            "limit": None,
        }
    elif intent["analysisKind"] == "research_fields":
        expected = {
            "planType": "root",
            "toolId": "research_fields",
            "dimension": "research_field",
            "metric": "distinct_work_count",
            "chartType": "bar",
            "fromYear": intent["fromYear"],
            "toYear": intent["toYear"],
            "limit": intent["limit"],
        }
    elif intent["analysisKind"] == "citation_scatter":
        expected = {
            "planType": "root",
            "toolId": "citation_scatter",
            "xDimension": "publication_year",
            "yDimension": "cited_by_count",
            "grain": "work",
            "chartType": "scatter",
            "fromYear": intent["fromYear"],
            "toYear": intent["toYear"],
            "limit": None,
        }
    else:
        expected = {
            "planType": "root",
            "toolId": "open_access_breakdown",
            "dimension": "open_access_status",
            "metric": "distinct_work_count",
            "chartType": "donut",
            "fromYear": intent["fromYear"],
            "toYear": intent["toYear"],
            "limit": None,
        }
    if output != expected:
        raise AgentOutputError("Planner Agent returned an invalid Root plan")
    if output["toolId"] == "research_fields":
        return CategoryRootPlan(
            from_year=int(output["fromYear"]),
            to_year=int(output["toYear"]),
            limit=int(output["limit"]),
        )
    if output["toolId"] == "citation_scatter":
        return ScatterRootPlan(
            from_year=int(output["fromYear"]),
            to_year=int(output["toYear"]),
        )
    if output["toolId"] == "open_access_breakdown":
        return ProportionRootPlan(
            from_year=int(output["fromYear"]),
            to_year=int(output["toYear"]),
        )
    return PublicationCountPlan(
        from_year=int(output["fromYear"]),
        to_year=int(output["toYear"]),
    )


def _validate_child_plan(
    output: Dict[str, Any],
    intent: Dict[str, Any],
) -> Tuple[str, Optional[int]]:
    chart_type = (
        "line"
        if intent["analysisKind"] == "publication_count_by_year"
        else "scatter"
        if intent["analysisKind"] == "citation_scatter"
        else "donut"
        if intent["analysisKind"] == "open_access_breakdown"
        else "bar"
    )
    expected = {
        "planType": "child",
        "toolId": intent["analysisKind"],
        "chartType": chart_type,
        "limit": intent["limit"],
    }
    if output != expected:
        raise AgentOutputError("Planner Agent returned an invalid Child plan")
    limit = output["limit"]
    return str(output["toolId"]), int(limit) if limit is not None else None


def root_plan_payload(plan: RootPlan) -> Dict[str, Any]:
    if isinstance(plan, CategoryRootPlan):
        return {
            "planType": "root",
            "toolId": plan.tool_id,
            "dimension": plan.dimension,
            "metric": plan.metric,
            "chartType": "bar",
            "fromYear": plan.from_year,
            "toYear": plan.to_year,
            "limit": plan.limit,
        }
    if isinstance(plan, ScatterRootPlan):
        return {
            "planType": "root",
            "toolId": plan.tool_id,
            "xDimension": plan.x_dimension,
            "yDimension": plan.y_dimension,
            "grain": plan.grain,
            "chartType": "scatter",
            "fromYear": plan.from_year,
            "toYear": plan.to_year,
            "limit": None,
        }
    if isinstance(plan, ProportionRootPlan):
        return {
            "planType": "root",
            "toolId": plan.tool_id,
            "dimension": plan.dimension,
            "metric": plan.metric,
            "chartType": "donut",
            "fromYear": plan.from_year,
            "toYear": plan.to_year,
            "limit": None,
        }
    return {
        "planType": "root",
        "toolId": "publication_count_by_year",
        "dimension": plan.dimension,
        "metric": plan.metric,
        "chartType": "line",
        "fromYear": plan.from_year,
        "toYear": plan.to_year,
        "limit": None,
    }


def child_plan_payload(tool_id: str, limit: Optional[int]) -> Dict[str, Any]:
    return {
        "planType": "child",
        "toolId": tool_id,
        "chartType": (
            "line"
            if tool_id == "publication_count_by_year"
            else "scatter"
            if tool_id == "citation_scatter"
            else "donut"
            if tool_id == "open_access_breakdown"
            else "bar"
        ),
        "limit": limit,
    }


def _run_root_planner(
    prompt: str,
    intent: Dict[str, Any],
    feedback: Optional[str] = None,
) -> Tuple[RootPlan, List[AgentExecution]]:
    executions: List[AgentExecution] = []
    repair_feedback = feedback
    for attempt in range(MAX_OUTPUT_REPAIRS + 1):
        payload: Dict[str, Any] = {
            "requestKind": "root",
            "originalQuestion": prompt,
            "validatedIntent": intent,
        }
        if repair_feedback:
            payload["validationFeedback"] = repair_feedback
        execution = run_agent("academic-planner", payload)
        executions.append(execution)
        try:
            return _validate_root_plan(execution.output, intent), executions
        except AgentOutputError as error:
            if attempt >= MAX_OUTPUT_REPAIRS:
                raise
            repair_feedback = str(error)
    raise AgentOutputError("Planner Agent could not produce a valid Root plan")


def _run_child_planner(
    prompt: str,
    intent: Dict[str, Any],
    feedback: Optional[str] = None,
) -> Tuple[str, Optional[int], List[AgentExecution]]:
    executions: List[AgentExecution] = []
    repair_feedback = feedback
    for attempt in range(MAX_OUTPUT_REPAIRS + 1):
        payload: Dict[str, Any] = {
            "requestKind": "child",
            "originalQuestion": prompt,
            "validatedIntent": intent,
        }
        if repair_feedback:
            payload["validationFeedback"] = repair_feedback
        execution = run_agent("academic-planner", payload)
        executions.append(execution)
        try:
            tool_id, limit = _validate_child_plan(execution.output, intent)
            return tool_id, limit, executions
        except AgentOutputError as error:
            if attempt >= MAX_OUTPUT_REPAIRS:
                raise
            repair_feedback = str(error)
    raise AgentOutputError("Planner Agent could not produce a valid Child plan")


def resolve_root_request(prompt: str) -> ResolvedRootRequest:
    intent, intent_executions = _run_intent("root", prompt)
    plan, planner_executions = _run_root_planner(prompt, intent)
    return ResolvedRootRequest(
        intent=intent,
        plan=plan,
        adaptation=intent["adaptation"],
        executions=[*intent_executions, *planner_executions],
    )


def resolve_child_request(prompt: str) -> ResolvedChildRequest:
    intent, intent_executions = _run_intent("child", prompt)
    tool_id, limit, planner_executions = _run_child_planner(prompt, intent)
    return ResolvedChildRequest(
        intent=intent,
        tool_id=tool_id,
        limit=limit,
        adaptation=intent["adaptation"],
        executions=[*intent_executions, *planner_executions],
    )


def revise_root_plan(
    prompt: str,
    intent: Dict[str, Any],
    feedback: str,
) -> Tuple[RootPlan, List[AgentExecution]]:
    return _run_root_planner(prompt, intent, feedback)


def revise_child_plan(
    prompt: str,
    intent: Dict[str, Any],
    feedback: str,
) -> Tuple[str, Optional[int], List[AgentExecution]]:
    return _run_child_planner(prompt, intent, feedback)


def _validate_root_execution(
    output: Dict[str, Any],
    plan: RootPlan,
) -> None:
    if isinstance(plan, CategoryRootPlan):
        expected = {
            "executionTool": "research_fields",
            "parameters": {
                "fromYear": plan.from_year,
                "toYear": plan.to_year,
                "limit": plan.limit,
            },
        }
    elif isinstance(plan, ScatterRootPlan):
        expected = {
            "executionTool": "citation_scatter",
            "parameters": {
                "fromYear": plan.from_year,
                "toYear": plan.to_year,
            },
        }
    elif isinstance(plan, ProportionRootPlan):
        expected = {
            "executionTool": "open_access_breakdown",
            "parameters": {
                "fromYear": plan.from_year,
                "toYear": plan.to_year,
            },
        }
    else:
        expected = {
            "executionTool": "publication_count_by_year",
            "parameters": {
                "fromYear": plan.from_year,
                "toYear": plan.to_year,
            },
        }
    if output != expected:
        raise AgentOutputError("Executor Agent returned an invalid Root command")


def _validate_child_execution(
    output: Dict[str, Any],
    tool_id: str,
    limit: Optional[int],
) -> None:
    expected = {
        "executionTool": tool_id,
        "parameters": {} if limit is None else {"limit": limit},
    }
    if output != expected:
        raise AgentOutputError("Executor Agent returned an invalid Child command")


def authorize_root_execution(
    plan: RootPlan,
) -> List[AgentExecution]:
    executions: List[AgentExecution] = []
    feedback: Optional[str] = None
    for attempt in range(MAX_OUTPUT_REPAIRS + 1):
        payload: Dict[str, Any] = {
            "requestKind": "root",
            "validatedPlan": root_plan_payload(plan),
        }
        if feedback:
            payload["validationFeedback"] = feedback
        execution = run_agent("academic-executor", payload)
        executions.append(execution)
        try:
            _validate_root_execution(execution.output, plan)
            return executions
        except AgentOutputError as error:
            if attempt >= MAX_OUTPUT_REPAIRS:
                raise
            feedback = str(error)
    raise AgentOutputError("Executor Agent could not authorize the Root plan")


def authorize_child_execution(
    tool_id: str,
    limit: Optional[int],
) -> List[AgentExecution]:
    executions: List[AgentExecution] = []
    feedback: Optional[str] = None
    for attempt in range(MAX_OUTPUT_REPAIRS + 1):
        payload: Dict[str, Any] = {
            "requestKind": "child",
            "validatedPlan": child_plan_payload(tool_id, limit),
        }
        if feedback:
            payload["validationFeedback"] = feedback
        execution = run_agent("academic-executor", payload)
        executions.append(execution)
        try:
            _validate_child_execution(execution.output, tool_id, limit)
            return executions
        except AgentOutputError as error:
            if attempt >= MAX_OUTPUT_REPAIRS:
                raise
            feedback = str(error)
    raise AgentOutputError("Executor Agent could not authorize the Child plan")


def _validate_evaluation(output: Dict[str, Any]) -> Tuple[str, List[str], Optional[str]]:
    if set(output) != {"verdict", "issues", "revisionInstruction"}:
        raise AgentOutputError("Evaluator Agent returned an invalid schema")
    verdict = output["verdict"]
    issues = output["issues"]
    revision_instruction = output["revisionInstruction"]
    if verdict not in {"pass", "revise", "fail"}:
        raise AgentOutputError("Evaluator Agent returned an invalid verdict")
    if issues is None and verdict == "pass":
        issues = []
    elif isinstance(issues, str):
        stripped_issue = issues.strip()
        if verdict == "pass" and stripped_issue.lower() in {
            "",
            "none",
            "no issues",
            "null",
        }:
            issues = []
        elif stripped_issue:
            issues = [stripped_issue]
    if not isinstance(issues, list) or not all(
        isinstance(issue, str) and issue.strip() for issue in issues
    ):
        raise AgentOutputError("Evaluator issues must be an array of text")
    if revision_instruction is not None and not isinstance(
        revision_instruction, str
    ):
        raise AgentOutputError("Evaluator revisionInstruction must be text or null")
    if verdict == "pass" and (issues or revision_instruction is not None):
        raise AgentOutputError("A passing evaluation cannot contain issues")
    if verdict == "revise" and (
        not issues
        or not isinstance(revision_instruction, str)
        or not revision_instruction.strip()
    ):
        raise AgentOutputError("A revision requires issues and an instruction")
    if verdict == "fail" and (not issues or revision_instruction is not None):
        raise AgentOutputError("A failed evaluation requires issues only")
    return verdict, issues, revision_instruction


def evaluate_creation(
    *,
    prompt: str,
    request_kind: str,
    intent: Dict[str, Any],
    plan: Dict[str, Any],
    execution_command: Dict[str, Any],
    result_summary: Dict[str, Any],
    adaptation: Optional[str],
    revision_available: bool,
) -> EvaluationOutcome:
    executions: List[AgentExecution] = []
    feedback: Optional[str] = None
    for attempt in range(MAX_OUTPUT_REPAIRS + 1):
        payload: Dict[str, Any] = {
            "requestKind": request_kind,
            "originalQuestion": prompt,
            "disclosedAdaptation": adaptation,
            "validatedIntent": intent,
            "validatedPlan": plan,
            "executionCommand": execution_command,
            "resultSummary": result_summary,
            "revisionAvailable": revision_available,
        }
        if feedback:
            payload["validationFeedback"] = feedback
        execution = run_agent("academic-evaluator", payload)
        executions.append(execution)
        try:
            verdict, issues, revision_instruction = _validate_evaluation(
                execution.output
            )
            if verdict == "revise" and not revision_available:
                return EvaluationOutcome(
                    verdict="fail",
                    issues=[*issues, "The bounded revision limit was reached"],
                    revision_instruction=None,
                    executions=executions,
                )
            return EvaluationOutcome(
                verdict=verdict,
                issues=issues,
                revision_instruction=revision_instruction,
                executions=executions,
            )
        except AgentOutputError as error:
            if attempt >= MAX_OUTPUT_REPAIRS:
                raise
            feedback = str(error)
    raise AgentOutputError("Evaluator Agent could not validate the artifact")


def evaluation_error(outcome: EvaluationOutcome) -> ValueError:
    detail = "; ".join(outcome.issues) or "The analytical result was rejected"
    return ValueError(f"Evaluation rejected the analysis: {detail}")


def agent_diagnostics(executions: List[AgentExecution]) -> Dict[str, Any]:
    return {
        "modelCalls": len(executions),
        "agentTrace": [execution.trace() for execution in executions],
    }
