import base64
import json
import sqlite3
from uuid import uuid4

import pytest
from flask import g
from sqlalchemy import event

from backend import gipvision
from test_app import application

COMPANIES = {
    71: {"name": "ООО Макетный меридиан", "installation": "demo-meridian", "admin": 701, "members": {
        701: "Анна Моделина", 702: "Борис Пробин", 703: "Ирина Макетова",
    }},
    82: {"name": "ООО Условный горизонт", "installation": "demo-horizon", "admin": 801, "members": {
        801: "Елена Черновая",
    }},
}
PROJECT = "f1c29187-110d-4c70-8b9b-0b6632f8caba"
ROUTE = "/api/numbering/"


def headers(company_id, viewer):
    company = COMPANIES[company_id]
    profile = {"id": viewer, "display_name": company["members"][viewer],
               "company_id": company_id, "installation_id": company["installation"]}
    return {"X-GIP-User": base64.urlsafe_b64encode(json.dumps(profile).encode()).decode(),
            "X-GIP-Context": f"test-context:{company_id}:{viewer}"}


@pytest.fixture
def broker(monkeypatch):
    monkeypatch.setenv("GIP_PLUGIN_RUNTIME", "1")
    denied = set()
    recorded = []

    class Stub:
        status = 200

        def request(self, method, path, *, body, headers):
            assert method == "POST"
            content = json.loads(body)
            recorded.append((path, content))
            if path == "/installation":
                self.result = None
                return
            _, company_id, viewer = content["context"].split(":")
            company_id, viewer = int(company_id), int(viewer)
            company = COMPANIES[company_id]
            route = content["path"]
            status = 200
            if route == f"/api/gip-vision/v2/companies/{company_id}/employees/":
                status = 200 if viewer == company["admin"] else 403
                data = {"count": len(company["members"]), "page": 1, "page_size": 1,
                        "results": [{"id": viewer, "display_name": company["members"][viewer]}]}
            elif route.startswith("/api/gip-vision/v2/projects/"):
                project = {"id": PROJECT, "project_name": "Вымышленное обследование маяка"}
                data = {"count": 1, "page": 1, "page_size": 20, "results": [project]} if route.endswith(
                    "/projects/") else project
                status = 403 if viewer in denied else 200
            else:
                pytest.fail(f"Unexpected operation {route}")
            self.result = {"status": status, "body": data}

        def getresponse(self):
            return self

        def read(self, limit):
            if self.result is None:
                company_id = g.current_user["company_id"]
                company = COMPANIES[company_id]
                result = {"company_id": company_id, "installation_id": company["installation"],
                          "installer_id": company["admin"], "total": len(company["members"]),
                          "members": [{"id": identifier, "name": name} for identifier, name in company["members"].items()]}
            else:
                result = self.result
            return json.dumps(result).encode()

        def close(self):
            pass

    monkeypatch.setattr(gipvision, "UnixHTTPConnection", lambda filename: Stub())
    return denied, recorded


def api(application, company_id, viewer):
    def send(method, route, body=None, status=200):
        response = application.test_client().open(ROUTE + route, method=method, json=body,
                                                  headers=headers(company_id, viewer))
        assert response.status_code == status, response.get_json()
        return response.get_json()
    return send


def rules(send, *, scope="employee", start=101, format="both"):
    return send("PUT", "settings", {"scope": scope, "start_number": start, "contract_format": format})


def upload(send, rows, status=201):
    return send("POST", "import", {"csv": "number;title;responsible_id;status\n" + rows}, status)


def object_payload(send, responsible, number, title="Макет покрытия", **extra):
    proposed = send("POST", "proposal", {"responsible_id": responsible})
    assert proposed["number"] == number
    return {"title": title, "responsible_id": responsible, "proposal_token": proposed["token"],
            "request_id": str(uuid4()), **extra}


def add_code(send, kind, name, code):
    return send("POST", "codes", {"kind": kind, "name": name, "code": code}, 201)["id"]


def test_preview_collision_and_retry_after_rules_change(application, broker):
    admin = api(application, 71, 701)
    anna = api(application, 71, 701)
    rules(admin)
    upload(admin, "101;Северная арка;701;open\n103;Склад макетов;701;open\n105;Обмер павильона;701;open\n"
                  "250;Пробный квартал;702;open\n106;Архив высот;702;closed\n900;Закрытая арка;701;closed")
    assert anna("POST", "proposal", {"responsible_id": 701})["number"] == 106
    request = object_payload(anna, 701, 106)
    saved = anna("POST", "objects", request, 201)
    assert saved["number"] == 107 and saved["status"] == "open"
    assert anna("POST", "objects", request) == saved
    rules(admin, scope="company", start=500, format="disabled")
    assert anna("POST", "proposal", {"responsible_id": 701})["number"] == 251
    assert anna("POST", "objects", request) == saved
    assert anna("PATCH", f"objects/{saved['id']}", {"status": "closed"})["number"] == 107
    assert {row["number"] for row in admin("GET", "state")["objects"]} == {101, 103, 105, 106, 107, 250, 900}


def test_contract_formats_and_installation_boundaries(application, broker):
    first = api(application, 71, 701)
    second = api(application, 82, 801)
    rules(first, start=106)
    obj = first("POST", "objects", object_payload(first, 701, 106), 201)
    contractor = add_code(first, "executor", "Бюро Юг", "БЮ")
    work = add_code(first, "work", "Обследование", "ОБ")
    draft = {"title": "Договор обследования", "object_id": obj["id"], "executor_id": contractor,
             "request_id": str(uuid4())}
    error = first("POST", "contracts", draft, 400)
    assert "код работ" in error["detail"]
    draft["work_id"] = work
    saved = first("POST", "contracts", draft, 201)
    assert saved["number"] == "106-БЮ-ОБ"
    first("PUT", f"codes/{work}", {"kind": "work", "name": "Эскиз", "code": "ЭСК"})
    assert first("POST", "contracts", draft) == saved
    rules(first, format="disabled")
    assert first("POST", "contracts", draft) == saved
    first("POST", "contracts", {**draft, "request_id": str(uuid4())}, 409)
    assert second("GET", "state")["objects"] == second("GET", "state")["codes"] == []
    rules(second, start=500, format="work")
    second_obj = second("POST", "objects", {"title": "Учебный корпус", "responsible_id": 801,
                                            "request_id": str(uuid4())}, 201)
    audit = add_code(second, "work", "Аудит", "АУД")
    assert second("POST", "contracts", {**draft, "object_id": second_obj["id"],
                                       "work_id": audit}, 201)["number"] == "500-АУД"
    second("POST", "contracts", {**draft, "work_id": audit, "request_id": str(uuid4())}, 404)
    second("POST", "contracts", {**draft, "object_id": second_obj["id"], "request_id": str(uuid4())}, 400)
    second("DELETE", f"codes/{work}", status=404)
    assert len(second("GET", "state")["contracts"]) == 1
    assert len(first("GET", "state")["contracts"]) == 1


def test_non_admin_visibility_and_project_denial(application, broker):
    denied, recorded = broker
    admin = api(application, 71, 701)
    boris = api(application, 71, 702)
    irina = api(application, 71, 703)
    rules(admin)
    upload(admin, "101;Северная арка;701;open\n102;Южная арка;702;open")
    assert [row["number"] for row in boris("GET", "state")["objects"]] == [102]
    assert irina("GET", "state")["objects"] == []
    boris("PUT", "settings", {"scope": "company", "start_number": 2, "contract_format": "work"}, 403)
    boris("POST", "codes", {"kind": "executor", "name": "Пробное бюро", "code": "ПБ"}, 403)
    upload(boris, "299;Склад;702;open", 403)
    hidden = admin("GET", "state")["objects"][0]
    boris("PATCH", f"objects/{hidden['id']}", {"status": "closed"}, 404)
    assert boris("GET", "projects/1")["results"][0]["id"] == PROJECT
    denied.add(702)
    boris("GET", "projects/1", status=403)
    draft = object_payload(boris, 702, 103, project_id=PROJECT)
    boris("POST", "objects", draft, 403)
    assert [row["number"] for row in boris("GET", "state")["objects"]] == [102]
    assert boris("POST", "objects", {**draft, "project_id": None}, 201)["number"] == 103
    denied.remove(702)
    linked = boris("POST", "objects", object_payload(boris, 702, 104, project_id=PROJECT), 201)
    assert linked["project_id"] == PROJECT
    assert any(body and body.get("context") == "test-context:71:702"
               and body.get("path") == f"/api/gip-vision/v2/projects/{PROJECT}/" for _, body in recorded)


def test_failed_registry_check_and_import_are_atomic(application, broker):
    admin = api(application, 71, 701)
    upload(admin, "101;Северная арка;701;open")
    upload(admin, "102;Южная арка;702;open\n101;Восточная арка;702;closed", 409)
    assert len(admin("GET", "state")["objects"]) == 1
    engine = application.extensions["database"]

    @event.listens_for(engine, "do_execute")
    def failed_read(cursor, statement, params, context):
        if "numbering_objects.number >=" in statement:
            raise sqlite3.OperationalError("simulated storage read failure")

    draft = object_payload(admin, 701, 102)
    try:
        assert "проверить реестр" in admin("POST", "objects", draft, 503)["detail"]
    finally:
        event.remove(engine, "do_execute", failed_read)
    assert len(admin("GET", "state")["objects"]) == 1
    assert admin("POST", "objects", draft, 201)["number"] == 102


def test_preview_is_bound_to_viewer_installation_and_responsible_employee(application, broker):
    anna = api(application, 71, 701)
    boris = api(application, 71, 702)
    second = api(application, 82, 801)
    draft = object_payload(anna, 701, 1)
    boris("POST", "objects", draft, 400)
    anna("POST", "objects", {**draft, "responsible_id": 702}, 400)
    second("POST", "objects", {**draft, "responsible_id": 801}, 400)
    anna("POST", "objects", {**draft, "proposal_token": draft["proposal_token"] + "x"}, 400)
    assert anna("GET", "state")["objects"] == []
    assert anna("POST", "objects", draft, 201)["number"] == 1
