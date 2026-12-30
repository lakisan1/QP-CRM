"""Contacts (Imenik) on the public /api/v1 API."""
import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.services import contact_service
from qp_crm.shared.auth import (
    delete_user_api_key,
    get_db,
    get_user_modules,
    issue_user_api_key,
    set_user_modules,
)

PREFIX = "ZZAPI"


@pytest.fixture(scope="module", autouse=True)
def _initialized_db(temp_db):
    yield


@pytest.fixture(autouse=True)
def _clean():
    conn = get_db()

    def wipe():
        conn.execute("DELETE FROM equipment WHERE name_snapshot LIKE ?;",
                     (PREFIX + "%",))
        conn.execute("DELETE FROM stock_movements WHERE note LIKE ?;",
                     (PREFIX + "%",))
        conn.execute(
            "DELETE FROM contact_locations WHERE contact_id IN "
            "(SELECT id FROM contacts WHERE display_name LIKE ?);",
            (PREFIX + "%",))
        conn.execute(
            "DELETE FROM contact_roles WHERE contact_id IN "
            "(SELECT id FROM contacts WHERE display_name LIKE ?);",
            (PREFIX + "%",))
        conn.execute(
            "DELETE FROM contact_duplicate_ignores WHERE contact_a IN "
            "(SELECT id FROM contacts WHERE display_name LIKE ?) "
            "OR contact_b IN (SELECT id FROM contacts "
            "WHERE display_name LIKE ?);",
            (PREFIX + "%", PREFIX + "%"))
        conn.execute("DELETE FROM contacts WHERE display_name LIKE ?;",
                     (PREFIX + "%",))
        conn.commit()

    wipe()
    try:
        yield
    finally:
        wipe()
        conn.close()


def _user_id(username):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM users WHERE username = ?;", (username,)).fetchone()
    conn.close()
    return row["id"]


@pytest.fixture
def admin_key():
    raw, key_id = issue_user_api_key(_user_id("admin"), "contacts API tests")
    yield raw
    delete_user_api_key(key_id)


def _bearer(key):
    return {"Authorization": f"Bearer {key}"}


def _contact(name, kind="company", roles=("client",), **fields):
    ok, contact_id = contact_service.create_contact(
        PREFIX + name, kind=kind, roles=roles, fields=fields)
    assert ok, contact_id
    return contact_id


def _get(client, key, path):
    return client.get(path, headers=_bearer(key))


def _post(client, key, path, payload=None):
    return client.post(path, headers=_bearer(key), json=payload)


def _put(client, key, path, payload):
    return client.put(path, headers=_bearer(key), json=payload)


def _locations(client, key, contact_id):
    return _get(
        client, key, f"/api/v1/contacts/{contact_id}/locations").get_json()


def test_list_search_filter_and_pagination(admin_key):
    c1 = _contact("Alpha", roles=("supplier",), city="Beograd",
                  pib="ZZAPI-1001", mb="ZZAPI-MB-1")
    c2 = _contact("Beta", kind="person", roles=("supplier",),
                  first_name="Beta", last_name="Osoba")
    c3 = _contact("Gamma")
    contact_service.set_contact_archived(c3, True)
    client = app.test_client()

    resp = _get(client, admin_key,
                "/api/v1/contacts?search=" + PREFIX + "&per_page=1&page=1")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert len(body["data"]) == 1
    assert body["pagination"]["per_page"] == 1
    assert body["pagination"]["total"] == 2
    assert body["pagination"]["total_pages"] == 2

    by_role = _get(
        client, admin_key,
        "/api/v1/contacts?search=" + PREFIX + "&role=supplier").get_json()
    assert {c["id"] for c in by_role["data"]} == {c1, c2}

    people = _get(
        client, admin_key,
        "/api/v1/contacts?search=" + PREFIX + "&kind=person").get_json()
    assert [c["id"] for c in people["data"]] == [c2]
    assert people["data"][0]["roles"] == ["supplier"]

    with_archived = _get(
        client, admin_key,
        "/api/v1/contacts?search=" + PREFIX
        + "&include_archived=1&per_page=50").get_json()
    assert {c["id"] for c in with_archived["data"]} == {c1, c2, c3}
    assert [c["archived"] for c in with_archived["data"]
            if c["id"] == c3] == [True]

    assert _get(
        client, admin_key, "/api/v1/contacts?kind=spaceship").status_code == 400
    assert _get(
        client, admin_key, "/api/v1/contacts?role=spaceship").status_code == 400


def test_create_get_and_duplicate_pib(admin_key):
    client = app.test_client()
    resp = _post(client, admin_key, "/api/v1/contacts", {
        "display_name": PREFIX + " Created",
        "kind": "company",
        "roles": ["client"],
        "pib": "ZZAPI-2001",
        "mb": "ZZAPI-MB-2",
        "city": "Novi Sad",
        "notes": "hello",
        "user_id": 99999,
    })
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    contact_id = data["id"]
    assert data["display_name"] == PREFIX + " Created"
    assert data["roles"] == ["client"]
    assert data["city"] == "Novi Sad"
    assert data["locations"] == []
    assert data["documents"] == []

    assert _get(
        client, admin_key, f"/api/v1/contacts/{contact_id}").status_code == 200
    duplicate = _post(client, admin_key, "/api/v1/contacts", {
        "display_name": PREFIX + " Duplicate",
        "pib": "ZZAPI-2001",
    })
    assert duplicate.status_code == 409
    assert _post(client, admin_key, "/api/v1/contacts", {}).status_code == 400
    assert _post(client, admin_key, "/api/v1/contacts", {
        "display_name": PREFIX + " Bad Kind", "kind": "spaceship",
    }).status_code == 400
    assert _post(client, admin_key, "/api/v1/contacts", {
        "display_name": PREFIX + " Bad Role", "roles": ["spaceship"],
    }).status_code == 400
    assert _post(client, admin_key, "/api/v1/contacts", {
        "display_name": PREFIX + " Two Roles", "roles": ["client", "supplier"],
    }).status_code == 400


def test_update_is_partial_and_can_change_kind(admin_key):
    contact_id = _contact(
        "Update", roles=("client",), pib="ZZAPI-3001",
        mb="ZZAPI-MB-3", city="Beograd", email="old@example.test")
    client = app.test_client()

    resp = _put(client, admin_key, f"/api/v1/contacts/{contact_id}", {
        "phone": "060/111-222",
        "notes": None,
    })
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["display_name"] == PREFIX + "Update"
    assert data["roles"] == ["client"]
    assert data["pib"] == "ZZAPI-3001"
    assert data["phone"] == "060/111-222"
    assert data["notes"] == ""

    resp = _put(client, admin_key, f"/api/v1/contacts/{contact_id}", {
        "roles": ["supplier"],
        "email": "new@example.test",
    })
    data = resp.get_json()["data"]
    assert data["roles"] == ["supplier"]
    assert data["email"] == "new@example.test"

    resp = client.patch(
        f"/api/v1/contacts/{contact_id}", headers=_bearer(admin_key),
        json={"kind": "person"})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["kind"] == "person"
    assert data["pib"] == ""
    assert data["mb"] == ""
    assert data["roles"] == ["supplier"]

    assert _put(client, admin_key, f"/api/v1/contacts/{contact_id}", {
        "display_name": "   ",
    }).status_code == 400
    assert _put(client, admin_key, f"/api/v1/contacts/{contact_id}", {
        "roles": ["spaceship"],
    }).status_code == 400


def test_archive_and_unarchive(admin_key):
    contact_id = _contact("Archive")
    client = app.test_client()

    resp = _post(client, admin_key,
                 f"/api/v1/contacts/{contact_id}/archive", {})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["archived"] is True
    assert contact_service.get_contact(contact_id)["archived"] == 1
    assert _get(
        client, admin_key,
        "/api/v1/contacts?search=" + PREFIX).get_json()["data"] == []

    resp = _post(client, admin_key,
                 f"/api/v1/contacts/{contact_id}/unarchive", {})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["archived"] is False
    assert [c["id"] for c in _get(
        client, admin_key,
        "/api/v1/contacts?search=" + PREFIX).get_json()["data"]] == [contact_id]


def test_locations_crud_and_referenced_location_guard(admin_key):
    contact_id = _contact("Locations", billing_address="Glavna 1",
                          city="Beograd")
    client = app.test_client()
    base = f"/api/v1/contacts/{contact_id}/locations"

    resp = _post(client, admin_key, base, {
        "name": "Magacin",
        "address": "Magacinska 2",
        "city": "Zemun",
        "postal_code": "11080",
        "country": "Srbija",
        "contact_name": "Pera",
        "contact_phone": "060/333",
        "notes": "sporedna",
    })
    assert resp.status_code == 201
    location = resp.get_json()["data"]
    location_id = location["id"]
    assert location["name"] == "Magacin"

    listing = _locations(client, admin_key, contact_id)
    assert listing["success"] is True
    assert listing["data"]["main_address"]["address"] == "Glavna 1"
    assert listing["data"]["locations"][0]["id"] == location_id

    resp = _put(client, admin_key, f"{base}/{location_id}", {
        "city": "Novi Sad",
    })
    assert resp.status_code == 200
    assert resp.get_json()["data"]["name"] == "Magacin"
    assert resp.get_json()["data"]["city"] == "Novi Sad"
    assert resp.get_json()["data"]["address"] == "Magacinska 2"

    assert _get(client, admin_key, f"{base}/{location_id}").status_code == 200
    assert _put(client, admin_key, f"{base}/{location_id}", {
        "name": "   ",
    }).status_code == 400

    resp = client.delete(f"{base}/{location_id}",
                         headers=_bearer(admin_key))
    assert resp.status_code == 200
    assert resp.get_json()["data"]["deleted"] is True
    assert _locations(
        client, admin_key, contact_id)["data"]["locations"] == []

    resp = _post(client, admin_key, base, {"name": "U upotrebi"})
    assert resp.status_code == 201
    used_id = resp.get_json()["data"]["id"]
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO equipment "
            "(name_snapshot, since_date, custodian_type, contact_location_id) "
            "VALUES (?, '2026-12-26', 'warehouse', ?);",
            (PREFIX + " roba", used_id))
        conn.commit()
    finally:
        conn.close()
    resp = client.delete(f"{base}/{used_id}",
                         headers=_bearer(admin_key))
    assert resp.status_code == 409
    assert _locations(
        client, admin_key, contact_id)["data"]["locations"][0]["id"] == used_id


def test_bearer_key_requires_contacts_grant_and_is_audited():
    uid = _user_id("offer")
    original = get_user_modules(uid)
    raw, key_id = issue_user_api_key(uid, "contacts grant probe")
    client = app.test_client()
    try:
        set_user_modules(uid, ["pricing"])
        assert _get(client, raw, "/api/v1/contacts").status_code == 403

        set_user_modules(uid, ["contacts"])
        assert _get(client, raw, "/api/v1/contacts").status_code == 200
        conn = get_db()
        row = conn.execute(
            "SELECT * FROM api_audit ORDER BY id DESC LIMIT 1;").fetchone()
        conn.close()
        assert row["path"] == "/api/v1/contacts"
        assert row["username"] == "offer"
        assert row["kind"] == "user"
    finally:
        set_user_modules(uid, original)
        delete_user_api_key(key_id)


def test_api_requires_authentication():
    client = app.test_client()
    assert client.get("/api/v1/contacts").status_code == 401
    assert client.get(
        "/api/v1/contacts",
        headers=_bearer("not-a-real-key")).status_code == 403


def test_session_fallback_requires_contacts_grant():
    uid = _user_id("offer")
    original = get_user_modules(uid)
    try:
        set_user_modules(uid, ["contacts"])
        client = login_client(app.test_client(), "offer")
        assert client.get("/api/v1/contacts").status_code == 200
    finally:
        set_user_modules(uid, original)


def test_openapi_lists_contacts():
    client = app.test_client()
    spec = client.get("/api/v1/openapi.json").get_json()
    assert "/api/v1/contacts" in spec["paths"]
    assert "/api/v1/contacts/{contact_id}/locations" in spec["paths"]
    assert "Contact" in spec["components"]["schemas"]
    assert "ContactLocation" in spec["components"]["schemas"]
