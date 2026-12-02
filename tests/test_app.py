import base64
import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from backend.app import create_app

ROOT = Path(__file__).resolve().parents[1]

def identity(identifier):
    return {"X-GIP-User": base64.urlsafe_b64encode(json.dumps({"id": identifier, "display_name": "User " + str(identifier)}).encode()).decode().rstrip("="),
            "X-GIP-Context": "request-context-" + str(identifier)}

@pytest.fixture
def application(tmp_path, monkeypatch):
    database = tmp_path / "plugin.sqlite"
    monkeypatch.setenv("GIP_PLUGIN_DATABASE", str(database))
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    app = create_app(database)
    app.config["TESTING"] = True
    yield app
    app.extensions["database"].dispose()

def test_shared_database_and_author_permissions(application):
    client = application.test_client()
    assert client.get("/health").status_code == 200
    assert client.get("/api/notes").status_code == 403
    response = client.post("/api/notes", json={"body": "Shared note"}, headers=identity(1))
    assert response.status_code == 201
    assert response.json["completed"] is False
    identifier = response.json["id"]
    assert client.get("/api/notes", headers=identity(2)).json["items"][0]["body"] == "Shared note"
    assert client.patch(f"/api/notes/{identifier}", json={"completed": True}).status_code == 403
    for payload in [{"body": "Another user's edit"}, {"completed": True}]:
        assert client.patch(f"/api/notes/{identifier}", json=payload, headers=identity(2)).status_code == 403
    assert client.get("/api/notes", headers=identity(2)).json["items"][0]["completed"] is False
    assert client.delete(f"/api/notes/{identifier}", headers=identity(2)).status_code == 403
    assert client.delete(f"/api/notes/{identifier}", headers=identity(1)).status_code == 204

def test_upgrade_preserves_existing_shared_data(tmp_path, monkeypatch):
    database = tmp_path / "upgrade.sqlite"
    monkeypatch.setenv("GIP_PLUGIN_DATABASE", str(database))
    config = Config(str(ROOT / "alembic.ini"))
    # Advance this baseline after a published release; never edit a published revision.
    command.upgrade(config, "0001")
    with sqlite3.connect(database) as connection:
        connection.execute("INSERT INTO notes(body,author_id,author_name,created_at) VALUES(?,?,?,?)",
                           ("Preserved", 1, "First author", "2026-01-01T00:00:00"))
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT body,author_id,author_name,created_at,completed FROM notes").fetchall() == [
            ("Preserved", 1, "First author", "2026-01-01T00:00:00", 0),
        ]
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    app = create_app(database)
    try:
        client = app.test_client()
        note = client.get("/api/notes", headers=identity(1)).json["items"][0]
        assert note["completed"] is False
        assert note["created_at"] == "2026-01-01T00:00:00+00:00"
        assert client.patch(f"/api/notes/{note['id']}", json={"completed": True}, headers=identity(1)).status_code == 200
        command.upgrade(config, "head")
        assert client.get("/api/notes", headers=identity(2)).json["items"][0]["completed"] is True
    finally:
        app.extensions["database"].dispose()

def test_context_is_request_scoped(application):
    client = application.test_client()
    assert client.get("/api/context", headers=identity(1)).json["user"]["id"] == 1
    assert client.get("/api/context", headers=identity(2)).json["user"]["id"] == 2
    assert client.get("/api/context").status_code == 403
    assert client.get("/api/context", headers={"X-GIP-User": identity(1)["X-GIP-User"]}).status_code == 403


def test_invalid_note_input_is_rejected(application):
    client = application.test_client()
    for value in [[], ["text"], {"body": ""}, {"body": " "}, {"body": "x" * 2001}, {"body": 42}]:
        assert client.post("/api/notes", json=value, headers=identity(1)).status_code == 400
    assert client.get("/api/notes", headers=identity(1)).json["items"] == []


def test_author_can_edit_and_toggle_without_replacing_other_fields(application):
    client = application.test_client()
    original = client.post("/api/notes", json={"body": "Original"}, headers=identity(1)).json
    assert original["created_at"].endswith("+00:00")
    route = f"/api/notes/{original['id']}"
    edited = client.patch(route, json={"body": "  Updated  "}, headers=identity(1))
    assert edited.status_code == 200
    assert edited.json == {**original, "body": "Updated"}
    completed = client.patch(route, json={"completed": True}, headers=identity(1))
    assert completed.status_code == 200
    assert completed.json == {**original, "body": "Updated", "completed": True}
    assert client.get("/api/notes", headers=identity(2)).json["items"] == [completed.json]
    reopened = client.patch(route, json={"body": "Next step", "completed": False}, headers=identity(1))
    assert reopened.json == {**original, "body": "Next step"}


def test_invalid_patches_do_not_change_the_record(application):
    client = application.test_client()
    original = client.post("/api/notes", json={"body": "Unchanged"}, headers=identity(1)).json
    route = f"/api/notes/{original['id']}"
    invalid = [None, [], ["text"], "text", {}, {"body": ""}, {"body": " "}, {"body": "x" * 2001},
               {"body": 42}, {"body": None}, {"completed": 1}, {"completed": "false"}, {"completed": None},
               {"body": "Must not persist", "completed": 0}, {"body": "Must not persist", "author_id": 2},
               {"unknown": True}]
    for payload in invalid:
        assert client.patch(route, json=payload, headers=identity(1)).status_code == 400
    assert client.patch(route, data='{"body":', content_type="application/json", headers=identity(1)).status_code == 400
    assert client.get("/api/notes", headers=identity(1)).json["items"] == [original]
    assert client.patch("/api/notes/999999", json={"completed": True}, headers=identity(1)).status_code == 404


def test_integration_hint_requires_both_local_broker_and_offline_identity(application, monkeypatch):
    client = application.test_client()
    monkeypatch.delenv("GIP_PLUGIN_RUNTIME", raising=False)
    monkeypatch.delenv("GIP_PLUGIN_DEV_BROKER", raising=False)
    assert client.get("/api/context", headers=identity(0)).json["integration"] == {
        "available": True, "mode": "connected",
    }
    monkeypatch.setenv("GIP_PLUGIN_DEV_BROKER", "http://127.0.0.1:1")
    assert client.get("/api/context", headers=identity(0)).json["integration"] == {
        "available": False, "mode": "offline",
    }
    assert client.get("/api/context", headers=identity(1)).json["integration"] == {
        "available": True, "mode": "connected",
    }
    created = client.post("/api/notes", json={"body": "Local item"}, headers=identity(0))
    assert created.status_code == 201
    route = f"/api/notes/{created.json['id']}"
    assert client.patch(route, json={"completed": True}, headers=identity(0)).status_code == 200
    assert client.patch(route, json={"body": "Forbidden"}, headers=identity(1)).status_code == 403
    monkeypatch.setenv("GIP_PLUGIN_RUNTIME", "1")
    assert client.get("/api/context", headers=identity(0)).json["integration"] == {
        "available": True, "mode": "connected",
    }


def test_upgrade_from_completed_checklist_opens_empty_registry(tmp_path, monkeypatch):
    database = tmp_path / "previous.sqlite"
    monkeypatch.setenv("GIP_PLUGIN_DATABASE", str(database))
    config = Config(str(ROOT / "alembic.ini"))
    command.upgrade(config, "0002")
    with sqlite3.connect(database) as connection:
        connection.execute("INSERT INTO notes(body,completed,author_id,author_name,created_at) VALUES(?,?,?,?,?)",
                           ("Старый пункт", 1, 21, "Арсений Тестов", "2026-01-01T00:00:00"))
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT body,completed FROM notes").fetchall() == [("Старый пункт", 1)]
        for table in ("numbering_objects", "numbering_contracts", "numbering_settings", "numbering_codes"):
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
