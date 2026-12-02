"""The SDK forwards only the active viewer's short-lived request context."""
import base64
import json

import pytest
from flask import Flask

from backend import gipvision


@pytest.fixture
def application(monkeypatch):
    monkeypatch.delenv("GIP_PLUGIN_DEV_BROKER", raising=False)
    monkeypatch.delenv("GIP_PLUGIN_RUNTIME", raising=False)
    return Flask(__name__)


class Response:
    def __init__(self, status=200, result=None):
        self.status = status
        self.result = result if result is not None else {"status": 200, "body": []}

    def read(self, limit):
        return json.dumps(self.result).encode()


class Connection:
    def __init__(self, response=None):
        self.response = response or Response()
        self.requests = []
        self.closed = False

    def request(self, method, path, *, body, headers):
        self.requests.append((method, path, json.loads(body), headers))

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


def viewer_headers(identifier):
    return {"X-GIP-Context": "viewer-request-" + str(identifier),
            "X-GIP-User": base64.urlsafe_b64encode(json.dumps({"id": identifier}).encode()).decode()}


def test_runtime_uses_each_viewer_and_ignores_local_author_broker(application, monkeypatch):
    monkeypatch.setenv("GIP_PLUGIN_RUNTIME", "1")
    monkeypatch.setenv("GIP_PLUGIN_DEV_BROKER", "http://127.0.0.1:9900")
    connections = []

    def platform_connection(filename):
        assert filename == "/runtime/broker.sock"
        connection = Connection()
        connections.append(connection)
        return connection

    monkeypatch.setattr(gipvision, "UnixHTTPConnection", platform_connection)
    monkeypatch.setattr(gipvision.http.client, "HTTPConnection", lambda *args, **kwargs: pytest.fail("Runtime contacted local author broker"))
    for identifier in [12, 34, 12]:
        with application.test_request_context(headers=viewer_headers(identifier)):
            assert gipvision.current_user()["id"] == identifier
            assert gipvision.api("/api/gip-vision/v2/projects/") == []
            sent = connections[-1].requests[0]
            assert sent == ("POST", "/broker", {
                "context": "viewer-request-" + str(identifier),
                "path": "/api/gip-vision/v2/projects/", "method": "GET", "query": {}, "body": None,
            }, {"Content-Type": "application/json"})
            assert connections[-1].closed


@pytest.mark.parametrize("response", [Response(status=403), Response(result={"status": 403, "body": {}})])
def test_runtime_denial_has_no_author_fallback(application, monkeypatch, response):
    monkeypatch.setenv("GIP_PLUGIN_RUNTIME", "1")
    monkeypatch.setenv("GIP_PLUGIN_DEV_BROKER", "http://127.0.0.1:9900")
    connection = Connection(response)
    monkeypatch.setattr(gipvision, "UnixHTTPConnection", lambda filename: connection)
    monkeypatch.setattr(gipvision.http.client, "HTTPConnection", lambda *args, **kwargs: pytest.fail("Authorization failure fell back to author"))
    with application.test_request_context(headers=viewer_headers(34)):
        with pytest.raises(gipvision.IntegrationUnavailable):
            gipvision.api("/api/gip-vision/v2/projects/")
    assert connection.closed
    assert len(connection.requests) == 1


def test_missing_context_rejects_display_header_before_connecting(application, monkeypatch):
    monkeypatch.setattr(gipvision, "UnixHTTPConnection", lambda *args: pytest.fail("Missing context reached broker"))
    headers = viewer_headers(12)
    del headers["X-GIP-Context"]
    with application.test_request_context(headers=headers):
        with pytest.raises(gipvision.IntegrationUnavailable):
            gipvision.current_user()
        with pytest.raises(gipvision.IntegrationUnavailable):
            gipvision.api("/api/gip-vision/v2/projects/")


def test_local_development_uses_only_explicit_loopback_broker(application, monkeypatch):
    monkeypatch.setenv("GIP_PLUGIN_DEV_BROKER", "http://127.0.0.1:9900")
    connection = Connection()
    def local_connection(host, port, *, timeout):
        assert (host, port, timeout) == ("127.0.0.1", 9900, 15)
        return connection
    monkeypatch.setattr(gipvision.http.client, "HTTPConnection", local_connection)
    monkeypatch.setattr(gipvision, "UnixHTTPConnection", lambda *args: pytest.fail("Local development reached runtime"))
    with application.test_request_context(headers=viewer_headers(12)):
        assert gipvision.api("/api/gip-vision/v2/projects/") == []
    assert connection.closed


@pytest.mark.parametrize("address", ["http://example.test:9900", "http://127.0.0.1", "http://127.0.0.1:bad",
                                     "http://author@127.0.0.1:9900", "http://127.0.0.1:9900/?account=author"])
def test_invalid_local_configuration_fails_closed(application, monkeypatch, address):
    monkeypatch.setenv("GIP_PLUGIN_DEV_BROKER", address)
    monkeypatch.setattr(gipvision.http.client, "HTTPConnection", lambda *args, **kwargs: pytest.fail("Invalid configuration connected"))
    with application.test_request_context(headers=viewer_headers(12)):
        with pytest.raises(gipvision.IntegrationUnavailable):
            gipvision.api("/api/gip-vision/v2/projects/")
