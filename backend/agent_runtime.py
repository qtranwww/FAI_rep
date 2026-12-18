import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any, Dict, List, Optional


PROJECT_DIRECTORY = Path(__file__).resolve().parents[1]
MODEL_ID = os.environ.get(
    "ANALYSIS_MODEL",
    "openrouter/z-ai/glm-5.3#low",
)


class AgentRuntimeError(RuntimeError):
    pass


class AgentOutputError(ValueError):
    pass


@dataclass(frozen=True)
class AgentExecution:
    agent: str
    model: str
    session_id: Optional[str]
    elapsed_ms: float
    event_count: int
    output: Dict[str, Any]

    def trace(self) -> Dict[str, Any]:
        return {
            "agent": self.agent,
            "model": self.model,
            "sessionId": self.session_id,
            "elapsedMs": self.elapsed_ms,
            "eventCount": self.event_count,
        }


def _json_object(text: str) -> Dict[str, Any]:
    candidate = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.DOTALL)
    if fenced:
        candidate = fenced.group(1)
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as original_error:
        object_start = candidate.find("{")
        if object_start < 0:
            raise AgentOutputError("Agent returned malformed JSON") from original_error
        try:
            value, _ = json.JSONDecoder().raw_decode(candidate[object_start:])
        except json.JSONDecodeError as error:
            raise AgentOutputError("Agent returned malformed JSON") from error
    if not isinstance(value, dict):
        raise AgentOutputError("Agent output must be a JSON object")
    return value


def parse_opencode_events(output: str) -> tuple[Dict[str, Any], Optional[str], int]:
    text_parts: List[str] = []
    session_id: Optional[str] = None
    event_count = 0
    runtime_error: Optional[str] = None

    for line in output.splitlines():
        if not line.strip():
            continue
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
            if isinstance(error, dict):
                runtime_error = str(error.get("message") or "OpenCode agent failed")
            else:
                runtime_error = "OpenCode agent failed"
        part = event.get("part")
        if isinstance(part, dict) and part.get("type") == "text":
            text = part.get("text")
            if isinstance(text, str):
                text_parts.append(text)
        elif event.get("type") == "text" and isinstance(event.get("text"), str):
            text_parts.append(event["text"])

    if runtime_error:
        raise AgentRuntimeError(runtime_error)
    if not text_parts:
        raise AgentRuntimeError("OpenCode returned no agent text")
    return _json_object("".join(text_parts)), session_id, event_count


def run_agent(agent: str, payload: Dict[str, Any]) -> AgentExecution:
    executable = shutil.which("opencode")
    if executable is None:
        raise AgentRuntimeError("OpenCode is not installed or is not on PATH")

    command = [
        executable,
        "run",
        "--standalone",
        "--archived",
        "--format",
        "json",
        "--model",
        MODEL_ID,
        "--agent",
        agent,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    started_at = perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=PROJECT_DIRECTORY,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=creation_flags,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise AgentRuntimeError("OpenCode agent timed out") from error
    except OSError as error:
        raise AgentRuntimeError(f"OpenCode could not start: {error}") from error

    combined_output = "\n".join(
        value for value in [completed.stdout, completed.stderr] if value
    )
    try:
        parsed, session_id, event_count = parse_opencode_events(combined_output)
    except (AgentRuntimeError, AgentOutputError):
        raise
    if completed.returncode != 0:
        raise AgentRuntimeError(
            f"OpenCode exited with status {completed.returncode}"
        )

    return AgentExecution(
        agent=agent,
        model=MODEL_ID,
        session_id=session_id,
        elapsed_ms=round((perf_counter() - started_at) * 1000, 2),
        event_count=event_count,
        output=parsed,
    )
