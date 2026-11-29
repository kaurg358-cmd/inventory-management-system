"""Flask application factory and WSGI entrypoint."""

from __future__ import annotations

from flask import Flask, jsonify, request

from config import Config
from database.db import DatabaseError, db
from models.entities import ValidationError
from routes.api_routes import api_bp
from routes.auth_routes import auth_bp
from routes.web_routes import web_bp
from seed_data.seed import seed_if_empty
from services.alert_service import get_alert_summary
from services.auth_service import ensure_csrf_token, get_current_user, verify_csrf_token

def create_app(test_config: dict | None = None) -> Flask:
    import os

    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
        if "SQLITE_DB_PATH" in test_config:
            os.environ["SQLITE_DB_PATH"] = str(test_config["SQLITE_DB_PATH"])
            Config.SQLITE_DB_PATH = str(test_config["SQLITE_DB_PATH"])

    db.init_schema(force=bool(test_config))
    if Config.AUTO_SEED_DEMO and not (test_config and test_config.get("SKIP_AUTO_SEED")):
        seed_if_empty()

    app.register_blueprint(auth_bp)
    app.register_blueprint(web_bp)
    app.register_blueprint(api_bp)

    @app.before_request
    def _csrf_and_db_guard():
        db.init_schema()
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
            if not verify_csrf_token():
                return jsonify({"error": "Invalid or missing CSRF token."}), 403
        return None

    @app.context_processor
    def _inject_template_globals():
        user = get_current_user()
        alert_summary = {"total_active": 0}
        if user:
            try:
                alert_summary = get_alert_summary()
            except Exception:
                alert_summary = {"total_active": 0}
        return {
            "current_user": user,
            "csrf_token": ensure_csrf_token(),
            "alert_badge_count": alert_summary.get("total_active", 0),
            "db_backend": db.get_backend_name(),
            "ephemeral_warning": db.is_ephemeral_warning(),
        }

    @app.errorhandler(ValidationError)
    def _handle_validation_error(exc: ValidationError):
        msg = str(exc)
        status = 409 if "already exists" in msg.lower() or "cannot delete" in msg.lower() else 400
        return jsonify({"error": msg}), status

    @app.errorhandler(DatabaseError)
    def _handle_db_error(exc: DatabaseError):
        return jsonify({"error": "Database integrity error.", "detail": str(exc) if app.debug else ""}), 400

    @app.errorhandler(404)
    def _handle_404(_exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Resource not found."}), 404
        return ("Page not found", 404)

    @app.errorhandler(500)
    def _handle_500(_exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": "An internal server error occurred."}), 500
        return ("Internal server error", 500)

    return app

app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
