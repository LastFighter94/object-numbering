"""One database shared by everyone admitted to this plugin."""
import os
from datetime import timezone
from pathlib import Path

from flask import Flask, g, jsonify, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from backend.gipvision import IntegrationUnavailable, call, current_user, is_local_development
from backend.models import Note
from backend.numbering import create_registry
from backend.files import FileError, MAX_FILE_BYTES, MediaStore


def serialize_note(item):
    # SQLite returns naive datetimes; this application always stores UTC.
    created_at = item.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return {"id": item.id, "body": item.body, "completed": item.completed,
            "author_id": item.author_id, "author_name": item.author_name,
            "created_at": created_at.astimezone(timezone.utc).isoformat()}


def create_app(database=None):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_FILE_BYTES + 64 * 1024
    app.config["MAX_FORM_MEMORY_SIZE"] = 256 * 1024
    app.config["MAX_FORM_PARTS"] = 4
    filename = Path(database or os.environ.get("GIP_PLUGIN_DATABASE", "/data/plugin.sqlite")).resolve()
    engine = create_engine("sqlite:///" + str(filename), connect_args={"check_same_thread": False, "timeout": 5})
    app.extensions["database"] = engine
    files = MediaStore(filename.parent / "media")
    app.extensions["files"] = files

    app.register_blueprint(create_registry(engine))

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")

    @app.before_request
    def identify_user():
        if request.path.startswith("/api/"):
            g.current_user = current_user(with_permissions=False)
            if g.current_user.get("installation_id") and request.path.startswith(("/api/notes", "/api/files")):
                return jsonify(detail="Операция недоступна в корпоративном реестре."), 404

    @app.errorhandler(IntegrationUnavailable)
    def unavailable(error):
        return jsonify(detail=str(error)), error.status

    @app.errorhandler(FileError)
    def file_error(error):
        return jsonify(detail=str(error)), error.status

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(error):
        return jsonify(detail="Файл должен быть не больше 10 МиБ."), 413

    @app.get("/health")
    def health():
        with engine.connect() as connection:
            connection.execute(text("SELECT id, completed FROM notes LIMIT 0"))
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

    @app.get("/api/notes")
    def list_notes():
        with Session(engine) as session:
            notes = session.scalars(select(Note).order_by(Note.id.desc()).limit(100)).all()
            return jsonify(items=[serialize_note(item) for item in notes])

    @app.post("/api/notes")
    def add_note():
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return jsonify(detail="Ожидается объект с текстом пункта."), 400
        body = payload.get("body")
        if not isinstance(body, str) or not body.strip() or len(body) > 2000:
            return jsonify(detail="Введите текст длиной от 1 до 2000 символов."), 400
        with Session(engine) as session:
            item = Note(body=body.strip(), author_id=g.current_user["id"],
                        author_name=str(g.current_user.get("display_name") or g.current_user.get("name") or "Участник")[:200])
            session.add(item)
            session.commit()
            return jsonify(serialize_note(item)), 201

    @app.patch("/api/notes/<int:note_id>")
    def update_note(note_id):
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not payload:
            return jsonify(detail="Передайте текст или состояние пункта."), 400
        if set(payload) - {"body", "completed"}:
            return jsonify(detail="Неизвестные поля пункта."), 400
        if "body" in payload and (not isinstance(payload["body"], str) or not payload["body"].strip()
                                  or len(payload["body"]) > 2000):
            return jsonify(detail="Введите текст длиной от 1 до 2000 символов."), 400
        if "completed" in payload and not isinstance(payload["completed"], bool):
            return jsonify(detail="Некорректное состояние выполнения."), 400
        with Session(engine) as session:
            item = session.get(Note, note_id)
            if item is None:
                return jsonify(detail="Пункт не найден."), 404
            if item.author_id != g.current_user["id"]:
                return jsonify(detail="Изменить пункт может его автор."), 403
            if "body" in payload:
                item.body = payload["body"].strip()
            if "completed" in payload:
                item.completed = payload["completed"]
            session.commit()
            return jsonify(serialize_note(item))

    @app.delete("/api/notes/<int:note_id>")
    def delete_note(note_id):
        with Session(engine) as session:
            item = session.get(Note, note_id)
            if item is None:
                return jsonify(detail="Пункт не найден."), 404
            if item.author_id != g.current_user["id"]:
                return jsonify(detail="Удалить пункт может её автор."), 403
            session.delete(item)
            session.commit()
            return "", 204

    @app.get("/api/projects")
    def projects():
        return jsonify(call("v2_gip_vision_v2_projects_list", query={"page_size": "20"}))

    @app.get("/api/files")
    def list_files():
        return jsonify(items=files.list(), max_file_bytes=MAX_FILE_BYTES)

    @app.post("/api/files")
    def upload_file():
        uploads = list(request.files.items(multi=True))
        if len(uploads) != 1 or uploads[0][0] != "file" or request.form:
            return jsonify(detail="Выберите один файл для загрузки."), 400
        upload = uploads[0][1]
        return jsonify(files.save(upload.stream, upload.filename, g.current_user)), 201

    @app.get("/api/files/<file_id>/download")
    def download_file(file_id):
        metadata, source = files.open(file_id)
        try:
            response = send_file(source, as_attachment=True, download_name=metadata["name"],
                                 mimetype="application/octet-stream", max_age=0)
            response.content_length = metadata["size"]
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.call_on_close(source.close)
            return response
        except BaseException:
            source.close()
            raise

    @app.delete("/api/files/<file_id>")
    def delete_file(file_id):
        files.delete(file_id, g.current_user)
        return "", 204

    return app


app = create_app()
