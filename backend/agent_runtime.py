import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any, Dict, List, Optional


PROJECT_DIRECTORY = Path(__file__).resolve().parents[1]
MODEL_ID = os.environ.get("ANALYSIS_MODEL", "openrouter/z-ai/glm-5.3#low")


class AgentRuntimeError(RuntimeError):
    def __init__(self, message: str, *, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.details = details or {}


@dataclass(frozen=True)
class HarnessExecution:
    agent: str
    model: str
    session_id: Optional[str]
    elapsed_ms: float
    event_count: int
    tool_calls: tuple[str, ...]
    text: str

    def trace(self) -> Dict[str, Any]:
        return {
            "agent": self.agent, "model": self.model,
            "sessionId": self.session_id, "elapsedMs": self.elapsed_ms,
            "eventCount": self.event_count, "toolCalls": list(self.tool_calls),
        }


def run_harness(run_id: str, *, database_password: str) -> HarnessExecution:
    """Run the genuine OpenCode Orchestrator; MCP run state is the contract."""
    executable = shutil.which("opencode")
    if executable is None:
        raise AgentRuntimeError("OpenCode is not installed or is not on PATH")
    command = [
        executable, "run", "--standalone", "--archived", "--format", "json",
        "--model", MODEL_ID, "--agent", "canvas-orchestrator",
    ]
    environment = os.environ.copy()
    environment["MYSQL_PASSWORD"] = database_password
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
            errors="replace",
            timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise AgentRuntimeError("OpenCode harness timed out") from error
    except OSError as error:
        raise AgentRuntimeError(f"OpenCode harness could not start: {error}") from error

    combined = "\n".join(value for value in (completed.stdout, completed.stderr) if value)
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
            runtime_error = str(error.get("message") if isinstance(error, dict) else error)
        part = event.get("part")
        if event.get("type") == "tool_use" and isinstance(part, dict):
            tool = part.get("tool")
            if isinstance(tool, str):
                tools.append(tool)
        if isinstance(part, dict) and part.get("type") == "text":
            value = part.get("text")
            if isinstance(value, str):
                texts.append(value)
    if runtime_error:
        raise AgentRuntimeError(runtime_error, details={"sessionId": session_id})
    if completed.returncode != 0:
        raise AgentRuntimeError(
            f"OpenCode harness exited with status {completed.returncode}",
            details={"sessionId": session_id},
        )
    return HarnessExecution(
        agent="canvas-orchestrator", model=MODEL_ID, session_id=session_id,
        elapsed_ms=round((perf_counter() - started_at) * 1000, 2),
        event_count=event_count, tool_calls=tuple(tools), text="\n".join(texts),
    )
