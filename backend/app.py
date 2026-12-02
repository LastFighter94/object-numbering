"""One database shared by everyone admitted to this plugin."""
import os
from pathlib import Path

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge
from sqlalchemy import create_engine, event, text

from backend.gipvision import IntegrationUnavailable, current_user, is_local_development
from backend.numbering import create_registry


def create_app(database=None):
    app = Flask(__name__)
    # Allow for JSON escaping when importing a CSV of up to 2 MB.
    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024 + 64 * 1024
    filename = Path(database or os.environ.get("GIP_PLUGIN_DATABASE", "/data/plugin.sqlite")).resolve()
    engine = create_engine("sqlite:///" + str(filename), connect_args={"check_same_thread": False, "timeout": 5})
    app.extensions["database"] = engine

    app.register_blueprint(create_registry(engine))

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")

    @app.before_request
    def identify_user():
        if request.path.startswith("/api/"):
            g.current_user = current_user(with_permissions=False)

    @app.errorhandler(IntegrationUnavailable)
    def unavailable(error):
        return jsonify(detail=str(error)), error.status

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(error):
        return jsonify(detail="Размер запроса превышает допустимый предел."), 413

    @app.get("/health")
    def health():
        with engine.connect() as connection:
            connection.execute(text("SELECT tenant, start_number FROM numbering_settings LIMIT 0"))
            if not connection.execute(text("SELECT 1 FROM numbering_signature WHERE id = 1")).scalar():
                return jsonify(ok=False), 503
            connection.execute(text("SELECT id, number FROM numbering_objects LIMIT 0"))
            connection.execute(text("SELECT id, code FROM numbering_codes LIMIT 0"))
            connection.execute(text("SELECT id, number FROM numbering_contracts LIMIT 0"))
        return jsonify(ok=True)

    @app.get("/api/context")
    def context():
        # The local broker reserves id=0 for its offline example identity.
        # This is a UI hint only; application and broker permissions remain separate.
        offline = is_local_development() and g.current_user["id"] == 0
        return jsonify(user=g.current_user,
                       integration={"available": not offline, "mode": "offline" if offline else "connected"})

    return app


app = create_app()
