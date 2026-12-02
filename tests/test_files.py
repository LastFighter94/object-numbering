import errno
import io
import json
import re
from pathlib import Path

import pytest
from backend.app import create_app
from backend.files import FileError, MAX_FILE_BYTES, MediaStore, safe_filename
from test_app import application, identity


def upload(client, name="План команды.txt", content=b"team plan", user=1):
    with io.BytesIO(content) as source:
        response = client.post("/api/files", data={"file": (source, name)}, headers=identity(user))
    # Werkzeug's test client may spool the encoded multipart body to /tmp.
    # The application has already consumed it; do not retain it across tests.
    response.request.environ["wsgi.input"].close()
    return response


def test_files_persist_across_application_restart_and_are_shared(application):
    client = application.test_client()
    assert client.get("/api/files").status_code == 403
    created = upload(client)
    assert created.status_code == 201
    item = created.json
    assert re.fullmatch(r"[a-f0-9]{32}", item["id"])
    assert item["size"] == 9 and item["author_id"] == 1
    database = application.extensions["files"].root.parent / "plugin.sqlite"
    replacement = create_app(database)
    try:
        second = replacement.test_client()
        assert second.get("/api/files", headers=identity(2)).json["items"] == [item]
        route = f"/api/files/{item['id']}/download"
        assert second.get(route).status_code == 403
        response = second.get(route, headers=identity(2))
        assert response.data == b"team plan"
        assert response.headers["Content-Length"] == "9"
        assert response.headers["Content-Type"] == "application/octet-stream"
        assert response.headers["Content-Disposition"].startswith("attachment;")
        assert "filename*=UTF-8''" in response.headers["Content-Disposition"]
        assert response.headers["Cache-Control"] == "private, no-store"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        response.close()
        assert second.delete(f"/api/files/{item['id']}", headers=identity(2)).status_code == 403
        assert second.delete(f"/api/files/{item['id']}", headers=identity(1)).status_code == 204
        assert second.get(route, headers=identity(1)).status_code == 404
        assert second.get("/api/files", headers=identity(1)).json["items"] == []
    finally:
        replacement.extensions["database"].dispose()


def test_untrusted_name_is_display_metadata_and_cannot_control_storage(application):
    client = application.test_client()
    created = upload(client, "../../folder/<script>.txt", b"<script>alert(1)</script>")
    assert created.status_code == 201
    assert created.json["name"] == "<script>.txt"
    # MIME parsers differ in unquoting backslashes; test the raw helper separately.
    assert safe_filename("../../folder\\<script>.txt") == "<script>.txt"
    root = application.extensions["files"].root
    assert {path.name for path in root.iterdir()} == {".lock", created.json["id"]}
    content = root / created.json["id"] / "content"
    assert content.read_bytes() == b"<script>alert(1)</script>"
    for identifier in ["bad-id", "..", "%2e%2e", "a" * 33]:
        assert client.get(f"/api/files/{identifier}/download", headers=identity(1)).status_code == 404
    store = application.extensions["files"]
    item = store.save(io.BytesIO(b"x"), "bad\r\nname\x00.txt", {"id": 1})
    assert item["name"] == "badname.txt"


def test_symlinks_cannot_escape_media_storage(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_bytes(b"private")
    root = tmp_path / "media"
    root.symlink_to(outside, target_is_directory=True)
    store = MediaStore(root)
    with pytest.raises(FileError):
        store.save(io.BytesIO(b"test"), "file", {"id": 1})
    assert list(outside.iterdir()) == [outside / "secret"]
    root.unlink()
    root.mkdir()
    identifier = "a" * 32
    (root / identifier).symlink_to(outside, target_is_directory=True)
    with pytest.raises(FileError):
        store.open(identifier)
    (root / identifier).unlink()
    item = store.save(io.BytesIO(b"ok"), "file", {"id": 1})
    content = root / item["id"] / "content"
    content.unlink()
    content.symlink_to(outside / "secret")
    with pytest.raises(FileError):
        store.open(item["id"])
    assert (outside / "secret").read_bytes() == b"private"


def test_oversized_and_interrupted_streams_leave_no_partial_records(tmp_path):
    store = MediaStore(tmp_path / "media")

    class TooLarge:
        remaining = MAX_FILE_BYTES + 1

        def read(self, size):
            assert size <= 64 * 1024
            chunk = b"x" * min(size, self.remaining)
            self.remaining -= len(chunk)
            return chunk

    with pytest.raises(FileError) as failure:
        store.save(TooLarge(), "huge.bin", {"id": 1})
    assert failure.value.status == 413

    class DiskFull:
        def read(self, size):
            raise OSError(errno.ENOSPC, "disk full")

    with pytest.raises(FileError) as failure:
        store.save(DiskFull(), "partial.bin", {"id": 1})
    assert failure.value.status == 507
    assert store.list() == []
    assert {path.name for path in store.root.iterdir()} == {".lock"}


def test_empty_binary_exact_limit_and_export_stream_are_supported(tmp_path):
    store = MediaStore(tmp_path / "media")
    empty = store.save(io.BytesIO(b""), "empty.txt", {"id": 1})
    assert empty["size"] == 0
    generated = store.save(io.BytesIO(json.dumps({"processed": True}).encode()), "result.json", {"id": 2})
    metadata, source = store.open(generated["id"])
    with source:
        assert json.load(source) == {"processed": True}
    assert metadata["author_id"] == 2
    largest = store.save(io.BytesIO(b"x" * MAX_FILE_BYTES), "limit.bin", {"id": 1})
    assert largest["size"] == MAX_FILE_BYTES
    store.delete(largest["id"], {"id": 1})


def test_disk_full_during_write_preserves_previously_saved_files(tmp_path, monkeypatch):
    store = MediaStore(tmp_path / "media")
    existing = store.save(io.BytesIO(b"preserved"), "existing.bin", {"id": 1})

    def disk_full(descriptor):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr("backend.files.os.fsync", disk_full)
    with pytest.raises(FileError) as failure:
        store.save(io.BytesIO(b"partial upload"), "partial.bin", {"id": 1})
    assert failure.value.status == 507
    assert store.list() == [existing]
    assert {path.name for path in store.root.iterdir()} == {".lock", existing["id"]}


def test_upload_requires_one_file_and_request_size_is_bounded(application):
    client = application.test_client()
    assert client.post("/api/files", json={}, headers=identity(1)).status_code == 400
    assert client.post("/api/files", data={"file": [(io.BytesIO(b"a"), "a"), (io.BytesIO(b"b"), "b")]}, headers=identity(1)).status_code == 400
    response = client.post("/api/files", data=b"x" * (MAX_FILE_BYTES + 65537), content_type="multipart/form-data; boundary=unused", headers=identity(1))
    assert response.status_code == 413
    assert response.json["detail"] == "Файл должен быть не больше 10 МиБ."
    assert client.get("/api/files", headers=identity(1)).json["items"] == []


def test_multipart_parser_accepts_the_entire_file_limit(application):
    client = application.test_client()
    response = upload(client, "maximum.bin", b"x" * MAX_FILE_BYTES)
    assert response.status_code == 201
    assert response.json["size"] == MAX_FILE_BYTES
    assert client.delete(f"/api/files/{response.json['id']}", headers=identity(1)).status_code == 204


def test_unsupported_local_file_platform_keeps_checklist_available(application, monkeypatch):
    monkeypatch.setattr("backend.files.fcntl", None)
    client = application.test_client()
    assert client.get("/health").status_code == 200
    assert client.get("/api/notes", headers=identity(1)).status_code == 200
    response = client.get("/api/files", headers=identity(1))
    assert response.status_code == 503
    assert "macOS и Linux" in response.json["detail"]
