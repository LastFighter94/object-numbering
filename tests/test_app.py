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


def test_context_is_request_scoped(application):
    client = application.test_client()
    assert client.get("/health").status_code == 200
    assert client.get("/api/context", headers=identity(1)).json["user"]["id"] == 1
    assert client.get("/api/context", headers=identity(2)).json["user"]["id"] == 2
    assert client.get("/api/context").status_code == 403
    assert client.get("/api/context", headers={"X-GIP-User": identity(1)["X-GIP-User"]}).status_code == 403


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
