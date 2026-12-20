import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional
from uuid import uuid4


RUNTIME_DIRECTORY = Path(__file__).resolve().parent / ".runtime"
STORE_PATH = RUNTIME_DIRECTORY / "canvas_runs.sqlite3"


class CoordinationError(ValueError):
    """A retryable lifecycle ordering/conflict outcome, not an analytical defect."""

    def __init__(self, message: str, *, actual: str, expected: list[str]):
        super().__init__(message)
        self.actual = actual
        self.expected = expected
        self.retryable = True
        self.details = {
            "retryable": True,
            "actualStatus": actual,
            "expectedStatus": expected,
        }

    def detail(self) -> Dict[str, Any]:
        return dict(self.details)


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
        CREATE TABLE IF NOT EXISTS harness_evidence_refs (
            evidence_ref TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            plan_generation INTEGER NOT NULL,
            chart_revision INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (run_id) REFERENCES harness_runs(id)
        );
        """
    )
    existing_columns = {
        row["name"] for row in connection.execute("PRAGMA table_info(harness_runs)")
    }
    migrations = {
        "plan_generation": "INTEGER NOT NULL DEFAULT 0",
        "candidate_id": "TEXT",
        "chart_revision": "INTEGER NOT NULL DEFAULT 0",
        "execution_token": "TEXT",
        "finalization_token": "TEXT",
        "chart_review_needed": "INTEGER NOT NULL DEFAULT 0",
        "chart_reviewed": "INTEGER NOT NULL DEFAULT 0",
    }
    for column, definition in migrations.items():
        if column not in existing_columns:
            connection.execute(
                f"ALTER TABLE harness_runs ADD COLUMN {column} {definition}"
            )
    connection.commit()
    needs_candidate_backfill = connection.execute(
        "SELECT 1 FROM harness_runs "
        "WHERE candidate_json IS NOT NULL AND candidate_id IS NULL LIMIT 1"
    ).fetchone()
    if needs_candidate_backfill:
        connection.execute(
            "UPDATE harness_runs SET candidate_id = lower(hex(randomblob(16))) "
            "WHERE candidate_json IS NOT NULL AND candidate_id IS NULL"
        )
        connection.commit()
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
            "SELECT id, kind, status, version, plan_generation, candidate_id, "
            "chart_revision, execution_token, finalization_token, "
            "chart_review_needed, chart_reviewed, "
            "evaluation_json, error_json, "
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
        "planGeneration": row["plan_generation"],
        "candidateId": row["candidate_id"],
        "chartRevision": row["chart_revision"],
        "inProgress": {
            "execution": bool(row["execution_token"]),
            "finalization": bool(row["finalization_token"]),
        },
        "chartReviewNeeded": bool(row["chart_review_needed"]),
        "chartReviewed": bool(row["chart_reviewed"]),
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
            if column == "candidate_json":
                assignments.append("candidate_id = ?")
                values.append(str(uuid4()))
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


def commit_plan(
    run_id: str,
    plan: Dict[str, Any],
    *,
    expected_version: int,
    expected_status: str,
) -> Dict[str, Any]:
    """Persist one plan generation only if the state inspected by Planner is current."""
    with _connection() as connection:
        cursor = connection.execute(
            """
            UPDATE harness_runs
            SET status = 'planned', draft_json = ?, candidate_json = NULL,
                chart_json = NULL, evaluation_json = NULL, artifact_json = NULL,
                error_json = NULL, candidate_id = NULL, chart_revision = 0,
                chart_review_needed = 0, chart_reviewed = 0,
                execution_token = NULL, finalization_token = NULL,
                plan_generation = plan_generation + 1,
                version = version + 1, updated_at = ?
            WHERE id = ? AND version = ? AND status = ?
            """,
            (json.dumps(plan, default=str), _now(), run_id, expected_version, expected_status),
        )
        if cursor.rowcount != 1:
            row = connection.execute(
                "SELECT status FROM harness_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Unknown harness run")
            raise CoordinationError(
                "The run changed before the plan could be persisted",
                actual=row["status"], expected=[expected_status],
            )
        connection.execute(
            "DELETE FROM harness_evidence_refs WHERE run_id = ?", (run_id,)
        )
    return get_run(run_id)


def claim_execution(run_id: str) -> Dict[str, Any]:
    token = str(uuid4())
    with _connection() as connection:
        cursor = connection.execute(
            """
            UPDATE harness_runs
            SET status = 'executing', execution_token = ?, error_json = NULL,
                version = version + 1, updated_at = ?
            WHERE id = ? AND status = 'planned' AND draft_json IS NOT NULL
              AND execution_token IS NULL
            """,
            (token, _now(), run_id),
        )
        if cursor.rowcount != 1:
            row = connection.execute(
                "SELECT status FROM harness_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Unknown harness run")
            raise CoordinationError(
                "Execution is not ready or is already in progress",
                actual=row["status"], expected=["planned"],
            )
    run = get_run(run_id)
    run["claimToken"] = token
    return run


def complete_execution(
    run_id: str,
    token: str,
    plan_generation: int,
    candidate: Dict[str, Any],
    chart: Dict[str, Any],
) -> Dict[str, Any]:
    candidate_id = str(uuid4())
    candidate = {**candidate, "candidateId": candidate_id}
    with _connection() as connection:
        cursor = connection.execute(
            """
            UPDATE harness_runs
            SET status = 'executed', candidate_json = ?, candidate_id = ?,
                chart_json = ?, chart_revision = 0, execution_token = NULL,
                chart_review_needed = ?, chart_reviewed = 0,
                evaluation_json = NULL, error_json = NULL,
                version = version + 1, updated_at = ?
            WHERE id = ? AND status = 'executing' AND execution_token = ?
              AND plan_generation = ?
            """,
            (
                json.dumps(candidate, default=str), candidate_id,
                json.dumps(chart, default=str),
                int(bool(candidate.get("chartReviewNeeded"))),
                _now(), run_id, token, plan_generation,
            ),
        )
        if cursor.rowcount != 1:
            row = connection.execute(
                "SELECT status FROM harness_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Unknown harness run")
            raise CoordinationError(
                "Stale execution completion was discarded",
                actual=row["status"], expected=["executing"],
            )
        connection.execute(
            "DELETE FROM harness_evidence_refs WHERE run_id = ?", (run_id,)
        )
    return get_run(run_id)


def fail_execution(run_id: str, token: str, message: str) -> bool:
    with _connection() as connection:
        cursor = connection.execute(
            """
            UPDATE harness_runs
            SET status = 'execution_failed', execution_token = NULL,
                error_json = ?, version = version + 1, updated_at = ?
            WHERE id = ? AND status = 'executing' AND execution_token = ?
            """,
            (json.dumps({"message": message}), _now(), run_id, token),
        )
        return cursor.rowcount == 1


def issue_evidence_ref(run_id: str, actor: str) -> Dict[str, Any]:
    evidence_ref = f"ev_{uuid4().hex}"
    with _connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT status, candidate_id, plan_generation, chart_revision "
            "FROM harness_runs WHERE id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Unknown harness run")
        if row["status"] not in {
            "executed", "visualized", "evaluation_revise"
        } or not row["candidate_id"]:
            raise CoordinationError(
                "Candidate evidence is not ready",
                actual=row["status"], expected=["executed", "visualized"],
            )
        connection.execute(
            "DELETE FROM harness_evidence_refs WHERE run_id = ? AND actor = ?",
            (run_id, actor),
        )
        connection.execute(
            """
            INSERT INTO harness_evidence_refs
                (evidence_ref, run_id, candidate_id, plan_generation,
                 chart_revision, actor, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                evidence_ref, run_id, row["candidate_id"], row["plan_generation"],
                row["chart_revision"], actor, _now(),
            ),
        )
        if actor == "visualizer":
            connection.execute(
                "UPDATE harness_runs SET chart_reviewed = 1 WHERE id = ?", (run_id,)
            )
    return {
        "evidenceRef": evidence_ref,
        "candidateId": row["candidate_id"],
        "planGeneration": row["plan_generation"],
        "chartRevision": row["chart_revision"],
    }


def commit_evaluation(
    run_id: str,
    evidence_ref: str,
    evaluation: Dict[str, Any],
) -> Dict[str, Any]:
    with _connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        run = connection.execute(
            "SELECT status, candidate_id, plan_generation, chart_revision "
            "FROM harness_runs WHERE id = ?", (run_id,)
        ).fetchone()
        if run is None:
            raise ValueError("Unknown harness run")
        evidence = connection.execute(
            "SELECT * FROM harness_evidence_refs WHERE evidence_ref = ?",
            (evidence_ref,),
        ).fetchone()
        valid = (
            evidence is not None
            and evidence["run_id"] == run_id
            and evidence["candidate_id"] == run["candidate_id"]
            and evidence["plan_generation"] == run["plan_generation"]
            and evidence["chart_revision"] == run["chart_revision"]
        )
        if not valid:
            raise CoordinationError(
                "Missing, foreign, or stale candidate evidence",
                actual=run["status"], expected=["current_evidence"],
            )
        if run["status"] not in {"executed", "visualized"}:
            raise CoordinationError(
                "Only the current executed candidate can be evaluated",
                actual=run["status"], expected=["executed", "visualized"],
            )
        bound = {
            **evaluation,
            "evidenceRef": evidence_ref,
            "candidateId": run["candidate_id"],
            "planGeneration": run["plan_generation"],
            "chartRevision": run["chart_revision"],
        }
        connection.execute(
            """
            UPDATE harness_runs
            SET status = ?, evaluation_json = ?, version = version + 1, updated_at = ?
            WHERE id = ?
            """,
            (
                f"evaluation_{evaluation['decision']}",
                json.dumps(bound, default=str), _now(), run_id,
            ),
        )
        connection.execute(
            "DELETE FROM harness_evidence_refs WHERE run_id = ?", (run_id,)
        )
    return bound


def commit_chart(
    run_id: str,
    evidence_ref: str,
    draft: Dict[str, Any],
    chart: Dict[str, Any],
) -> Dict[str, Any]:
    with _connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        run = connection.execute(
            "SELECT status, candidate_id, plan_generation, chart_revision "
            "FROM harness_runs WHERE id = ?", (run_id,)
        ).fetchone()
        evidence = connection.execute(
            "SELECT * FROM harness_evidence_refs WHERE evidence_ref = ?",
            (evidence_ref,),
        ).fetchone()
        if run is None:
            raise ValueError("Unknown harness run")
        valid = (
            evidence is not None and evidence["run_id"] == run_id
            and evidence["candidate_id"] == run["candidate_id"]
            and evidence["plan_generation"] == run["plan_generation"]
            and evidence["chart_revision"] == run["chart_revision"]
        )
        if not valid or run["status"] not in {
            "executed", "visualized", "evaluation_revise"
        }:
            raise CoordinationError(
                "Chart update requires current candidate evidence",
                actual=run["status"], expected=["executed", "visualized"],
            )
        next_revision = run["chart_revision"] + 1
        connection.execute(
            """
            UPDATE harness_runs
            SET status = 'visualized', draft_json = ?, chart_json = ?,
                chart_revision = ?, evaluation_json = NULL, error_json = NULL,
                chart_reviewed = 1,
                version = version + 1, updated_at = ?
            WHERE id = ?
            """,
            (
                json.dumps(draft, default=str), json.dumps(chart, default=str),
                next_revision, _now(), run_id,
            ),
        )
        connection.execute(
            "DELETE FROM harness_evidence_refs WHERE run_id = ?", (run_id,)
        )
    return {"chartRevision": next_revision}


def claim_finalization(run_id: str) -> Dict[str, Any]:
    token = str(uuid4())
    with _connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT status, artifact_json, evaluation_json, candidate_id, "
            "plan_generation, chart_revision FROM harness_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Unknown harness run")
        if row["status"] == "finalized" and row["artifact_json"]:
            return {"reused": True, "artifact": json.loads(row["artifact_json"])}
        evaluation = json.loads(row["evaluation_json"]) if row["evaluation_json"] else {}
        bound = (
            evaluation.get("decision") == "accept"
            and evaluation.get("candidateId") == row["candidate_id"]
            and evaluation.get("planGeneration") == row["plan_generation"]
            and evaluation.get("chartRevision") == row["chart_revision"]
        )
        if row["status"] != "evaluation_accept" or not bound:
            raise CoordinationError(
                "Finalization requires acceptance of the current candidate and chart",
                actual=row["status"], expected=["evaluation_accept"],
            )
        connection.execute(
            """
            UPDATE harness_runs SET status = 'finalizing', finalization_token = ?,
                version = version + 1, updated_at = ? WHERE id = ?
            """,
            (token, _now(), run_id),
        )
    return {
        "reused": False, "token": token, "candidateId": row["candidate_id"],
        "planGeneration": row["plan_generation"], "chartRevision": row["chart_revision"],
    }


def complete_finalization(
    run_id: str, token: str, candidate_id: str, artifact: Dict[str, Any]
) -> None:
    with _connection() as connection:
        cursor = connection.execute(
            """
            UPDATE harness_runs SET status = 'finalized', artifact_json = ?,
                finalization_token = NULL, version = version + 1, updated_at = ?
            WHERE id = ? AND status = 'finalizing' AND finalization_token = ?
              AND candidate_id = ?
            """,
            (json.dumps(artifact, default=str), _now(), run_id, token, candidate_id),
        )
        if cursor.rowcount != 1:
            row = connection.execute(
                "SELECT status FROM harness_runs WHERE id = ?", (run_id,)
            ).fetchone()
            raise CoordinationError(
                "Stale finalization completion was discarded",
                actual=row["status"] if row else "unknown", expected=["finalizing"],
            )


def fail_finalization(run_id: str, token: str, message: str) -> None:
    with _connection() as connection:
        connection.execute(
            """
            UPDATE harness_runs SET status = 'evaluation_accept',
                finalization_token = NULL, error_json = ?,
                version = version + 1, updated_at = ?
            WHERE id = ? AND status = 'finalizing' AND finalization_token = ?
            """,
            (json.dumps({"message": message}), _now(), run_id, token),
        )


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
