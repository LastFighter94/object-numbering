"""Company registry and atomic number assignment."""
import csv
import io
import re
from contextlib import contextmanager
from hashlib import sha256
from uuid import UUID

from flask import Blueprint, g, jsonify, request
from itsdangerous import BadData, URLSafeSerializer
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.gipvision import IntegrationUnavailable, call, installation_snapshot, is_local_development
from backend.models import NumberingCode, NumberingSettings, NumberingSignature, RegistryContract, RegistryObject

DEFAULT_SETTINGS = {"scope": "company", "start_number": 1, "contract_format": "object"}
FORMATS = {"disabled": (), "object": (), "executor": ("executor",), "work": ("work",),
           "both": ("executor", "work")}
CODE_LABELS = {"executor": "код исполнителя", "work": "код работ"}
MAX_NUMBER = 999_999_999_999
IMPORT_FIELDS = ["number", "title", "responsible_id", "status"]


class RegistryError(Exception):
    def __init__(self, detail, status=400):
        super().__init__(detail)
        self.status = status


def payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise RegistryError("Передайте данные формы.")
    return data


def required_text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise RegistryError(f"Заполните поле «{label}» (до {limit} символов).")
    return value.strip()


def positive_number(value):
    if type(value) is not int or not 1 <= value <= MAX_NUMBER:
        raise RegistryError(f"Номер должен быть целым числом от 1 до {MAX_NUMBER}.")
    return value


def uuid_value(value, label):
    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise RegistryError(f"Некорректное поле «{label}».") from None


def fields(item, names):
    return {name: getattr(item, name) for name in names.split()}


def object_data(item):
    return fields(item, "id number title responsible_id status project_id")


def contract_data(item):
    return fields(item, "id number title object_id")


def code_data(item):
    return fields(item, "id kind name code")


def settings(session):
    item = session.get(NumberingSettings, g.tenant)
    return fields(item, "scope start_number contract_format") if item else DEFAULT_SETTINGS.copy()


def proposal(session, responsible_id):
    policy = settings(session)
    query = select(func.max(RegistryObject.number)).where(
        RegistryObject.tenant == g.tenant, RegistryObject.status == "open")
    if policy["scope"] == "employee":
        query = query.where(RegistryObject.responsible_id == responsible_id)
    greatest = session.scalar(query)
    return positive_number(greatest + 1 if greatest is not None else policy["start_number"])


def proposal_signer(session):
    secret = session.get(NumberingSignature, 1)
    if secret is None:
        raise RegistryError("Не удалось проверить реестр. Повторите действие.", 503)
    return URLSafeSerializer(secret.secret, salt="object-number-proposal", signer_kwargs={"digest_method": sha256})


def proposed_number(session, token, responsible):
    if token is None:
        return proposal(session, responsible)
    if isinstance(token, str) and len(token) <= 1024:
        try:
            tenant, viewer, employee, number = proposal_signer(session).loads(token)
        except (BadData, ValueError, TypeError):
            pass
        else:
            if (tenant, viewer, employee) == (g.tenant, g.current_user["id"], responsible):
                return positive_number(number)
    raise RegistryError("Повторите расчёт номера объекта.")


def next_free(session, candidate):
    occupied = session.scalars(select(RegistryObject.number).where(
        RegistryObject.tenant == g.tenant, RegistryObject.number >= candidate
    ).order_by(RegistryObject.number))
    for number in occupied:
        if number > candidate:
            break
        candidate += 1
    return positive_number(candidate)


def scoped(model):
    return select(model).where(model.tenant == g.tenant)


def accessible_objects():
    query = scoped(RegistryObject)
    if not g.registry_admin:
        viewer = g.current_user["id"]
        query = query.where(or_(RegistryObject.author_id == viewer, RegistryObject.responsible_id == viewer))
    return query


def existing_request(session, model, key):
    return session.scalar(scoped(model).where(model.author_id == g.current_user["id"], model.request_id == key))


def members():
    # The snapshot is authoritative for assignments. A failed read leaves the registry intact.
    snapshot = installation_snapshot(g.current_user)
    return {member["id"]: member["name"] for member in snapshot["members"]}


def validate_responsible(identifier, roster):
    if type(identifier) is not int or identifier not in roster:
        raise RegistryError("Выберите ответственного из списка сотрудников установки.")
    return identifier


def require_admin():
    if not g.registry_admin:
        raise RegistryError("Действие доступно администратору компании.", 403)


def create_registry(engine):
    registry = Blueprint("numbering", __name__, url_prefix="/api/numbering")

    @contextmanager
    def write():
        # Acquire SQLite's write reservation before checking any number or retry key.
        with Session(engine) as session:
            session.execute(text("BEGIN IMMEDIATE"))
            yield session
            session.commit()

    @registry.before_request
    def select_installation():
        viewer = g.current_user
        company = viewer.get("company_id")
        installation = viewer.get("installation_id")
        if is_local_development() and company is None and installation is None:
            g.tenant = "local"
            g.registry_admin = True
            return
        if type(company) is not int or company <= 0 or not (
            (type(installation) is int and installation > 0) or
            (isinstance(installation, str) and 0 < len(installation) <= 100)
        ):
            raise RegistryError("Подключите плагин для своей компании.", 403)
        g.tenant = f"{company}:{installation}"
        g.registry_admin = False
        # The catalog documents employee listing as an administrator-only operation.
        try:
            call("v2_gip_vision_v2_companies_employees_list", path_parameters={"company_id": company},
                 query={"page_size": "1"})
        except IntegrationUnavailable:
            return
        g.registry_admin = True

    @registry.errorhandler(RegistryError)
    def invalid(error):
        return jsonify(detail=str(error)), error.status

    @registry.errorhandler(IntegrityError)
    def conflict(error):
        return jsonify(detail="Сохранение отменено. Проверьте, нет ли повторяющихся номеров или кодов."), 409

    @registry.errorhandler(SQLAlchemyError)
    def database_unavailable(error):
        return jsonify(detail="Не удалось проверить реестр. Повторите действие."), 503

    @registry.get("/state")
    def state():
        try:
            roster = members()
            roster_error = None
        except IntegrationUnavailable as error:
            roster = {}
            roster_error = str(error)
        with Session(engine) as session:
            visible = accessible_objects()
            objects = session.scalars(visible.order_by(RegistryObject.number)).all()
            object_ids = visible.with_only_columns(RegistryObject.id)
            contracts = session.scalars(scoped(RegistryContract).where(
                RegistryContract.object_id.in_(object_ids)).order_by(RegistryContract.id.desc())).all()
            codes = session.scalars(scoped(NumberingCode).order_by(NumberingCode.kind, NumberingCode.name)).all()
            return jsonify(
                admin=g.registry_admin, settings=settings(session), roster_error=roster_error,
                employees=[{"id": identifier, "name": name} for identifier, name in roster.items()],
                objects=[object_data(item) for item in objects], contracts=[contract_data(item) for item in contracts],
                codes=[code_data(item) for item in codes],
            )

    @registry.get("/projects/<int:page>")
    def projects(page):
        return jsonify(call("v2_gip_vision_v2_projects_list", query={"page_size": "20", "page": str(page)}))

    @registry.post("/proposal")
    def propose():
        identifier = validate_responsible(payload().get("responsible_id"), members())
        with Session(engine) as session:
            number = proposal(session, identifier)
            token = proposal_signer(session).dumps([g.tenant, g.current_user["id"], identifier, number])
            return jsonify(number=number, token=token)

    @registry.post("/objects")
    def create_object():
        data = payload()
        key = uuid_value(data.get("request_id"), "идентификатор запроса")
        with Session(engine) as session:
            existing = existing_request(session, RegistryObject, key)
            if existing is not None:
                return jsonify(object_data(existing))
        title = required_text(data.get("title"), "Название объекта", 200)
        responsible = validate_responsible(data.get("responsible_id"), members())
        project_id = data.get("project_id")
        if project_id is not None:
            project_id = uuid_value(project_id, "проект GIP VISION")
            project = call("v2_gip_vision_v2_projects_retrieve", path_parameters={"project_id": project_id})
            if not isinstance(project, dict) or project.get("id") != project_id:
                raise RegistryError("Не удалось подтвердить доступ к проекту GIP VISION.", 403)
        with write() as session:
            existing = existing_request(session, RegistryObject, key)
            if existing is not None:
                return jsonify(object_data(existing))
            item = RegistryObject(
                tenant=g.tenant, author_id=g.current_user["id"], request_id=key, title=title,
                responsible_id=responsible, status="open", project_id=project_id,
                number=next_free(session, proposed_number(session, data.get("proposal_token"), responsible)),
            )
            session.add(item)
            session.flush()
            return jsonify(object_data(item)), 201

    @registry.patch("/objects/<int:identifier>")
    def update_status(identifier):
        status = payload().get("status")
        if status not in ("open", "closed"):
            raise RegistryError("Выберите статус объекта.")
        with write() as session:
            item = session.scalar(accessible_objects().where(RegistryObject.id == identifier))
            if item is None:
                raise RegistryError("Объект не найден.", 404)
            item.status = status
            return jsonify(object_data(item))

    @registry.put("/settings")
    def save_settings():
        require_admin()
        data = payload()
        scope, contract_format = data.get("scope"), data.get("contract_format")
        if scope not in ("company", "employee") or not isinstance(contract_format, str) or contract_format not in FORMATS:
            raise RegistryError("Выберите режим нумерации объектов и формат договоров.")
        data = {"scope": scope, "start_number": positive_number(data.get("start_number")),
                "contract_format": contract_format}
        with write() as session:
            session.merge(NumberingSettings(tenant=g.tenant, **data))
        return jsonify(data)

    @registry.post("/import")
    def import_objects():
        require_admin()
        source = payload().get("csv")
        if not isinstance(source, str) or not source or len(source) > 2_000_000:
            raise RegistryError("Выберите CSV размером до 2 МБ.")
        roster = members()
        objects, numbers = [], set()
        try:
            reader = csv.DictReader(io.StringIO(source.removeprefix("\ufeff"), newline=""), delimiter=";", strict=True)
            if reader.fieldnames != IMPORT_FIELDS:
                raise RegistryError("Заголовок CSV должен быть number;title;responsible_id;status.")
            for row in reader:
                try:
                    if None in row or None in row.values() or len(objects) == 5000:
                        raise ValueError
                    number = positive_number(int(row["number"]))
                    responsible = validate_responsible(int(row["responsible_id"]), roster)
                    title = required_text(row["title"], "Название объекта", 200)
                    status = row["status"].strip()
                    if status not in ("open", "closed"):
                        raise RegistryError("Статус должен быть open или closed.")
                    if number in numbers:
                        raise RegistryError(f"Номер {number} повторяется в файле.")
                except (ValueError, RegistryError) as error:
                    detail = str(error) if isinstance(error, RegistryError) else "Проверьте поля и лимит в 5000 строк."
                    raise RegistryError(f"Строка {reader.line_num}. {detail}") from None
                numbers.add(number)
                objects.append(RegistryObject(tenant=g.tenant, number=number, title=title,
                                              author_id=g.current_user["id"], responsible_id=responsible, status=status))
        except csv.Error:
            raise RegistryError("Проверьте формат CSV.") from None
        if not objects:
            raise RegistryError("В CSV нет объектов.")
        with write() as session:
            session.add_all(objects)
        return jsonify(imported=len(objects)), 201

    @registry.post("/codes")
    @registry.put("/codes/<int:identifier>")
    def save_code(identifier=None):
        require_admin()
        data = payload()
        kind = data.get("kind")
        if not isinstance(kind, str) or kind not in CODE_LABELS:
            raise RegistryError("Выберите справочник.")
        name = required_text(data.get("name"), "Название", 100)
        code = required_text(data.get("code"), "Код", 20)
        if not re.fullmatch(r"[^\W_]+", code):
            raise RegistryError("В коде допустимы только буквы и цифры.")
        with write() as session:
            if identifier is None:
                item = NumberingCode(tenant=g.tenant, kind=kind, name=name, code=code)
                session.add(item)
                session.flush()
                return jsonify(code_data(item)), 201
            item = session.scalar(scoped(NumberingCode).where(NumberingCode.id == identifier, NumberingCode.kind == kind))
            if item is None:
                raise RegistryError("Код не найден.", 404)
            item.name, item.code = name, code
            return jsonify(code_data(item))

    @registry.delete("/codes/<int:identifier>")
    def delete_code(identifier):
        require_admin()
        with write() as session:
            item = session.scalar(scoped(NumberingCode).where(NumberingCode.id == identifier))
            if item is None:
                raise RegistryError("Код не найден.", 404)
            session.delete(item)
        return "", 204

    @registry.post("/contracts")
    def create_contract():
        data = payload()
        key = uuid_value(data.get("request_id"), "идентификатор запроса")
        with write() as session:
            existing = existing_request(session, RegistryContract, key)
            if existing is not None:
                return jsonify(contract_data(existing))
            policy = settings(session)["contract_format"]
            if policy == "disabled":
                raise RegistryError("Нумерация договоров выключена.", 409)
            identifier = data.get("object_id")
            if type(identifier) is not int or not 1 <= identifier <= MAX_NUMBER:
                raise RegistryError("Выберите объект.")
            obj = session.scalar(accessible_objects().where(RegistryObject.id == identifier))
            if obj is None:
                raise RegistryError("Объект не найден.", 404)
            parts = [str(obj.number)]
            for kind in FORMATS[policy]:
                code_id = data.get(f"{kind}_id")
                code = None
                if type(code_id) is int and 0 < code_id <= MAX_NUMBER:
                    code = session.scalar(scoped(NumberingCode).where(
                        NumberingCode.id == code_id, NumberingCode.kind == kind))
                if code is None:
                    raise RegistryError(f"Выберите {CODE_LABELS[kind]}.")
                parts.append(code.code)
            item = RegistryContract(tenant=g.tenant, object_id=obj.id, author_id=g.current_user["id"],
                                    request_id=key, title=required_text(data.get("title"), "Название договора", 200),
                                    number="-".join(parts))
            session.add(item)
            session.flush()
            return jsonify(contract_data(item)), 201

    return registry
