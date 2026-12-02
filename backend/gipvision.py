"""Request-scoped bridge to GIP VISION; no long-lived author access in the app."""
import base64
import http.client
import json
import os
import socket
from pathlib import Path
from urllib.parse import quote
from urllib.parse import urlsplit

from flask import g, request


class IntegrationUnavailable(Exception):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, filename):
        super().__init__("localhost", timeout=15)
        self.filename = filename

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.filename)


def current_user(company_id=None, *, with_permissions=True):
    """Gateway replaces this header after checking the caller's permission.

    This is display/application context, never authority for a public API call.
    The API broker independently verifies the opaque request context.
    """
    try:
        if not request.headers.get("X-GIP-Context"):
            raise ValueError
        encoded = request.headers.get("X-GIP-User", "")
        if len(encoded) > 8192:
            raise ValueError
        value = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        if not isinstance(value, dict) or isinstance(value.get("id"), bool) or not isinstance(value.get("id"), int):
            raise ValueError
        selected = company_id if company_id is not None else value.get("company_id")
        if selected is not None and with_permissions:
            cache = g.get("gip_permissions", {})
            g.gip_permissions = cache
            if selected not in cache:
                query = {"company_id": selected}
                rights = api("/api/gip-vision/v2/me/permissions/", query=query)
                while rights.get("next_after") is not None:
                    cursor = rights["next_after"]
                    if query.get("after") == cursor:
                        raise IntegrationUnavailable("Сервер повторил страницу прав.")
                    query["after"] = cursor
                    page = api("/api/gip-vision/v2/me/permissions/", query=query)
                    rights["projects"].update(page["projects"])
                    rights["next_after"] = page["next_after"]
                cache[selected] = rights
            value["permissions"] = cache[selected]
        return value
    except (ValueError, TypeError, UnicodeError):
        raise IntegrationUnavailable("Откройте приложение через GIP VISION или gipvision-cli dev.", 403) from None


def is_local_development():
    # The trusted runtime entrypoint sets this before importing plugin code.
    # Accidentally copied local settings must never select the author's broker.
    return os.environ.get("GIP_PLUGIN_RUNTIME") != "1" and bool(os.environ.get("GIP_PLUGIN_DEV_BROKER"))


def api(path, *, method="GET", query=None, body=None):
    context = request.headers.get("X-GIP-Context", "")
    if not context:
        raise IntegrationUnavailable("Контекст GIP VISION недоступен.")
    if is_local_development():
        try:
            target = urlsplit(os.environ["GIP_PLUGIN_DEV_BROKER"])
            if (target.scheme != "http" or target.hostname != "127.0.0.1" or target.path not in ("", "/")
                    or target.username or target.password or target.query or target.fragment or not target.port):
                raise ValueError
            connection = http.client.HTTPConnection(target.hostname, target.port, timeout=15)
        except ValueError:
            raise IntegrationUnavailable("Локальная интеграция не настроена.") from None
    else:
        connection = UnixHTTPConnection("/runtime/broker.sock")
    try:
        payload = json.dumps({"context": context, "path": path, "method": method, "query": query or {}, "body": body}).encode()
        connection.request("POST", "/broker", body=payload, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            status = 403 if response.status in (401, 403) else 503
            raise IntegrationUnavailable("Операция GIP VISION недоступна.", status)
        raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise IntegrationUnavailable("Ответ GIP VISION превышает допустимый размер.")
        result = json.loads(raw)
        if isinstance(result, dict) and isinstance(result.get("status"), int):
            if result["status"] >= 400:
                if result["status"] in (401, 403):
                    raise IntegrationUnavailable("У текущего пользователя нет доступа к этой операции.", 403)
                raise IntegrationUnavailable("Не удалось выполнить операцию GIP VISION.", 503)
            return result.get("body", result.get("data"))
        return result
    except (OSError, ValueError, http.client.HTTPException):
        raise IntegrationUnavailable("Интеграция GIP VISION временно недоступна.") from None
    finally:
        connection.close()


def call(operation, *, path_parameters=None, query=None, body=None):
    """Use the catalog generated by gipvision-cli api:sync, not private paths."""
    try:
        catalog = json.loads((Path(__file__).parent / "gipvision_operations.json").read_text())
        definition = catalog["operations"][operation]
        route = definition["path"]
        for key, value in (path_parameters or {}).items():
            route = route.replace("{" + key + "}", quote(str(value), safe=""))
        if "{" in route or "}" in route:
            raise KeyError
    except (OSError, ValueError, KeyError, TypeError):
        raise IntegrationUnavailable("Обновите клиент публичного API командой gipvision-cli api:sync.") from None
    return api(route, method=definition["method"], query=query, body=body)


def installation_snapshot(viewer):
    """Read the complete roster for this runtime. No company or user selector is accepted."""
    if is_local_development() and not viewer.get("installation_id"):
        return {"installation_id": "local", "company_id": 1, "installer_id": viewer["id"],
                "members": [{"id": viewer["id"], "name": viewer.get("display_name") or viewer.get("name") or "Разработчик"}], "total": 1}
    if not viewer.get("installation_id"):
        raise IntegrationUnavailable("Подключите плагин для компании.", 403)
    connection = UnixHTTPConnection("/runtime/broker.sock")
    try:
        connection.request("POST", "/installation", body=b"{}", headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise IntegrationUnavailable("Состав установки временно недоступен.")
        limit = 8 * 1024 * 1024
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError
        data = json.loads(raw)
        members = data["members"]
        if (data["installation_id"] != viewer["installation_id"] or data["company_id"] != viewer["company_id"]
                or type(data["installer_id"]) is not int or data["installer_id"] <= 0
                or not isinstance(members, list) or type(data["total"]) is not int or len(members) != data["total"]
                or any(type(row["id"]) is not int or row["id"] <= 0 or not isinstance(row["name"], str) for row in members)
                or len({row["id"] for row in members}) != len(members)):
            raise ValueError
        return data
    except (OSError, TypeError, KeyError, ValueError, http.client.HTTPException):
        raise IntegrationUnavailable("Не удалось получить полный состав установки.") from None
    finally:
        connection.close()
