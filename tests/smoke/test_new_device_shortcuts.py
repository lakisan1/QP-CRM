"""New-device shortcuts (user request 2026-12-10):
   * the customer is ALWAYS a contact from the Imenik (no free text);
   * "Dodaj proizvod" / "Kreiraj kupca" return to the device form with the
     new item preselected and the rest of the form preserved.
"""
from conftest import csrf_token_for, login_client

from qp_crm.main import app
from qp_crm.shared.auth import DEFAULT_PASSWORDS
from qp_crm.shared.db import get_db


def _contact_id(name):
    conn = get_db()
    try:
        row = conn.execute("SELECT id FROM contacts WHERE display_name = ?;",
                           (name,)).fetchone()
        return row["id"] if row else None
    finally:
        conn.close()


def _cleanup_contact(name):
    conn = get_db()
    try:
        conn.execute("DELETE FROM contact_locations WHERE contact_id IN "
                     "(SELECT id FROM contacts WHERE display_name = ?);", (name,))
        conn.execute("DELETE FROM contact_roles WHERE contact_id IN "
                     "(SELECT id FROM contacts WHERE display_name = ?);", (name,))
        conn.execute("DELETE FROM contacts WHERE display_name = ?;", (name,))
        conn.commit()
    finally:
        conn.close()


def test_device_form_preselects_customer_and_status():
    client = login_client(app.test_client(), "admin", DEFAULT_PASSWORDS["admin"])
    name = "Vraceni Kupac DOO"
    _cleanup_contact(name)
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("INSERT INTO contacts (display_name, kind) VALUES (?, 'company');",
                    (name,))
        cid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    try:
        body = client.get(
            f"/warehouse/devices/new?contact_id={cid}&status=ordered"
            "&serial_number=RET-1").get_data(as_text=True)
        assert name in body            # preselected contact rendered for TomSelect
        assert 'value="RET-1"' in body  # serial preserved
        assert 'value="ordered" selected' in body
    finally:
        _cleanup_contact(name)


def test_add_product_returns_to_the_device_form():
    client = login_client(app.test_client(), "pricing")
    token = csrf_token_for(client)
    name = "Return Target Product"
    response = client.post("/pricing/products/add", data={
        "_csrf_token": token,
        "name": name,
        "category": "Alati",
        "brand": "TestBrand",
        "description": "opis",
        "item_type": "proizvod",
        "return_to": "/warehouse/devices/new?status=in_stock&serial_number=X1",
    })
    try:
        assert response.status_code == 302
        location = response.headers["Location"]
        assert location.startswith("/warehouse/devices/new?status=in_stock")
        assert "product_id=" in location
    finally:
        conn = get_db()
        try:
            conn.execute("DELETE FROM products WHERE name = ?;", (name,))
            conn.commit()
        finally:
            conn.close()


def test_add_product_rejects_an_external_return_to():
    client = login_client(app.test_client(), "pricing")
    token = csrf_token_for(client)
    name = "External Return Product"
    response = client.post("/pricing/products/add", data={
        "_csrf_token": token,
        "name": name,
        "category": "Alati",
        "brand": "TestBrand",
        "description": "opis",
        "item_type": "proizvod",
        "return_to": "https://evil.example/steal",
    })
    try:
        assert response.status_code == 302
        assert response.headers["Location"].startswith("/pricing/products")
    finally:
        conn = get_db()
        try:
            conn.execute("DELETE FROM products WHERE name = ?;", (name,))
            conn.commit()
        finally:
            conn.close()


def test_new_contact_returns_to_the_device_form():
    client = login_client(app.test_client(), "admin", DEFAULT_PASSWORDS["admin"])
    token = csrf_token_for(client)
    name = "Kupac iz Kreiraj DOO"
    _cleanup_contact(name)
    try:
        response = client.post("/contacts/contacts/new", data={
            "_csrf_token": token,
            "display_name": name,
            "kind": "company",
            "return_to": "/warehouse/devices/new?status=in_stock&serial_number=K1",
        })
        assert response.status_code == 302
        location = response.headers["Location"]
        assert location.startswith("/warehouse/devices/new?status=in_stock")
        assert "contact_id=" in location
        assert _contact_id(name) is not None
    finally:
        _cleanup_contact(name)
