from queue import Empty, Queue
from threading import Thread
from typing import Any, Dict

from flask import Flask, Response, jsonify, request

from .db import connect, read_database_config
from .canonical_service import preview_canonical_analysis
from .semantic_catalog import capability_description
from .artifact_engine import delete_child_artifact, filter_children
from .harness_engine import start_run
from .harness_service import (
    _run_and_result,
    create_harness_child,
    create_harness_root,
)


def create_app() -> Flask:
    app = Flask(__name__)

    def validation_error(error: ValueError):
        payload = {"message": str(error)}
        details = getattr(error, "details", None)
        if details:
            payload["diagnostics"] = details
        return jsonify(payload), 422

    def service_error(error: Exception):
        payload = {"message": str(error)}
        details = getattr(error, "details", None)
        if details:
            payload["diagnostics"] = details
        return jsonify(payload), 503

    def stream_run(run_id: str) -> Response:
        events: Queue[tuple[str, Dict[str, Any]]] = Queue()

        def worker() -> None:
            try:
                result = _run_and_result(
                    run_id,
                    on_progress=lambda payload: events.put(("progress", payload)),
                )
            except Exception as error:
                payload: Dict[str, Any] = {"message": str(error)}
                details = getattr(error, "details", None)
                if details:
                    payload["diagnostics"] = details
                events.put(("error", payload))
            else:
                events.put(("result", result))

        Thread(target=worker, daemon=True).start()

        def generate():
            while True:
                try:
                    name, payload = events.get(timeout=15)
                except Empty:
                    yield ": keepalive\n\n"
                    continue
                encoded = app.json.dumps(payload, separators=(",", ":"))
                yield f"event: {name}\ndata: {encoded}\n\n"
                if name in {"result", "error"}:
                    return

        return Response(
            generate(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/health")
    def health():
        try:
            with connect(read_database_config()) as connection:
                cursor = connection.cursor()
                cursor.execute("SELECT 1")
                cursor.fetchone()
                cursor.close()
            return jsonify({"status": "ok", "database": "connected"})
        except Exception as error:  # The response must explain local setup failures.
            return (
                jsonify(
                    {
                        "status": "error",
                        "database": "unavailable",
                        "message": str(error),
                    }
                ),
                503,
            )

    @app.post("/api/analyses/root")
    def root_analysis():
        body = request.get_json(silent=True) or {}
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return jsonify({"message": "A non-empty prompt is required"}), 400

        try:
            result = create_harness_root(prompt.strip())
            return jsonify(result)
        except ValueError as error:
            return validation_error(error)
        except Exception as error:
            return service_error(error)

    @app.post("/api/analyses/child")
    def child_analysis():
        body = request.get_json(silent=True) or {}
        root_artifact_id = body.get("rootArtifactId")
        prompt = body.get("prompt")
        selection = body.get("selection")
        if not isinstance(root_artifact_id, str) or not root_artifact_id:
            return jsonify({"message": "rootArtifactId is required"}), 400
        if not isinstance(prompt, str) or not prompt.strip():
            return jsonify({"message": "A non-empty prompt is required"}), 400

        try:
            return jsonify(
                create_harness_child(
                    root_artifact_id,
                    prompt.strip(),
                    selection,
                )
            )
        except ValueError as error:
            return validation_error(error)
        except Exception as error:
            return service_error(error)

    @app.post("/api/analyses/root/stream")
    def root_analysis_stream():
        body = request.get_json(silent=True) or {}
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return jsonify({"message": "A non-empty prompt is required"}), 400
        try:
            run_id = start_run("root", prompt.strip())
            return stream_run(run_id)
        except ValueError as error:
            return validation_error(error)
        except Exception as error:
            return service_error(error)

    @app.post("/api/analyses/child/stream")
    def child_analysis_stream():
        body = request.get_json(silent=True) or {}
        root_artifact_id = body.get("rootArtifactId")
        prompt = body.get("prompt")
        selection = body.get("selection")
        if not isinstance(root_artifact_id, str) or not root_artifact_id:
            return jsonify({"message": "rootArtifactId is required"}), 400
        if not isinstance(prompt, str) or not prompt.strip():
            return jsonify({"message": "A non-empty prompt is required"}), 400
        try:
            run_id = start_run(
                "child",
                prompt.strip(),
                root_artifact_id=root_artifact_id,
                selection=selection,
            )
            return stream_run(run_id)
        except ValueError as error:
            return validation_error(error)
        except Exception as error:
            return service_error(error)

    @app.post("/api/analyses/filter")
    def filter_analyses():
        body = request.get_json(silent=True) or {}
        root_artifact_id = body.get("rootArtifactId")
        selection = body.get("selection")
        if not isinstance(root_artifact_id, str) or not root_artifact_id:
            return jsonify({"message": "rootArtifactId is required"}), 400

        try:
            return jsonify(filter_children(root_artifact_id, selection))
        except ValueError as error:
            return validation_error(error)
        except Exception as error:
            return service_error(error)

    @app.delete("/api/analyses/<artifact_id>")
    def delete_analysis(artifact_id: str):
        try:
            return jsonify(delete_child_artifact(artifact_id))
        except ValueError as error:
            return validation_error(error)
        except Exception as error:
            return service_error(error)

    @app.post("/api/analyses/canonical/preview")
    def canonical_preview():
        body = request.get_json(silent=True) or {}
        root_artifact_id = body.get("rootArtifactId")
        plan = body.get("plan")
        if not isinstance(root_artifact_id, str) or not root_artifact_id:
            return jsonify({"message": "rootArtifactId is required"}), 400
        if not isinstance(plan, dict):
            return jsonify({"message": "plan is required"}), 400
        try:
            return jsonify(preview_canonical_analysis(root_artifact_id, plan))
        except ValueError as error:
            return validation_error(error)
        except Exception as error:
            return service_error(error)

    @app.get("/api/analyses/capabilities")
    def analysis_capabilities():
        return jsonify(capability_description())

    return app


app = create_app()


if __name__ == "__main__":
    read_database_config()
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True,
        use_reloader=False,
    )
