from flask import Flask, jsonify, request

from .analysis_service import create_root_analysis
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
