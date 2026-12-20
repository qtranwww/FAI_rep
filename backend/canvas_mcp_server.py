"""Small stdio MCP server for the OpenCode analysis harness.

Stdout is reserved for newline-delimited JSON-RPC. Diagnostics must go to stderr.
"""

import json
import os
import sys
from typing import Any, Callable, Dict

from .harness_engine import (
    compact_status,
    execute_draft,
    finalize_run,
    inspect_candidate,
    planning_task,
    set_chart,
    submit_operations,
    submit_evaluation,
)


def _object(properties: Dict[str, Any], required: list[str]) -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


RUN_ID = {"type": "string", "minLength": 1}
EVIDENCE_REF = {"type": "string", "pattern": "^ev_[a-f0-9]{32}$"}
REF = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"}
DIMENSION = _object(
    {
        "field": {
            "type": "string",
            "enum": [
                "publication", "publication_year", "open_access_status",
                "research_field", "author", "citation_bin",
            ],
        },
        "ref": REF,
        "bin_edges": {
            "type": "array", "minItems": 2, "maxItems": 51,
            "items": {"type": "integer", "minimum": 0},
        },
    },
    ["field"],
)
METRIC = _object(
    {
        "measure": {
            "type": "string",
            "enum": ["work_count", "citation", "open_access_percentage", "publication_growth"],
        },
        "aggregation": {
            "type": "string",
            "enum": ["count_distinct", "raw", "avg", "sum", "percentage", "growth"],
        },
        "ref": REF,
        "denominator_by": {"type": "array", "items": REF, "maxItems": 3},
    },
    ["measure", "aggregation"],
)
FILTER = _object(
    {
        "field": {
            "type": "string",
            "enum": [
                "publication_year", "cited_by_count", "open_access_status",
                "research_field", "authorship.is_fsu_affiliated",
            ],
        },
        "operator": {
            "type": "string", "enum": ["between", "eq", "in", "gte", "gt", "lte", "lt"]
        },
        "value": {},
        "source": {"type": "string", "enum": ["fixed", "relationship"]},
        "question_evidence": {
            "type": "string",
            "minLength": 1,
            "maxLength": 240,
            "description": "Short phrase or resolved reference from the user's question that independently requests this constraint. Never cite Root scope or linkedSelection.",
        },
    },
    ["field", "operator", "value"],
)
OPERATIONS = _object(
    {
        "dimensions": {"type": "array", "minItems": 1, "maxItems": 3, "items": DIMENSION},
        "metrics": {"type": "array", "minItems": 1, "maxItems": 4, "items": METRIC},
        "filters": {"type": "array", "maxItems": 8, "items": FILTER},
        "relationships": {
            "type": "array", "uniqueItems": True,
            "items": {"type": "string", "enum": ["primary_field", "authorship", "fsu_collaboration"]},
        },
        "having": {
            "type": "array", "maxItems": 4,
            "items": _object(
                {
                    "metric": REF,
                    "operator": {"type": "string", "enum": ["gte", "gt", "lte", "lt", "eq"]},
                    "value": {"type": "number"},
                },
                ["metric", "operator", "value"],
            ),
        },
        "sort": {
            "type": "array", "maxItems": 4,
            "items": _object(
                {"by": REF, "direction": {"type": "string", "enum": ["asc", "desc"]}},
                ["by", "direction"],
            ),
        },
        "limit": {"type": ["integer", "null"], "minimum": 1, "maximum": 50},
        "derived_population": _object(
            {
                "operation": {
                    "type": "string", "enum": ["single_ranked_fsu_author"],
                    "description": "Select exactly one FSU-affiliated author by productivity so another analysis can inspect that author's works. Never use for a Top N author result.",
                },
                "direction": {"type": "string", "enum": ["asc", "desc"]},
            },
            ["operation"],
        ),
        "chart": {
            "oneOf": [
                {"type": "string", "enum": ["line", "bar", "scatter", "donut"]},
                _object(
                    {
                        "type": {"type": "string", "enum": ["line", "bar", "scatter", "donut"]},
                        "encodings": {
                            "type": "object",
                            "properties": {channel: REF for channel in ["x", "y", "color", "key", "label", "value"]},
                            "additionalProperties": False,
                        },
                    },
                    ["type"],
                ),
            ]
        },
    },
    ["dimensions", "metrics"],
)
TOOLS = [
    {
        "name": "planner_get_task",
        "description": "Read the trusted question, scope, selection and concise supported capabilities in one call.",
        "inputSchema": _object({"run_id": RUN_ID}, ["run_id"]),
    },
    {
        "name": "planner_submit_operations",
        "description": "Submit analytical operations. Child filters are only independent question constraints and require question_evidence; never copy Root scope or linkedSelection into filters. Top N results use dimension + metric + sort + limit. derived_population selects one author's works for a downstream work-level analysis and must not be used for ordinary ranking. The backend supplies mechanical Canonical Plan internals.",
        "inputSchema": _object(
            {"run_id": RUN_ID, "operations": OPERATIONS}, ["run_id", "operations"]
        ),
    },
    {
        "name": "executor_execute",
        "description": "Compile and execute the validated stored analysis through controlled parameterized SQL.",
        "inputSchema": _object({"run_id": RUN_ID}, ["run_id"]),
    },
    {
        "name": "visualizer_inspect_candidate",
        "description": "Let the Visualizer inspect bounded actual result evidence and the current chart.",
        "inputSchema": _object({"run_id": RUN_ID}, ["run_id"]),
    },
    {
        "name": "evaluator_inspect_candidate",
        "description": "Let the Evaluator inspect bounded actual result evidence and the current chart.",
        "inputSchema": _object({"run_id": RUN_ID}, ["run_id"]),
    },
    {
        "name": "visualizer_set_chart",
        "description": "Validate and store a supported chart over actual result aliases.",
        "inputSchema": _object(
            {
                "run_id": RUN_ID,
                "chart_type": {"type": "string", "enum": ["line", "bar", "scatter", "donut"]},
                "encodings": {"type": "object", "additionalProperties": {"type": "string"}},
                "selection_fields": {"type": "array", "items": {"type": "string"}},
                "evidence_ref": EVIDENCE_REF,
            },
            ["run_id", "chart_type", "encodings", "selection_fields", "evidence_ref"],
        ),
    },
    {
        "name": "evaluator_submit",
        "description": "Record an evidence-based accept, targeted revision, or honest rejection decision.",
        "inputSchema": _object(
            {
                "run_id": RUN_ID,
                "decision": {"type": "string", "enum": ["accept", "revise", "reject"]},
                "issues": {"type": "array", "items": {"type": "string"}},
                "revision_instruction": {"type": ["string", "null"]},
                "revision_kind": {
                    "type": ["string", "null"], "enum": ["analysis", "chart", None]
                },
                "evidence_ref": EVIDENCE_REF,
            },
            [
                "run_id", "decision", "issues", "revision_instruction",
                "revision_kind", "evidence_ref",
            ],
        ),
    },
    {
        "name": "orchestrator_get_status",
        "description": "Read only authoritative lifecycle readiness, evaluation and error flags.",
        "inputSchema": _object({"run_id": RUN_ID}, ["run_id"]),
    },
    {
        "name": "orchestrator_finalize",
        "description": "Persist exactly one evaluator-accepted candidate as a Canvas artifact.",
        "inputSchema": _object({"run_id": RUN_ID}, ["run_id"]),
    },
]


def _dispatch(name: str, arguments: Dict[str, Any]) -> Any:
    run_id = arguments.get("run_id")
    handlers: Dict[str, Callable[[], Any]] = {
        "planner_get_task": lambda: planning_task(str(run_id)),
        "planner_submit_operations": lambda: submit_operations(
            str(run_id), arguments["operations"], "planner"
        ),
        "executor_execute": lambda: execute_draft(str(run_id), "executor"),
        "visualizer_inspect_candidate": lambda: inspect_candidate(str(run_id), "visualizer"),
        "evaluator_inspect_candidate": lambda: inspect_candidate(str(run_id), "evaluator"),
        "visualizer_set_chart": lambda: set_chart(
            str(run_id), arguments["chart_type"], arguments["encodings"],
            arguments["selection_fields"], "visualizer", arguments["evidence_ref"],
        ),
        "evaluator_submit": lambda: submit_evaluation(
            str(run_id), arguments["decision"], arguments["issues"],
            arguments["revision_instruction"], "evaluator", arguments["evidence_ref"],
            arguments["revision_kind"],
        ),
        "orchestrator_get_status": lambda: compact_status(str(run_id)),
        "orchestrator_finalize": lambda: finalize_run(str(run_id), "orchestrator"),
    }
    if name not in handlers:
        raise ValueError(f"Unknown Canvas tool: {name}")
    return handlers[name]()


def _send(payload: Dict[str, Any]) -> None:
    # The outer JSON-RPC envelope must be writable even when Windows supplies a
    # legacy text stream such as CP1252. JSON escapes preserve exact Unicode.
    sys.stdout.write(json.dumps(payload, ensure_ascii=True, default=str) + "\n")
    sys.stdout.flush()


def _result(request_id: Any, value: Any) -> None:
    text = json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    _send(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "structuredContent": value if isinstance(value, dict) else {"value": value},
                "isError": False,
            },
        }
    )


def _error(request_id: Any, error: Exception) -> None:
    value = {"ok": False, "error": type(error).__name__, "message": str(error)}
    detail = getattr(error, "detail", None)
    if callable(detail):
        value.update(detail())
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    _send(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "structuredContent": value,
                "isError": True,
            },
        }
    )


def serve() -> None:
    for line in sys.stdin:
        try:
            request = json.loads(line)
            method = request.get("method")
            request_id = request.get("id")
            if request_id is None:
                continue
            if method == "initialize":
                requested = request.get("params", {}).get("protocolVersion")
                protocol = requested if requested in {
                    "2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"
                } else "2025-11-25"
                _send(
                    {
                        "jsonrpc": "2.0", "id": request_id,
                        "result": {
                            "protocolVersion": protocol,
                            "capabilities": {"tools": {"listChanged": False}},
                            "serverInfo": {"name": "canvas", "version": "1.0.0"},
                            "instructions": "Use run_id references; the run store is authoritative.",
                        },
                    }
                )
            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": request_id, "result": {}})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
            elif method == "tools/call":
                params = request.get("params") or {}
                try:
                    _result(request_id, _dispatch(params.get("name", ""), params.get("arguments") or {}))
                except Exception as error:
                    _error(request_id, error)
            else:
                _send(
                    {
                        "jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    }
                )
        except Exception as error:
            print(f"Canvas MCP protocol error: {error}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    os.environ.setdefault("PYTHONUTF8", "1")
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="strict")
    serve()
