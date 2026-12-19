import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional
from uuid import uuid4


RUNTIME_DIRECTORY = Path(__file__).resolve().parent / ".runtime"
STORE_PATH = RUNTIME_DIRECTORY / "canvas_runs.sqlite3"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    RUNTIME_DIRECTORY.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(STORE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS harness_runs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            question TEXT NOT NULL,
            context_json TEXT NOT NULL,
            draft_json TEXT,
            candidate_json TEXT,
            chart_json TEXT,
            evaluation_json TEXT,
            artifact_json TEXT,
            error_json TEXT,
            version INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS harness_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            ok INTEGER NOT NULL,
            detail_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (run_id) REFERENCES harness_runs(id)
        );
        """
    )
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def create_run(kind: str, question: str, context: Dict[str, Any]) -> str:
    if kind not in {"root", "child"}:
        raise ValueError("Run kind must be root or child")
    run_id = str(uuid4())
    timestamp = _now()
    with _connection() as connection:
        connection.execute(
            """
            INSERT INTO harness_runs
                (id, kind, status, question, context_json, created_at, updated_at)
            VALUES (?, ?, 'created', ?, ?, ?, ?)
            """,
            (run_id, kind, question, json.dumps(context), timestamp, timestamp),
        )
    record_event(run_id, "backend", "run_created", True, {"kind": kind})
    return run_id


def get_run(run_id: str) -> Dict[str, Any]:
    with _connection() as connection:
        row = connection.execute(
            "SELECT * FROM harness_runs WHERE id = ?", (run_id,)
        ).fetchone()
    if row is None:
        raise ValueError("Unknown harness run")
    result = dict(row)
    for key in (
        "context_json", "draft_json", "candidate_json", "chart_json",
        "evaluation_json", "artifact_json", "error_json",
    ):
        value = result.pop(key)
        result[key.removesuffix("_json")] = json.loads(value) if value else None
    return result


def get_run_summary(run_id: str) -> Dict[str, Any]:
    """Read lifecycle flags without deserializing candidate/artifact blobs."""
    with _connection() as connection:
        row = connection.execute(
            "SELECT id, kind, status, version, evaluation_json, error_json, "
            "draft_json IS NOT NULL AS has_draft, "
            "candidate_json IS NOT NULL AS has_candidate, "
            "chart_json IS NOT NULL AS has_chart, "
            "artifact_json IS NOT NULL AS has_artifact "
            "FROM harness_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
    if row is None:
        raise ValueError("Unknown harness run")
    return {
        "runId": row["id"],
        "kind": row["kind"],
        "status": row["status"],
        "version": row["version"],
        "ready": {
            "planned": bool(row["has_draft"]),
            "executed": bool(row["has_candidate"]),
            "charted": bool(row["has_chart"]),
            "finalized": bool(row["has_artifact"]),
        },
        "evaluation": json.loads(row["evaluation_json"]) if row["evaluation_json"] else None,
        "error": json.loads(row["error_json"]) if row["error_json"] else None,
    }


def update_run(
    run_id: str,
    *,
    status: Optional[str] = None,
    draft: Any = None,
    candidate: Any = None,
    chart: Any = None,
    evaluation: Any = None,
    artifact: Any = None,
    error: Any = None,
    clear_downstream: bool = False,
    clear_evaluation: bool = False,
) -> Dict[str, Any]:
    assignments = ["updated_at = ?", "version = version + 1"]
    values: list[Any] = [_now()]
    if status is not None:
        assignments.append("status = ?"); values.append(status)
    supplied = {
        "draft_json": draft,
        "candidate_json": candidate,
        "chart_json": chart,
        "evaluation_json": evaluation,
        "artifact_json": artifact,
        "error_json": error,
    }
    for column, value in supplied.items():
        if value is not None:
            assignments.append(f"{column} = ?")
            values.append(json.dumps(value, default=str))
    if clear_downstream:
        assignments.extend(
            [
                "candidate_json = NULL", "chart_json = NULL",
                "evaluation_json = NULL", "artifact_json = NULL",
                "error_json = NULL",
            ]
        )
    elif clear_evaluation:
        assignments.extend(["evaluation_json = NULL", "error_json = NULL"])
    values.append(run_id)
    with _connection() as connection:
        cursor = connection.execute(
            f"UPDATE harness_runs SET {', '.join(assignments)} WHERE id = ?", values
        )
        if cursor.rowcount != 1:
            raise ValueError("Unknown harness run")
    return get_run(run_id)


def record_event(
    run_id: str,
    actor: str,
    action: str,
    ok: bool,
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    with _connection() as connection:
        connection.execute(
            """
            INSERT INTO harness_events (run_id, actor, action, ok, detail_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (run_id, actor, action, int(ok), json.dumps(detail or {}, default=str), _now()),
        )


def get_events(run_id: str) -> list[Dict[str, Any]]:
    with _connection() as connection:
        rows = connection.execute(
            "SELECT actor, action, ok, detail_json, created_at FROM harness_events "
            "WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
    return [
        {
            "actor": row["actor"], "action": row["action"],
            "ok": bool(row["ok"]), "detail": json.loads(row["detail_json"]),
            "createdAt": row["created_at"],
        }
        for row in rows
    ]
