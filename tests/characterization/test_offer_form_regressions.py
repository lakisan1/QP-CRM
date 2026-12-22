"""Small regressions in the offer form flow (edit presets, party return,
free-text items)."""

import re
import uuid

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import contact_service
from qp_crm.shared.db import get_db


PREFIX = "ZZOFFERREG"


def _new_offer(suffix=None):
    suffix = suffix or uuid.uuid4().hex[:8]
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO offers (offer_number, date, client_name, country, "
            "currency, exchange_rate, vat_percent) "
            "VALUES (?, '2026-12-22', 'ZZ Offer Kupac', 'Srbija', "
            "'EUR', 1.0, 20.0);",
            (f"{PREFIX}-{suffix}",),
        )
        offer_id = cur.lastrowid
        conn.commit()
        return offer_id
    finally:
        conn.close()


def _drop_offer(offer_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM offer_items WHERE offer_id = ?;", (offer_id,))
        conn.execute("DELETE FROM offers WHERE id = ?;", (offer_id,))
        conn.commit()
    finally:
        conn.close()


def _post(client, path, data):
    payload = dict(data)
    payload["_csrf_token"] = csrf_token_for(client)
    return client.post(path, data=payload)


def test_edit_offer_shows_payment_presets():
    client = login_client(app.test_client(), "admin")
    offer_id = _new_offer("payment")
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO text_presets (category, name, content, is_default) "
            "VALUES ('payment', 'ZZ Payment Preset', 'Avans 50%', 0);")
        preset_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    try:
        html = client.get(
            f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
        assert "ZZ Payment Preset" in html
    finally:
        _drop_offer(offer_id)
        conn = get_db()
        try:
            conn.execute("DELETE FROM text_presets WHERE id = ?;", (preset_id,))
            conn.commit()
        finally:
            conn.close()


def test_edit_offer_consumes_returned_new_contact_id():
    ok, contact_id = contact_service.create_contact(
        "ZZ Offer Return Contact",
        kind="company",
        fields={
            "billing_address": "Nova adresa 1",
            "email": "novi@example.com",
            "phone": "060/123-456",
            "pib": "123456789",
            "mb": "987654321",
        },
    )
    assert ok, contact_id
    offer_id = _new_offer("contact-return")
    client = login_client(app.test_client(), "admin")
    try:
        html = client.get(
            f"/offer/offers/{offer_id}/edit",
            query_string={"contact_id": contact_id},
        ).get_data(as_text=True)
        assert re.search(
            rf'<option value="{contact_id}"\s+selected', html)
        assert 'value="Nova adresa 1"' in html
        assert 'value="novi@example.com"' in html
    finally:
        _drop_offer(offer_id)
        conn = get_db()
        try:
            conn.execute(
                "DELETE FROM contact_roles WHERE contact_id = ?;", (contact_id,))
            conn.execute(
                "DELETE FROM contact_locations WHERE contact_id = ?;",
                (contact_id,))
            conn.execute("DELETE FROM contacts WHERE id = ?;", (contact_id,))
            conn.commit()
        finally:
            conn.close()


def test_free_text_offer_item_is_allowed_but_requires_a_name():
    client = login_client(app.test_client(), "offer")
    offer_id = _new_offer("free-text")
    try:
        html = client.get(
            f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
        assert 'data-allow-empty-option="1"' in html
        # The catalog picker must not block the advertised free-text choice.
        select = re.search(
            r'<select[^>]*name="product_id"[^>]*>', html, re.S)
        assert select and "required" not in select.group(0)

        response = _post(
            client,
            f"/offer/offers/{offer_id}/edit",
            {
                "action": "add_item",
                "product_id": "",
                "item_name": "ZZ slobodna stavka",
                "quantity": "1",
                "unit_price": "10",
                "item_description": "",
            },
        )
        assert response.status_code == 302
        conn = get_db()
        try:
            rows = conn.execute(
                "SELECT product_id, item_name FROM offer_items "
                "WHERE offer_id = ?;", (offer_id,)).fetchall()
        finally:
            conn.close()
        assert len(rows) == 1
        assert rows[0]["product_id"] is None
        assert rows[0]["item_name"] == "ZZ slobodna stavka"

        response = client.post(
            f"/offer/offers/{offer_id}/edit",
            data={
                "_csrf_token": csrf_token_for(client),
                "action": "add_item",
                "product_id": "",
                "item_name": "",
                "quantity": "1",
                "unit_price": "10",
                "item_description": "",
            },
            follow_redirects=True,
        )
        assert response.status_code == 200
        assert "Izaberi proizvod ili unesi naziv" in response.data.decode()
        conn = get_db()
        try:
            assert conn.execute(
                "SELECT COUNT(*) FROM offer_items WHERE offer_id = ?;",
                (offer_id,)).fetchone()[0] == 1
        finally:
            conn.close()
    finally:
        _drop_offer(offer_id)
