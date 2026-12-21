import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Callable, Dict, List, Optional


PROJECT_DIRECTORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_ID = os.environ.get("ANALYSIS_MODEL", "openrouter/z-ai/glm-5.3#low")
MAX_STAGE_INVOCATIONS = 12


class AgentRuntimeError(RuntimeError):
    def __init__(self, message: str, *, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.details = details or {}


class UnsupportedQuestionError(ValueError):
    pass


@dataclass(frozen=True)
class StageExecution:
    agent: str
    session_id: Optional[str]
    elapsed_ms: float
    event_count: int
    tool_calls: tuple[str, ...]
    text: str

    def trace(self) -> Dict[str, Any]:
        return {
            "agent": self.agent,
            "sessionId": self.session_id,
            "elapsedMs": self.elapsed_ms,
            "eventCount": self.event_count,
            "toolCalls": list(self.tool_calls),
        }


@dataclass(frozen=True)
class HarnessExecution:
    agent: str
    model: str
    session_id: Optional[str]
    elapsed_ms: float
    event_count: int
    tool_calls: tuple[str, ...]
    text: str
    stages: tuple[StageExecution, ...] = ()

    def trace(self) -> Dict[str, Any]:
        return {
            "agent": self.agent,
            "model": self.model,
            "sessionId": self.session_id,
            "elapsedMs": self.elapsed_ms,
            "eventCount": self.event_count,
            "toolCalls": list(self.tool_calls),
            "stages": [stage.trace() for stage in self.stages],
        }


def _invoke_stage(
    executable: str,
    agent: str,
    run_id: str,
    *,
    database_password: str,
) -> StageExecution:
    command = [
        executable, "run", "--standalone", "--archived", "--format", "json",
        "--model", MODEL_ID, "--agent", agent,
    ]
    environment = os.environ.copy()
    environment["MYSQL_PASSWORD"] = database_password
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONUTF8"] = "1"
    started_at = perf_counter()
    try:
        completed = subprocess.run(
            command,
            input=f"run_id: {run_id}",
            cwd=PROJECT_DIRECTORY,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise AgentRuntimeError(
            f"OpenCode stage {agent} timed out", details={"agent": agent}
        ) from error
    except UnicodeError as error:
        raise AgentRuntimeError(
            f"OpenCode stage {agent} returned invalid UTF-8",
            details={"agent": agent},
        ) from error
    except OSError as error:
        raise AgentRuntimeError(
            f"OpenCode stage {agent} could not start: {error}",
            details={"agent": agent},
        ) from error

    combined = "\n".join(
        value for value in (completed.stdout, completed.stderr) if value
    )
    session_id: Optional[str] = None
    texts: List[str] = []
    tools: List[str] = []
    event_count = 0
    runtime_error: Optional[str] = None
    for line in combined.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        event_count += 1
        session_id = event.get("sessionID") or session_id
        if event.get("type") == "error":
            error = event.get("error")
            runtime_error = str(
                error.get("message") if isinstance(error, dict) else error
            )
        part = event.get("part")
        if event.get("type") == "tool_use" and isinstance(part, dict):
            tool = part.get("tool")
            if isinstance(tool, str):
                tools.append(tool)
        if isinstance(part, dict) and part.get("type") == "text":
            value = part.get("text")
            if isinstance(value, str):
                texts.append(value)
    trace = StageExecution(
        agent=agent,
        session_id=session_id,
        elapsed_ms=round((perf_counter() - started_at) * 1000, 2),
        event_count=event_count,
        tool_calls=tuple(tools),
        text="\n".join(texts),
    )
    if runtime_error:
        raise AgentRuntimeError(
            runtime_error, details={"agent": agent, "sessionId": session_id}
        )
    if completed.returncode != 0:
        raise AgentRuntimeError(
            f"OpenCode stage {agent} exited with status {completed.returncode}",
            details={"agent": agent, "sessionId": session_id},
        )
    return trace


def _report_progress(
    callback: Optional[Callable[[dict], None]], payload: Dict[str, Any]
) -> None:
    if callback is None:
        return
    try:
        callback(payload)
    except Exception:
        pass


def run_harness(
    run_id: str,
    *,
    database_password: str,
    on_progress: Optional[Callable[[dict], None]] = None,
) -> HarnessExecution:
    """Run genuine OpenCode roles in store-verified dependency order."""
    executable = shutil.which("opencode")
    if executable is None:
        raise AgentRuntimeError("OpenCode is not installed or is not on PATH")

    from .harness_engine import finalize_run
    from .harness_store import get_events, get_run_summary, record_event

    started_at = perf_counter()
    stages: List[StageExecution] = []
    reviewed_candidates: set[str] = set()

    for _ in range(MAX_STAGE_INVOCATIONS):
        state = get_run_summary(run_id)
        status = state["status"]
        if status in {"finalized", "evaluation_reject"}:
            break
        if status == "evaluation_accept":
            _report_progress(
                on_progress, {"agent": "stage-driver", "state": "finalizing"}
            )
            finalize_run(run_id, "stage-driver")
            continue

        agent: Optional[str] = None
        if status == "created":
            agent = "canvas-planner"
        elif status == "execution_failed":
            raise AgentRuntimeError(
                "Execution failed; automatic replanning is disabled for infrastructure failures",
                details={
                    "runId": run_id, "status": status,
                    "error": state.get("error"),
                },
            )
        elif status == "planned":
            agent = "canvas-executor"
        elif status in {"executed", "visualized"}:
            candidate_id = state.get("candidateId")
            if (
                state.get("chartReviewNeeded")
                and not state.get("chartReviewed")
                and candidate_id not in reviewed_candidates
            ):
                agent = "canvas-visualizer"
                if candidate_id:
                    reviewed_candidates.add(candidate_id)
            else:
                agent = "canvas-evaluator"
        elif status == "evaluation_revise":
            evaluation = state.get("evaluation") or {}
            agent = (
                "canvas-visualizer"
                if evaluation.get("revisionKind") == "chart"
                else "canvas-planner"
            )
        elif status in {"executing", "finalizing"}:
            raise AgentRuntimeError(
                "A harness stage remained in progress after its synchronous invocation",
                details={"runId": run_id, "status": status, "retryable": True},
            )
        else:
            raise AgentRuntimeError(
                f"Harness stopped at unsupported lifecycle status {status}",
                details={"runId": run_id, "status": status},
            )

        before = status
        _report_progress(on_progress, {"agent": agent, "state": "started"})
        try:
            stage = _invoke_stage(
                executable, agent, run_id, database_password=database_password
            )
        except AgentRuntimeError as error:
            record_event(
                run_id, "stage-driver", "stage_failed", False,
                {
                    "agent": agent, "beforeStatus": before,
                    "message": str(error), **error.details,
                },
            )
            raise
        stages.append(stage)
        after = get_run_summary(run_id)["status"]
        record_event(
            run_id, "stage-driver", "stage_completed", True,
            {
                "agent": agent, "beforeStatus": before, "afterStatus": after,
                "sessionId": stage.session_id, "durationMs": stage.elapsed_ms,
                "toolCallCount": len(stage.tool_calls),
            },
        )
        if after == before and not (
            agent == "canvas-visualizer" and before in {"executed", "visualized"}
        ):
            unsupported_reason = None
            if agent == "canvas-planner":
                for line in stage.text.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("UNSUPPORTED:"):
                        unsupported_reason = stripped.removeprefix("UNSUPPORTED:").strip()
                        break

            if unsupported_reason:
                error: Exception = UnsupportedQuestionError(
                    f"Not supported yet: {unsupported_reason}"
                )
                details = {
                    "agent": agent, "beforeStatus": before,
                    "status": after, "sessionId": stage.session_id,
                    "message": str(error),
                }
            else:
                details = {
                    "runId": run_id, "status": after,
                    "sessionId": stage.session_id,
                    "stageText": stage.text[:500],
                }
                for event in reversed(get_events(run_id)):
                    if event["action"] == "submit_operations" and not event["ok"]:
                        message = event["detail"].get("message")
                        if message:
                            details["lastSubmitOperationsError"] = message
                        break
                error = AgentRuntimeError(
                    f"OpenCode stage {agent} completed without advancing authoritative state",
                    details=details,
                )
                details = {
                    "agent": agent, "beforeStatus": before,
                    "message": str(error), **details,
                }
            record_event(
                run_id, "stage-driver", "stage_failed", False, details
            )
            raise error
        _report_progress(
            on_progress,
            {
                "agent": agent,
                "state": "completed",
                "status": after,
                "elapsedMs": stage.elapsed_ms,
            },
        )
    else:
        raise AgentRuntimeError(
            "Harness stage budget exhausted", details={"runId": run_id}
        )

    all_tools = tuple(tool for stage in stages for tool in stage.tool_calls)
    all_text = "\n".join(stage.text for stage in stages if stage.text)
    return HarnessExecution(
        agent="ordered-stage-driver",
        model=MODEL_ID,
        session_id=stages[0].session_id if stages else None,
        elapsed_ms=round((perf_counter() - started_at) * 1000, 2),
        event_count=sum(stage.event_count for stage in stages),
        tool_calls=all_tools,
        text=all_text,
        stages=tuple(stages),
    )
