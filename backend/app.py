from flask import Flask, jsonify, request

from .analysis_service import (
    create_child_analysis,
    create_child_analysis_from_prompt,
    create_root_analysis,
    filter_child_analyses,
)
from .db import connect, read_database_config


def create_app() -> Flask:
    app = Flask(__name__)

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
            result = create_root_analysis(prompt)
            return jsonify(result)
        except ValueError as error:
            return jsonify({"message": str(error)}), 422
        except Exception as error:
            return jsonify({"message": str(error)}), 503

    @app.post("/api/analyses/tools")
    def tool_analysis():
        body = request.get_json(silent=True) or {}
        root_artifact_id = body.get("rootArtifactId")
        tool_id = body.get("toolId")
        selection = body.get("selection")
        if not isinstance(root_artifact_id, str) or not root_artifact_id:
            return jsonify({"message": "rootArtifactId is required"}), 400
        if not isinstance(tool_id, str) or not tool_id:
            return jsonify({"message": "toolId is required"}), 400

        try:
            return jsonify(
                create_child_analysis(root_artifact_id, tool_id, selection)
            )
        except ValueError as error:
            return jsonify({"message": str(error)}), 422
        except Exception as error:
            return jsonify({"message": str(error)}), 503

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
                create_child_analysis_from_prompt(
                    root_artifact_id,
                    prompt.strip(),
                    selection,
                )
            )
        except ValueError as error:
            return jsonify({"message": str(error)}), 422
        except Exception as error:
            return jsonify({"message": str(error)}), 503

    @app.post("/api/analyses/filter")
    def filter_analyses():
        body = request.get_json(silent=True) or {}
        root_artifact_id = body.get("rootArtifactId")
        selection = body.get("selection")
        if not isinstance(root_artifact_id, str) or not root_artifact_id:
            return jsonify({"message": "rootArtifactId is required"}), 400

        try:
            return jsonify(filter_child_analyses(root_artifact_id, selection))
        except ValueError as error:
            return jsonify({"message": str(error)}), 422
        except Exception as error:
            return jsonify({"message": str(error)}), 503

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
