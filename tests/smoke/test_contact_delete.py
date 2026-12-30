"""Contact hard-delete: only unused contacts, confirmed by typing delete."""
import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import contact_service
from qp_crm.shared.db import get_db

PREFIX = "ZZDEL"


@pytest.fixture(scope="module", autouse=True)
def _initialized_db(temp_db):
    yield


@pytest.fixture(autouse=True)
def _clean():
    conn = get_db()
    def wipe():
        conn.execute("DELETE FROM stock_movements WHERE note LIKE ?;",
                     (PREFIX + "%",))
        conn.execute("DELETE FROM equipment WHERE name_snapshot LIKE ?;",
                     (PREFIX + "%",))
        conn.execute(
            "DELETE FROM rent_contracts WHERE contract_number LIKE ?;",
            (PREFIX + "%",))
        conn.execute("DELETE FROM offers WHERE offer_number LIKE ?;",
                     (PREFIX + "%",))
        conn.execute("DELETE FROM rent_clients WHERE name LIKE ?;",
                     (PREFIX + "%",))
        conn.execute(
            "DELETE FROM contact_duplicate_ignores WHERE contact_a IN "
            "(SELECT id FROM contacts WHERE display_name LIKE ?) "
            "OR contact_b IN (SELECT id FROM contacts "
            "WHERE display_name LIKE ?);",
            (PREFIX + "%", PREFIX + "%"))
        conn.execute(
            "DELETE FROM contact_locations WHERE contact_id IN "
            "(SELECT id FROM contacts WHERE display_name LIKE ?);",
            (PREFIX + "%",))
        conn.execute(
            "DELETE FROM contact_roles WHERE contact_id IN "
            "(SELECT id FROM contacts WHERE display_name LIKE ?);",
            (PREFIX + "%",))
        conn.execute("DELETE FROM contacts WHERE display_name LIKE ?;",
                     (PREFIX + "%",))
        conn.commit()
    wipe()
    try:
        yield
    finally:
        wipe()
        conn.close()


def _contact(name, **fields):
    ok, contact_id = contact_service.create_contact(
        name, kind="company", roles=("client",), fields=fields)
    assert ok
    return contact_id


def _post(client, path, data):
    data = dict(data)
    data["_csrf_token"] = csrf_token_for(client)
    return client.post(path, data=data)


def test_detail_has_no_long_helper_copy():
    contact_id = _contact(PREFIX + " Long Copy")
    client = login_client(app.test_client(), "admin")
    html = client.get(f"/contacts/contacts/{contact_id}").data.decode()
    assert "Glavna adresa kontakta je uvek podrazumevana lokacija" not in html
    assert "Nema povezanih dokumenata — kontakt još nije korišćen" not in html
    assert "Arhiviranje ne briše kontakt" not in html
    assert "(upravlja se u Admin → Users → Kontakt u imeniku)" not in html
    assert "Obriši kontakt" in html
    assert "ukucajte: delete" in html


def test_delete_requires_typed_delete_and_removes_unused_contact():
    contact_id = _contact(PREFIX + " Unused")
    ok, _ = contact_service.create_contact_location(
        contact_id, "Magacin", address="Adresa 1")
    assert ok
    client = login_client(app.test_client(), "admin")

    wrong = _post(client, f"/contacts/contacts/{contact_id}/delete",
                  {"confirm_delete": "obrisi"})
    assert wrong.status_code == 302
    assert contact_service.get_contact(contact_id) is not None

    missing = _post(client, f"/contacts/contacts/{contact_id}/delete", {})
    assert missing.status_code == 302
    assert contact_service.get_contact(contact_id) is not None

    good = _post(client, f"/contacts/contacts/{contact_id}/delete",
                 {"confirm_delete": "delete"})
    assert good.status_code == 302
    assert good.headers["Location"].endswith("/contacts/contacts")
    assert contact_service.get_contact(contact_id) is None
    conn = get_db()
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM contact_roles WHERE contact_id = ?;",
            (contact_id,)).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM contact_locations WHERE contact_id = ?;",
            (contact_id,)).fetchone()[0] == 0
    finally:
        conn.close()


def test_delete_blocked_by_any_linked_data():
    contact_id = _contact(PREFIX + " Used")
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO offers (offer_number, date, client_name, contact_id) "
            "VALUES (?, '2026-12-26', 'Ponuda', ?);",
            (PREFIX + "-OFFER", contact_id))
        conn.execute(
            "INSERT INTO rent_contracts "
            "(contract_number, contract_date, client_name, contact_id) "
            "VALUES (?, '2026-12-26', 'Ugovor', ?);",
            (PREFIX + "-RENT", contact_id))
        conn.execute(
            "INSERT INTO equipment "
            "(name_snapshot, since_date, custodian_type, customer_contact_id) "
            "VALUES (?, '2026-12-26', 'customer', ?);",
            (PREFIX + " roba", contact_id))
        conn.execute(
            "INSERT INTO stock_movements "
            "(name_snapshot, direction, reason, contact_id, note, moved_at) "
            "VALUES (?, 'out', 'sale', ?, ?, '2026-12-26T00:00:00Z');",
            (PREFIX + " movement", contact_id, PREFIX + " movement"))
        conn.execute(
            "INSERT INTO rent_clients (name, migrated_contact_id) VALUES (?, ?);",
            (PREFIX + " legacy", contact_id))
        conn.commit()
    finally:
        conn.close()

    blockers = contact_service.contact_delete_blockers(contact_id)
    assert blockers == {
        "offers": 1, "rent_contracts": 1, "equipment": 1,
        "stock_movements": 1, "rent_clients": 1,
        "stock_units": 0, "stock_obligations": 0,
        "stock_balances": 0, "stock_ledger": 0,
    }
    client = login_client(app.test_client(), "admin")
    html = client.get(f"/contacts/contacts/{contact_id}").data.decode()
    assert "Obriši kontakt" not in html

    resp = _post(client, f"/contacts/contacts/{contact_id}/delete",
                 {"confirm_delete": "delete"})
    assert resp.status_code == 302
    assert contact_service.get_contact(contact_id) is not None
