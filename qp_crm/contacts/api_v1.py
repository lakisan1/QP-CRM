"""Contacts (Imenik) endpoints on the public /api/v1 blueprint.

The contacts module is exposed through the same per-user Bearer keys as the
product API, but the key holder must carry the `contacts` module grant (or be
an admin). Requests are audited by the host api_v1 blueprint's after_request
hook. CSRF is not required because /api/v1 authenticates by Bearer header.
"""
from functools import wraps

from flask import g, jsonify, request, session

from qp_crm.pricing.api_v1 import api_v1
from qp_crm.services import contact_service
from qp_crm.shared.auth import (
    get_user_by_id, resolve_api_identity, user_has_module,
)
from qp_crm.shared.db import get_db
from qp_crm.shared.schema import CONTACT_KINDS, CONTACT_ROLES

_CONTACT_TEXT_FIELDS = (
    "first_name", "last_name", "jmbg", "pib", "mb", "account",
    "billing_address", "city", "postal_code", "country", "email",
    "phone", "job_title", "notes",
)
_LOCATION_TEXT_FIELDS = (
    "name", "address", "city", "postal_code", "country",
    "contact_name", "contact_phone", "notes",
)


def require_contacts_api_key(f):
    """Bearer API key or same-origin session with contacts-module access."""
    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            identity = resolve_api_identity(auth_header[7:])
            if identity is None:
                return _error("Invalid API key.", 403)
            g.api_key_kind = identity[0]
            g.api_key_username = identity[1]
            g.api_key_user_id = identity[2]
            g.audit_user_id = identity[2]
            g.audit_username = identity[1]
            g.audit_source = "api"
            if identity[0] == "user-denied":
                return _error("Invalid API key.", 403)
            user = get_user_by_id(identity[2])
            if user is None:
                return _error(
                    "API key holder is inactive. Issue a new key.", 403)
            if user["role"] != "admin" and not user_has_module(
                    identity[2], "contacts"):
                return _error(
                    "The API key holder has no contacts app access.", 403)
            return f(*args, **kwargs)
        user_id = session.get("user_id")
        if not user_id:
            return _error(
                "Missing Authorization header and no session. "
                "Use: Bearer <api_key>", 401)
        user = get_user_by_id(user_id)
        if user is None:
            return _error("Session user is inactive. Log in again.", 403)
        if user["role"] != "admin" and not user_has_module(
                user_id, "contacts"):
            return _error(
                "Your account has no contacts app access.", 403)
        g.api_key_kind = "user"
        g.api_key_username = user["username"]
        g.audit_user_id = user["id"]
        g.audit_username = user["username"]
        g.audit_source = "web"
        return f(*args, **kwargs)
    return decorated


def _error(message, status=400):
    return jsonify({"success": False, "error": message}), status


def _bool_arg(name, default=False):
    value = request.args.get(name)
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on", "da"}


def _int_arg(name, default, low, high):
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        value = default
    return max(low, min(value, high))


def _contact_roles_by_id(contact_ids):
    if not contact_ids:
        return {}
    placeholders = ",".join("?" for _ in contact_ids)
    conn = get_db()
    try:
        rows = conn.execute(
            f"SELECT contact_id, role FROM contact_roles "
            f"WHERE contact_id IN ({placeholders}) ORDER BY role;",
            tuple(contact_ids)).fetchall()
    finally:
        conn.close()
    grouped = {contact_id: [] for contact_id in contact_ids}
    for row in rows:
        grouped.setdefault(row["contact_id"], []).append(row["role"])
    return grouped


def _contact_base(row, roles=None):
    if roles is None:
        roles = row.get("roles") if hasattr(row, "get") else []
    return {
        "id": row["id"],
        "kind": row["kind"],
        "display_name": row["display_name"],
        "first_name": row["first_name"] or "",
        "last_name": row["last_name"] or "",
        "jmbg": row["jmbg"] or "",
        "pib": row["pib"] or "",
        "mb": row["mb"] or "",
        "account": row["account"] or "",
        "billing_address": row["billing_address"] or "",
        "city": row["city"] or "",
        "postal_code": row["postal_code"] or "",
        "country": row["country"] or "",
        "email": row["email"] or "",
        "phone": row["phone"] or "",
        "job_title": row["job_title"] or "",
        "notes": row["notes"] or "",
        "roles": list(roles or []),
        "created_at": row["created_at"],
        "archived": bool(row["archived"]),
    }


def _location_payload(row):
    return {
        "id": row["id"],
        "contact_id": row["contact_id"],
        "name": row["name"] or "",
        "address": row["address"] or "",
        "city": row["city"] or "",
        "postal_code": row["postal_code"] or "",
        "country": row["country"] or "",
        "contact_name": row["contact_name"] or "",
        "contact_phone": row["contact_phone"] or "",
        "notes": row["notes"] or "",
    }


def _document_payload(doc):
    return {
        "type": "offer" if doc["doc_type"] == "offer" else "rent_contract",
        "id": doc["id"],
        "number": doc["doc_number"],
        "date": doc["doc_date"],
        "client_name": doc["title_hint"],
    }


def _contact_detail(contact):
    payload = _contact_base(contact, contact.get("roles") if hasattr(contact, "get") else [])
    payload["locations"] = [
        _location_payload(row)
        for row in contact_service.list_contact_locations(contact["id"])
    ]
    payload["documents"] = [
        _document_payload(doc)
        for doc in contact_service.linked_documents(contact["id"])
    ]
    return payload


def _json_object():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")
    return data


def _text(value, field):
    if value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    raise ValueError(f"Field '{field}' must be a string.")


def _parse_contact_fields(data, existing=None, clear_kind=None):
    fields = {}
    if existing is not None:
        for field in _CONTACT_TEXT_FIELDS:
            fields[field] = existing.get(field) or ""
    for field in _CONTACT_TEXT_FIELDS:
        if field in data:
            fields[field] = _text(data[field], field)
    if clear_kind == "person":
        fields["pib"] = fields["mb"] = fields["account"] = ""
    elif clear_kind == "company":
        fields["first_name"] = fields["last_name"] = fields["jmbg"] = ""
    if existing is not None:
        fields["user_id"] = existing.get("user_id")
    return fields


def _parse_roles(data, absent_default):
    if "roles" not in data:
        return absent_default
    value = data.get("roles")
    if value is None:
        values = []
    elif isinstance(value, str):
        values = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        values = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("roles must be an array of role names.")
            values.extend(
                part.strip() for part in item.split(",") if part.strip())
    else:
        raise ValueError("roles must be an array of role names.")
    unknown = sorted({value for value in values if value not in CONTACT_ROLES})
    if unknown:
        raise ValueError(
            "Unknown role(s): " + ", ".join(unknown) + ". Allowed: "
            + ", ".join(CONTACT_ROLES) + ".")
    return sorted(set(values))


def _parse_kind(value, fallback):
    if value is None:
        return fallback
    value = str(value).strip()
    if value not in CONTACT_KINDS:
        raise ValueError(
            "kind must be one of: " + ", ".join(CONTACT_KINDS) + ".")
    return value


def _parse_location_fields(data, existing=None):
    fields = {field: "" for field in _LOCATION_TEXT_FIELDS}
    if existing is not None:
        for field in _LOCATION_TEXT_FIELDS:
            fields[field] = existing[field] or ""
    for field in _LOCATION_TEXT_FIELDS:
        if field in data:
            fields[field] = _text(data[field], field)
    if not fields.get("name"):
        raise ValueError("name is required for a location.")
    return fields


def _get_location(contact_id, location_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM contact_locations "
            "WHERE id = ? AND contact_id = ?;",
            (location_id, contact_id)).fetchone()
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Contacts
# --------------------------------------------------------------------------

@api_v1.route("/contacts")
@require_contacts_api_key
def list_contacts_api():
    search = (request.args.get("search") or "").strip()
    kind = (request.args.get("kind") or "").strip() or None
    if kind is not None and kind not in CONTACT_KINDS:
        return _error(
            "kind must be one of: " + ", ".join(CONTACT_KINDS) + ".")
    roles = []
    for raw in request.args.getlist("role"):
        for part in raw.split(","):
            part = part.strip()
            if part:
                if part not in CONTACT_ROLES:
                    return _error(
                        "Unknown role: " + part + ". Allowed: "
                        + ", ".join(CONTACT_ROLES) + ".")
                roles.append(part)
    roles = sorted(set(roles)) or None
    country = (request.args.get("country") or "").strip() or None
    include_archived = _bool_arg("include_archived", False)
    page = _int_arg("page", 1, 1, 10**9)
    per_page = _int_arg("per_page", 25, 1, 100)

    rows, total = contact_service.list_contacts(
        include_archived=include_archived, search=search, roles=roles,
        kind=kind, country=country, page=page, per_page=per_page)
    rows = [dict(row) for row in rows]
    roles_by_contact = _contact_roles_by_id([row["id"] for row in rows])
    contacts = [
        _contact_base(row, roles_by_contact.get(row["id"], []))
        for row in rows
    ]
    total_pages = (total + per_page - 1) // per_page if total else 0
    return jsonify({
        "success": True,
        "data": contacts,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
        },
    })


@api_v1.route("/contacts", methods=["POST"])
@require_contacts_api_key
def create_contact_api():
    try:
        data = _json_object()
        kind = _parse_kind(data.get("kind"), "company")
        display_name = _text(data.get("display_name"), "display_name")
        if not display_name:
            raise ValueError("display_name is required.")
        roles = _parse_roles(data, [])
        fields = _parse_contact_fields(data, clear_kind=kind)
    except ValueError as exc:
        return _error(str(exc))
    ok, result = contact_service.create_contact(
        display_name, kind=kind, roles=roles, fields=fields)
    if not ok:
        return _error(result, 409 if "već postoji" in result else 400)
    contact = contact_service.get_contact(result)
    return jsonify({"success": True, "data": _contact_detail(contact)}), 201


@api_v1.route("/contacts/<int:contact_id>")
@require_contacts_api_key
def get_contact_api(contact_id):
    contact = contact_service.get_contact(contact_id)
    if contact is None:
        return _error(f"Contact with id {contact_id} not found.", 404)
    return jsonify({"success": True, "data": _contact_detail(contact)})


@api_v1.route("/contacts/<int:contact_id>", methods=["PUT", "PATCH"])
@require_contacts_api_key
def update_contact_api(contact_id):
    contact = contact_service.get_contact(contact_id)
    if contact is None:
        return _error(f"Contact with id {contact_id} not found.", 404)
    try:
        data = _json_object()
        kind = (_parse_kind(data.get("kind"), contact["kind"])
                if "kind" in data else contact["kind"])
        display_name = (_text(data.get("display_name"), "display_name")
                        if "display_name" in data
                        else contact["display_name"])
        if not display_name:
            raise ValueError("display_name is required.")
        roles = _parse_roles(data, None)
        fields = _parse_contact_fields(
            data, existing=contact,
            clear_kind=kind if "kind" in data else None)
    except ValueError as exc:
        return _error(str(exc))
    ok, result = contact_service.update_contact(
        contact_id, display_name, kind=kind, roles=roles, fields=fields)
    if not ok:
        if "ne postoji" in result.lower():
            status = 404
        elif "već postoji" in result:
            status = 409
        else:
            status = 400
        return _error(result, status)
    contact = contact_service.get_contact(contact_id)
    return jsonify({"success": True, "data": _contact_detail(contact)})


@api_v1.route("/contacts/<int:contact_id>/archive", methods=["POST"])
@require_contacts_api_key
def archive_contact_api(contact_id):
    contact = contact_service.get_contact(contact_id)
    if contact is None:
        return _error(f"Contact with id {contact_id} not found.", 404)
    contact_service.set_contact_archived(contact_id, True)
    contact = contact_service.get_contact(contact_id)
    return jsonify({"success": True, "data": _contact_detail(contact)})


@api_v1.route("/contacts/<int:contact_id>/unarchive", methods=["POST"])
@require_contacts_api_key
def unarchive_contact_api(contact_id):
    contact = contact_service.get_contact(contact_id)
    if contact is None:
        return _error(f"Contact with id {contact_id} not found.", 404)
    contact_service.set_contact_archived(contact_id, False)
    contact = contact_service.get_contact(contact_id)
    return jsonify({"success": True, "data": _contact_detail(contact)})


# --------------------------------------------------------------------------
# Extra locations
# --------------------------------------------------------------------------

@api_v1.route("/contacts/<int:contact_id>/locations")
@require_contacts_api_key
def list_contact_locations_api(contact_id):
    contact = contact_service.get_contact(contact_id)
    if contact is None:
        return _error(f"Contact with id {contact_id} not found.", 404)
    return jsonify({
        "success": True,
        "data": {
            "contact_id": contact_id,
            "main_address": {
                "address": contact["billing_address"] or "",
                "city": contact["city"] or "",
                "postal_code": contact["postal_code"] or "",
                "country": contact["country"] or "",
            },
            "locations": [
                _location_payload(row)
                for row in contact_service.list_contact_locations(contact_id)
            ],
        },
    })


@api_v1.route("/contacts/<int:contact_id>/locations", methods=["POST"])
@require_contacts_api_key
def create_contact_location_api(contact_id):
    contact = contact_service.get_contact(contact_id)
    if contact is None:
        return _error(f"Contact with id {contact_id} not found.", 404)
    try:
        data = _json_object()
        fields = _parse_location_fields(data)
    except ValueError as exc:
        return _error(str(exc))
    ok, result = contact_service.create_contact_location(
        contact_id, fields["name"], address=fields["address"],
        city=fields["city"], contact_name=fields["contact_name"],
        contact_phone=fields["contact_phone"], notes=fields["notes"],
        postal_code=fields["postal_code"], country=fields["country"])
    if not ok:
        return _error(result)
    row = _get_location(contact_id, result)
    return jsonify({"success": True, "data": _location_payload(row)}), 201


@api_v1.route(
    "/contacts/<int:contact_id>/locations/<int:location_id>")
@require_contacts_api_key
def get_contact_location_api(contact_id, location_id):
    row = _get_location(contact_id, location_id)
    if row is None:
        return _error(f"Location with id {location_id} not found.", 404)
    return jsonify({"success": True, "data": _location_payload(row)})


@api_v1.route(
    "/contacts/<int:contact_id>/locations/<int:location_id>",
    methods=["PUT", "PATCH"])
@require_contacts_api_key
def update_contact_location_api(contact_id, location_id):
    row = _get_location(contact_id, location_id)
    if row is None:
        return _error(f"Location with id {location_id} not found.", 404)
    try:
        data = _json_object()
        fields = _parse_location_fields(data, existing=row)
    except ValueError as exc:
        return _error(str(exc))
    ok, message = contact_service.update_contact_location(
        location_id, fields["name"], address=fields["address"],
        city=fields["city"], contact_name=fields["contact_name"],
        contact_phone=fields["contact_phone"], notes=fields["notes"],
        postal_code=fields["postal_code"], country=fields["country"])
    if not ok:
        return _error(message)
    row = _get_location(contact_id, location_id)
    return jsonify({"success": True, "data": _location_payload(row)})


@api_v1.route(
    "/contacts/<int:contact_id>/locations/<int:location_id>",
    methods=["DELETE"])
@require_contacts_api_key
def delete_contact_location_api(contact_id, location_id):
    row = _get_location(contact_id, location_id)
    if row is None:
        return _error(f"Location with id {location_id} not found.", 404)
    ok, message = contact_service.delete_contact_location(
        location_id, contact_id=contact_id)
    if not ok:
        status = 409 if "povezana" in message else 400
        return _error(message, status)
    return jsonify({
        "success": True,
        "data": {"id": location_id, "deleted": True},
    })
