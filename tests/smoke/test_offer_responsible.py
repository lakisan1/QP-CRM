"""Offer owner: mandatory "Zaduženi za ponudu" (2026-12-30 user request).

The owner is an active directory PERSON holding the employee or
external_collaborator role. The field is informational, required by default
(Admin -> Offer Settings can turn it off), and old offers may still have no
owner until they are edited or bulk-assigned from Admin.
"""

import uuid

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import contact_service
from qp_crm.shared.db import get_db


PREFIX = "ZZ-RESP"


def _set_required(value):
    conn = get_db()
    conn.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) "
        "VALUES ('offer_responsible_required', ?);",
        (value,),
    )
    conn.commit()
    conn.close()


def _form(offer_number, **extra):
    data = {
        "offer_number": offer_number,
        "date": "2026-12-30",
        "client_name": f"{PREFIX} Kupac",
        "client_address": "Testna 1",
        "client_email": "test@example.com",
        "client_phone": "060/000-000",
        "client_pib": "100000001",
        "client_mb": "20000001",
        "country": "Srbija",
        "currency": "EUR",
        "exchange_rate": "1",
        "discount_percent": "0",
        "special_discount_percent": "0",
        "third_discount_percent": "0",
        "vat_percent": "20",
        "payment_terms": "",
        "delivery_terms": "",
        "validity_days": "10",
        "notes": "",
        "napomena": "",
    }
    data.update(extra)
    return data


def _post(client, path, data, ajax=False):
    data = dict(data)
    data["_csrf_token"] = csrf_token_for(client)
    headers = {"X-Requested-With": "XMLHttpRequest"} if ajax else {}
    return client.post(path, data=data, headers=headers)


def _cleanup(cid):
    conn = get_db()
    conn.execute(
        "DELETE FROM offer_items WHERE offer_id IN "
        "(SELECT id FROM offers WHERE client_name LIKE ? "
        "OR responsible_contact_id = ?);",
        (f"{PREFIX}%", cid),
    )
    conn.execute(
        "DELETE FROM offers WHERE client_name LIKE ? "
        "OR responsible_contact_id = ?;",
        (f"{PREFIX}%", cid),
    )
    conn.execute("DELETE FROM contact_roles WHERE contact_id = ?;", (cid,))
    conn.execute("DELETE FROM contacts WHERE id = ?;", (cid,))
    conn.commit()
    conn.close()


@pytest.fixture
def employee():
    ok, cid = contact_service.create_contact(
        f"{PREFIX} Zaposleni", kind="person", roles=("employee",))
    assert ok
    yield cid
    _cleanup(cid)


@pytest.fixture
def mandatory_on():
    _set_required("true")
    yield


def _new_offer_post(client, offer_number, responsible_id=None):
    data = _form(offer_number)
    if responsible_id is not None:
        data["responsible_contact_id"] = str(responsible_id)
    return _post(client, "/offer/offers/new", data)


def test_required_owner_is_enforced_for_new_offers(offer_client, mandatory_on):
    number = f"{PREFIX}-{uuid.uuid4().hex[:8]}"
    response = _new_offer_post(offer_client, number)
    assert response.status_code == 200
    assert "Zaduženi za ponudu je obavezan." in response.get_data(as_text=True)
    conn = get_db()
    assert conn.execute(
        "SELECT COUNT(*) FROM offers WHERE offer_number = ?;", (number,)
    ).fetchone()[0] == 0
    conn.close()


def test_default_setting_is_required_when_row_is_missing(offer_client):
    conn = get_db()
    conn.execute(
        "DELETE FROM global_settings WHERE key = 'offer_responsible_required';")
    conn.commit()
    conn.close()
    number = f"{PREFIX}-{uuid.uuid4().hex[:8]}"
    response = _new_offer_post(offer_client, number)
    assert response.status_code == 200
    assert "Zaduženi za ponudu je obavezan." in response.get_data(as_text=True)


def test_valid_employee_can_be_assigned(offer_client, mandatory_on, employee):
    number = f"{PREFIX}-{uuid.uuid4().hex[:8]}"
    response = _new_offer_post(offer_client, number, responsible_id=employee)
    assert response.status_code == 302, response.get_data(as_text=True)[:300]
    conn = get_db()
    row = conn.execute(
        "SELECT responsible_contact_id FROM offers WHERE offer_number = ?;",
        (number,),
    ).fetchone()
    conn.close()
    assert row["responsible_contact_id"] == employee


def test_ineligible_contact_is_rejected(offer_client, mandatory_on):
    ok, cid = contact_service.create_contact(
        f"{PREFIX} Samo klijent", kind="person", roles=("client",))
    assert ok
    try:
        number = f"{PREFIX}-{uuid.uuid4().hex[:8]}"
        response = _new_offer_post(
            offer_client, number, responsible_id=cid)
        assert response.status_code == 200
        assert "mora biti zaposleni ili spoljni saradnik" in (
            response.get_data(as_text=True))
    finally:
        _cleanup(cid)


def test_offer_musterija_picker_lists_only_clients(offer_client):
    ok, cid = contact_service.create_contact(
        f"{PREFIX} Dobavljač", kind="company", roles=("supplier",))
    assert ok
    try:
        html = offer_client.get("/offer/offers/new").get_data(as_text=True)
        assert f'value="{cid}"' not in html
    finally:
        _cleanup(cid)


def test_owner_can_be_left_empty_when_setting_is_off(offer_client):
    _set_required("false")
    number = f"{PREFIX}-{uuid.uuid4().hex[:8]}"
    response = _new_offer_post(offer_client, number)
    assert response.status_code == 302
    conn = get_db()
    row = conn.execute(
        "SELECT responsible_contact_id FROM offers WHERE offer_number = ?;",
        (number,),
    ).fetchone()
    conn.close()
    assert row["responsible_contact_id"] is None


def test_recently_used_people_are_first_in_the_picker():
    ok, older = contact_service.create_contact(
        f"{PREFIX} Stariji", kind="person", roles=("employee",))
    ok, newer = contact_service.create_contact(
        f"{PREFIX} Noviji", kind="person", roles=("employee",))
    assert ok
    conn = get_db()
    for cid, offer_date in ((older, "2026-01-01"), (newer, "2026-12-15")):
        conn.execute(
            "INSERT INTO offers (offer_number, date, client_name, "
            "responsible_contact_id) VALUES (?, ?, ?, ?);",
            (f"{PREFIX}-RECENT-{cid}", offer_date, f"{PREFIX} Kupac", cid),
        )
    conn.commit()
    conn.close()
    try:
        choices = contact_service.offer_responsible_choices(recent_first=True)
        ids = [choice_id for choice_id, _ in choices]
        assert ids.index(newer) < ids.index(older)
    finally:
        _cleanup(older)
        _cleanup(newer)


def test_employee_documents_list_assigned_offers(offer_client, employee):
    number = f"{PREFIX}-{uuid.uuid4().hex[:8]}"
    conn = get_db()
    conn.execute(
        "INSERT INTO offers (offer_number, date, client_name, "
        "responsible_contact_id) VALUES (?, '2026-12-30', ?, ?);",
        (number, f"{PREFIX} Kupac", employee),
    )
    conn.commit()
    conn.close()
    html = offer_client.get(f"/contacts/contacts/{employee}").get_data(
        as_text=True)
    assert number in html
    assert "Zaduženi" in html
    assert "2026-12-30" in html
    view = offer_client.get(
        f"/offer/offers/{_offer_id(number)}/view").get_data(as_text=True)
    assert "Zaduženi za ponudu" in view
    assert f"{PREFIX} Zaposleni" in view


def test_contact_documents_are_paginated(offer_client, employee):
    conn = get_db()
    previous = conn.execute(
        "SELECT value FROM global_settings WHERE key = 'default_items_per_page';"
    ).fetchone()
    conn.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) "
        "VALUES ('default_items_per_page', '1');")
    numbers = [f"{PREFIX}-PAGE-{i}" for i in range(1, 4)]
    for number in numbers:
        conn.execute(
            "INSERT INTO offers (offer_number, date, client_name, "
            "responsible_contact_id) VALUES (?, '2026-12-30', ?, ?);",
            (number, f"{PREFIX} Kupac", employee),
        )
    conn.commit()
    conn.close()
    try:
        page1 = offer_client.get(
            f"/contacts/contacts/{employee}").get_data(as_text=True)
        assert "Strana 1 od 3" in page1
        assert numbers[0] in page1
        assert numbers[1] not in page1
        page2 = offer_client.get(
            f"/contacts/contacts/{employee}?page=2").get_data(as_text=True)
        assert "Strana 2 od 3" in page2
        assert numbers[1] in page2
        assert numbers[0] not in page2
    finally:
        conn = get_db()
        if previous is None:
            conn.execute(
                "DELETE FROM global_settings "
                "WHERE key = 'default_items_per_page';")
        else:
            conn.execute(
                "INSERT OR REPLACE INTO global_settings (key, value) "
                "VALUES ('default_items_per_page', ?);",
                (previous["value"],))
        conn.commit()
        conn.close()


def _offer_id(number):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM offers WHERE offer_number = ?;", (number,)).fetchone()
    conn.close()
    return row["id"]


def test_admin_bulk_assigns_old_offers(admin_client, employee):
    _set_required("true")
    number = f"{PREFIX}-{uuid.uuid4().hex[:8]}"
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO offers (offer_number, date, client_name) "
        "VALUES (?, '2026-12-30', ?);",
        (number, f"{PREFIX} Kupac"),
    )
    offer_id = cur.lastrowid
    conn.commit()
    conn.close()

    html = admin_client.get("/admin/offers_settings").get_data(as_text=True)
    assert "Zaduženi za ponudu je obavezno polje" in html
    assert "Ponude bez zaduženog" in html
    assert number in html

    response = _post(
        admin_client,
        "/admin/offers_without_responsible/assign",
        {
            "offer_ids": str(offer_id),
            "responsible_contact_id": str(employee),
        },
    )
    assert response.status_code == 302
    conn = get_db()
    row = conn.execute(
        "SELECT responsible_contact_id FROM offers WHERE id = ?;",
        (offer_id,),
    ).fetchone()
    conn.close()
    assert row["responsible_contact_id"] == employee


def test_admin_can_toggle_required_setting(admin_client):
    conn = get_db()
    keep_keys = (
        "enable_product_discount", "req_client_address", "req_client_email",
        "req_client_phone", "req_client_pib", "req_client_mb",
    )
    current = {
        key: conn.execute(
            "SELECT value FROM global_settings WHERE key = ?;", (key,)
        ).fetchone()
        for key in keep_keys
    }
    conn.close()
    base = {"_csrf_token": csrf_token_for(admin_client),
            "settings_section": "offers",
            "current_admin_password": "Admin1"}
    for key, row in current.items():
        if row:
            base[key] = row["value"]
    try:
        resp = admin_client.post(
            "/admin/update_settings",
            data=dict(base, offer_responsible_required="true"))
        assert resp.status_code == 302
        conn = get_db()
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'offer_responsible_required';"
        ).fetchone()["value"] == "true"
        conn.close()

        base["_csrf_token"] = csrf_token_for(admin_client)
        resp = admin_client.post("/admin/update_settings", data=base)
        assert resp.status_code == 302
        conn = get_db()
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'offer_responsible_required';"
        ).fetchone()["value"] == "false"
        conn.close()
    finally:
        _set_required("false")


def test_contact_delete_and_merge_keep_owner_links(employee):
    conn = get_db()
    offer_id = conn.execute(
        "INSERT INTO offers (offer_number, date, client_name, "
        "responsible_contact_id) VALUES (?, '2026-12-30', ?, ?);",
        (f"{PREFIX}-{uuid.uuid4().hex[:8]}", f"{PREFIX} Kupac", employee),
    ).lastrowid
    conn.commit()
    conn.close()

    ok, _ = contact_service.delete_contact(employee)
    assert not ok  # still owns an offer

    ok, keep_id = contact_service.create_contact(
        f"{PREFIX} Novi", kind="person", roles=("employee",))
    assert ok
    try:
        ok, _ = contact_service.merge_contacts(keep_id, employee)
        assert ok
        conn = get_db()
        row = conn.execute(
            "SELECT responsible_contact_id FROM offers WHERE id = ?;",
            (offer_id,),
        ).fetchone()
        conn.close()
        assert row["responsible_contact_id"] == keep_id
    finally:
        _cleanup(keep_id)
