import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union

from .agent_runtime import AgentExecution, AgentOutputError, run_agent
from .query_builder import (
    CategoryRootPlan,
    ProportionRootPlan,
    PublicationCountPlan,
    RichRootPlan,
    ScatterRootPlan,
    is_supported_result_limit,
)


ROOT_INTENTS = {
    "publication_count_by_year",
    "research_fields",
    "citation_scatter",
    "open_access_breakdown",
    "author_productivity",
    "author_citation_impact",
    "average_citations_by_field",
    "publication_growth",
    "fsu_collaborators",
    "top_author_publications",
    "citation_impact",
}
CHILD_INTENTS = {
    "publication_count_by_year",
    "author_productivity",
    "author_citation_impact",
    "research_fields",
    "citation_impact",
    "citation_scatter",
    "open_access_breakdown",
    "average_citations_by_field",
    "publication_growth",
    "fsu_collaborators",
    "top_author_publications",
}
MAX_OUTPUT_REPAIRS = 1
MAX_EVALUATION_REVISIONS = 1
RootPlan = Union[
    PublicationCountPlan,
    CategoryRootPlan,
    ScatterRootPlan,
    ProportionRootPlan,
    RichRootPlan,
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
    prompt_from_year: Optional[int]
    prompt_to_year: Optional[int]
    sort_direction: Optional[str]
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
    required_keys = {
        "status",
        "analysisKind",
        "fromYear",
        "toYear",
        "limit",
    }
    if not required_keys.issubset(output):
        raise AgentOutputError("Intent Agent returned an invalid schema")
    output = {
        "status": output["status"],
        "analysisKind": output["analysisKind"],
        "fromYear": output["fromYear"],
        "toYear": output["toYear"],
        "limit": output["limit"],
        "sortDirection": output.get("sortDirection"),
        "adaptation": output.get("adaptation"),
    }
    if output["status"] in {"ok", "success"}:
        output = {**output, "status": "supported"}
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
    if analysis_kind == "top_author_publications":
        # "Top 1" describes the derived author, not a limit or ordering on the
        # resulting work-level scatter points.
        output = {**output, "limit": None, "sortDirection": None}
    if request_kind == "root":
        if analysis_kind not in ROOT_INTENTS:
            raise AgentOutputError("Intent is not supported for a Root analysis")
        if output["fromYear"] is None and output["toYear"] is None:
            output = {**output, "fromYear": 2020, "toYear": 2025}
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
            "publication_growth",
            "top_author_publications",
        }:
            if output["limit"] is not None:
                raise AgentOutputError("This Root cannot define a result limit")
        elif analysis_kind == "average_citations_by_field":
            if not is_supported_result_limit(output["limit"], optional=True):
                raise AgentOutputError("Average field limit is not supported")
        elif not is_supported_result_limit(output["limit"]):
            raise AgentOutputError("Categorical Root limit is not supported")
    else:
        if analysis_kind not in CHILD_INTENTS:
            raise AgentOutputError("Intent is not supported for a Child analysis")
        from_year = output["fromYear"]
        to_year = output["toYear"]
        if (from_year is None) != (to_year is None):
            raise AgentOutputError("Child prompt requires both year bounds")
        if from_year is not None and (
            not isinstance(from_year, int)
            or not isinstance(to_year, int)
            or from_year < 2020
            or to_year > 2025
            or from_year > to_year
        ):
            raise AgentOutputError("Child prompt years must be inside 2020-2025")
        if analysis_kind in {
            "publication_count_by_year",
            "citation_scatter",
            "open_access_breakdown",
            "publication_growth",
            "top_author_publications",
        }:
            if output["limit"] is not None:
                raise AgentOutputError("This Child cannot define a limit")
        elif analysis_kind == "average_citations_by_field":
            if not is_supported_result_limit(output["limit"], optional=True):
                raise AgentOutputError("Average field limit is not supported")
        elif not is_supported_result_limit(output["limit"]):
            raise AgentOutputError("Child result limit is not supported")
    sort_direction = output["sortDirection"]
    rankable = {
        "author_productivity",
        "author_citation_impact",
        "research_fields",
        "citation_impact",
        "average_citations_by_field",
        "fsu_collaborators",
    }
    if analysis_kind in rankable:
        if sort_direction is None:
            output = {**output, "sortDirection": "desc"}
        elif sort_direction not in {"asc", "desc"}:
            raise AgentOutputError("Intent sort direction is invalid")
    elif sort_direction is not None:
        raise AgentOutputError("This intent cannot define a sort direction")
    return output


def _run_intent(
    request_kind: str,
    prompt: str,
    initial_feedback: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[AgentExecution]]:
    executions: List[AgentExecution] = []
    feedback = initial_feedback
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
        except (AgentOutputError, ValueError) as error:
            if attempt >= MAX_OUTPUT_REPAIRS:
                raise
            feedback = (
                "Re-check the question against every supported analysis before "
                "returning unsupported. Previous validation: " + str(error)
                if isinstance(error, ValueError)
                else str(error)
            )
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
            "sortDirection": intent.get("sortDirection"),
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
    elif intent["analysisKind"] == "open_access_breakdown":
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
    else:
        tool_id = intent["analysisKind"]
        expected = {
            "planType": "root",
            "toolId": tool_id,
            "dimension": (
                "publication_year"
                if tool_id == "publication_growth"
                else "research_field"
                if tool_id == "average_citations_by_field"
                else "publication_year,cited_by_count"
                if tool_id == "top_author_publications"
                else "publication"
                if tool_id == "citation_impact"
                else "author"
            ),
            "metric": (
                "year_over_year_percent_change"
                if tool_id == "publication_growth"
                else "average_citation_count"
                if tool_id == "average_citations_by_field"
                else "work_points"
                if tool_id == "top_author_publications"
                else "cited_by_count"
                if tool_id == "citation_impact"
                else "total_citation_count"
                if tool_id == "author_citation_impact"
                else "distinct_work_count"
            ),
            "chartType": (
                "line"
                if tool_id == "publication_growth"
                else "scatter"
                if tool_id == "top_author_publications"
                else "bar"
            ),
            "fromYear": intent["fromYear"],
            "toYear": intent["toYear"],
            "sortDirection": intent.get("sortDirection"),
            "limit": intent["limit"],
        }
    if not all(output.get(key) == value for key, value in expected.items()):
        raise AgentOutputError(
            "Planner Agent must return exactly this Root plan: "
            + json.dumps(expected, separators=(",", ":"))
        )
    output = expected
    if output["toolId"] == "research_fields":
        return CategoryRootPlan(
            from_year=int(output["fromYear"]),
            to_year=int(output["toYear"]),
            limit=int(output["limit"]),
            sort_direction=str(output["sortDirection"]),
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
    if output["toolId"] in {
        "author_productivity",
        "author_citation_impact",
        "average_citations_by_field",
        "publication_growth",
        "fsu_collaborators",
        "top_author_publications",
        "citation_impact",
    }:
        return RichRootPlan(
            tool_id=str(output["toolId"]),
            from_year=int(output["fromYear"]),
            to_year=int(output["toYear"]),
            limit=(int(output["limit"]) if output["limit"] is not None else None),
            sort_direction=output.get("sortDirection"),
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
        if intent["analysisKind"] in {
            "publication_count_by_year",
            "publication_growth",
        }
        else "scatter"
        if intent["analysisKind"] in {"citation_scatter", "top_author_publications"}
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
    expanded_expected = {
        **expected,
        "metric": (
            "average_citation_count"
            if intent["analysisKind"] == "average_citations_by_field"
            else "year_over_year_percent_change"
            if intent["analysisKind"] == "publication_growth"
            else "cited_by_count"
            if intent["analysisKind"] == "citation_impact"
            else "work_points"
            if intent["analysisKind"] in {"citation_scatter", "top_author_publications"}
            else "total_citation_count"
            if intent["analysisKind"] == "author_citation_impact"
            else "distinct_work_count"
        ),
        "sortDirection": intent.get("sortDirection"),
        "fromYear": intent["fromYear"],
        "toYear": intent["toYear"],
    }
    matches_compact = all(
        output.get(key) == value for key, value in expected.items()
    )
    matches_expanded = all(
        output.get(key) == value for key, value in expanded_expected.items()
    )
    if not matches_compact and not matches_expanded:
        raise AgentOutputError(
            "Planner Agent must return exactly this Child plan: "
            + json.dumps(expanded_expected, separators=(",", ":"))
        )
    limit = intent["limit"]
    return (
        str(intent["analysisKind"]),
        int(limit) if limit is not None else None,
    )


def root_plan_payload(plan: RootPlan) -> Dict[str, Any]:
    if isinstance(plan, RichRootPlan):
        payload = {
            "planType": "root",
            "toolId": plan.tool_id,
            "dimension": (
                "publication_year"
                if plan.tool_id == "publication_growth"
                else "research_field"
                if plan.tool_id == "average_citations_by_field"
                else "publication_year,cited_by_count"
                if plan.tool_id == "top_author_publications"
                else "publication"
                if plan.tool_id == "citation_impact"
                else "author"
            ),
            "metric": (
                "year_over_year_percent_change"
                if plan.tool_id == "publication_growth"
                else "average_citation_count"
                if plan.tool_id == "average_citations_by_field"
                else "work_points"
                if plan.tool_id == "top_author_publications"
                else "cited_by_count"
                if plan.tool_id == "citation_impact"
                else "total_citation_count"
                if plan.tool_id == "author_citation_impact"
                else "distinct_work_count"
            ),
            "chartType": (
                "line"
                if plan.tool_id == "publication_growth"
                else "scatter"
                if plan.tool_id == "top_author_publications"
                else "bar"
            ),
            "fromYear": plan.from_year,
            "toYear": plan.to_year,
            "sortDirection": plan.sort_direction,
            "limit": plan.limit,
        }
        payload["operations"] = child_plan_payload(
            plan.tool_id,
            plan.limit,
            from_year=plan.from_year,
            to_year=plan.to_year,
            sort_direction=plan.sort_direction,
        )["operations"]
        return payload
    if isinstance(plan, CategoryRootPlan):
        return {
            "planType": "root",
            "toolId": plan.tool_id,
            "dimension": plan.dimension,
            "metric": plan.metric,
            "chartType": "bar",
            "fromYear": plan.from_year,
            "toYear": plan.to_year,
            "sortDirection": plan.sort_direction,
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


def child_plan_payload(
    tool_id: str,
    limit: Optional[int],
    *,
    from_year: Optional[int] = None,
    to_year: Optional[int] = None,
    sort_direction: Optional[str] = None,
) -> Dict[str, Any]:
    metric = (
        "average_citation_count"
        if tool_id == "average_citations_by_field"
        else "year_over_year_percent_change"
        if tool_id == "publication_growth"
        else "cited_by_count"
        if tool_id == "citation_impact"
        else "work_points"
        if tool_id in {"citation_scatter", "top_author_publications"}
        else "total_citation_count"
        if tool_id == "author_citation_impact"
        else "distinct_work_count"
    )
    operations = ["SELECT_ROOT_SCOPE"]
    if from_year is not None:
        operations.append("FILTER_PUBLICATION_YEAR")
    if tool_id == "top_author_publications":
        operations.extend(["RANK_AUTHORS", "DERIVE_TOP_AUTHOR", "FILTER_BY_AUTHOR"])
    elif tool_id == "average_citations_by_field":
        operations.extend(["JOIN_PRIMARY_FIELD", "GROUP_BY_FIELD", "AVG_CITATIONS"])
    elif tool_id == "publication_growth":
        operations.extend(["GROUP_BY_YEAR", "COUNT_DISTINCT_WORKS", "CALCULATE_GROWTH"])
    elif tool_id == "fsu_collaborators":
        operations.extend(["JOIN_AUTHORSHIP", "FILTER_NON_FSU_COAUTHORS", "COUNT_DISTINCT_WORKS"])
    elif tool_id == "author_productivity":
        operations.extend(["JOIN_AUTHORSHIP", "FILTER_FSU_AFFILIATION", "GROUP_BY_AUTHOR", "COUNT_DISTINCT_WORKS"])
    elif tool_id == "author_citation_impact":
        operations.extend(["JOIN_AUTHORSHIP", "FILTER_FSU_AFFILIATION", "GROUP_BY_AUTHOR", "SUM_CITATIONS"])
    elif tool_id == "research_fields":
        operations.extend(["JOIN_PRIMARY_FIELD", "GROUP_BY_FIELD", "COUNT_DISTINCT_WORKS"])
    elif tool_id == "citation_impact":
        operations.extend(["SELECT_WORK", "SORT_CITATIONS"])
    elif tool_id == "publication_count_by_year":
        operations.extend(["GROUP_BY_YEAR", "COUNT_DISTINCT_WORKS"])
    if sort_direction is not None:
        operations.append(f"SORT_{sort_direction.upper()}")
    if limit is not None:
        operations.append("LIMIT")
    payload = {
        "planType": "child",
        "toolId": tool_id,
        "chartType": (
            "line"
            if tool_id in {"publication_count_by_year", "publication_growth"}
            else "scatter"
            if tool_id in {"citation_scatter", "top_author_publications"}
            else "donut"
            if tool_id == "open_access_breakdown"
            else "bar"
        ),
        "metric": metric,
        "sortDirection": sort_direction,
        "fromYear": from_year,
        "toYear": to_year,
        "limit": limit,
        "operations": operations,
    }
    return payload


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
        prompt_from_year=intent["fromYear"],
        prompt_to_year=intent["toYear"],
        sort_direction=intent.get("sortDirection"),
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


def revise_root_request(
    prompt: str,
    feedback: str,
) -> ResolvedRootRequest:
    intent, intent_executions = _run_intent("root", prompt, feedback)
    plan, planner_executions = _run_root_planner(prompt, intent, feedback)
    return ResolvedRootRequest(
        intent=intent,
        plan=plan,
        adaptation=intent["adaptation"],
        executions=[*intent_executions, *planner_executions],
    )


def revise_child_request(
    prompt: str,
    feedback: str,
) -> ResolvedChildRequest:
    intent, intent_executions = _run_intent("child", prompt, feedback)
    tool_id, limit, planner_executions = _run_child_planner(
        prompt,
        intent,
        feedback,
    )
    return ResolvedChildRequest(
        intent=intent,
        tool_id=tool_id,
        limit=limit,
        adaptation=intent["adaptation"],
        prompt_from_year=intent["fromYear"],
        prompt_to_year=intent["toYear"],
        sort_direction=intent.get("sortDirection"),
        executions=[*intent_executions, *planner_executions],
    )


def _validate_root_execution(
    output: Dict[str, Any],
    plan: RootPlan,
) -> None:
    if isinstance(plan, RichRootPlan):
        parameters: Dict[str, Any] = {
            "fromYear": plan.from_year,
            "toYear": plan.to_year,
        }
        if plan.limit is not None:
            parameters["limit"] = plan.limit
        if plan.sort_direction is not None:
            parameters["sortDirection"] = plan.sort_direction
        expected = {"executionTool": plan.tool_id, "parameters": parameters}
    elif isinstance(plan, CategoryRootPlan):
        expected = {
            "executionTool": "research_fields",
            "parameters": {
                "fromYear": plan.from_year,
                "toYear": plan.to_year,
                "limit": plan.limit,
                "sortDirection": plan.sort_direction,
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
    parameters = output.get("parameters")
    normalized_parameters = (
        {
            key: value
            for key, value in parameters.items()
            if value is not None
        }
        if isinstance(parameters, dict)
        else None
    )
    if (
        output.get("executionTool") != expected["executionTool"]
        or normalized_parameters != expected["parameters"]
    ):
        raise AgentOutputError(
            "Executor Agent must return exactly this Root command: "
            + json.dumps(expected, separators=(",", ":"))
        )


def _validate_child_execution(
    output: Dict[str, Any],
    tool_id: str,
    limit: Optional[int],
    from_year: Optional[int] = None,
    to_year: Optional[int] = None,
    sort_direction: Optional[str] = None,
) -> None:
    parameters: Dict[str, Any] = {} if limit is None else {"limit": limit}
    if from_year is not None:
        parameters.update({"fromYear": from_year, "toYear": to_year})
    if sort_direction is not None:
        parameters["sortDirection"] = sort_direction
    expected = {
        "executionTool": tool_id,
        "parameters": parameters,
    }
    supplied_parameters = output.get("parameters")
    normalized_parameters = (
        {
            key: value
            for key, value in supplied_parameters.items()
            if value is not None
        }
        if isinstance(supplied_parameters, dict)
        else None
    )
    if (
        output.get("executionTool") != expected["executionTool"]
        or normalized_parameters != expected["parameters"]
    ):
        raise AgentOutputError(
            "Executor Agent must return exactly this Child command: "
            + json.dumps(expected, separators=(",", ":"))
        )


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
    *,
    from_year: Optional[int] = None,
    to_year: Optional[int] = None,
    sort_direction: Optional[str] = None,
) -> List[AgentExecution]:
    executions: List[AgentExecution] = []
    feedback: Optional[str] = None
    for attempt in range(MAX_OUTPUT_REPAIRS + 1):
        payload: Dict[str, Any] = {
            "requestKind": "child",
            "validatedPlan": child_plan_payload(
                tool_id,
                limit,
                from_year=from_year,
                to_year=to_year,
                sort_direction=sort_direction,
            ),
        }
        if feedback:
            payload["validationFeedback"] = feedback
        execution = run_agent("academic-executor", payload)
        executions.append(execution)
        try:
            _validate_child_execution(
                execution.output,
                tool_id,
                limit,
                from_year,
                to_year,
                sort_direction,
            )
            return executions
        except AgentOutputError as error:
            if attempt >= MAX_OUTPUT_REPAIRS:
                raise
            feedback = str(error)
    raise AgentOutputError("Executor Agent could not authorize the Child plan")


def _validate_evaluation(output: Dict[str, Any]) -> Tuple[str, List[str], Optional[str]]:
    if "verdict" not in output:
        raise AgentOutputError("Evaluator Agent returned an invalid schema")
    verdict_aliases = {
        "approved": "pass",
        "success": "pass",
        "rejected": "fail",
        "revision": "revise",
        "needs_revision": "revise",
    }
    verdict = verdict_aliases.get(output["verdict"], output["verdict"])
    issues = output.get("issues", [] if verdict == "pass" else None)
    revision_instruction = output.get("revisionInstruction")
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
    if isinstance(issues, list):
        normalized_issues: List[Any] = []
        for issue in issues:
            if isinstance(issue, dict):
                issue = issue.get("message", issue.get("issue", issue.get("reason")))
            normalized_issues.append(issue)
        issues = normalized_issues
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
            "linkedSelection": result_summary.get("selection"),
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
