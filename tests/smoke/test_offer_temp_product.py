"""Offer form: "Novi proizvod (TEMP)" must both save the catalog row and
append it to the current offer."""
import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db

PREFIX = "ZZTEMPO"


@pytest.fixture(autouse=True)
def _clean():
    conn = get_db()
    conn.execute(
        "DELETE FROM offer_items WHERE offer_id IN "
        "(SELECT id FROM offers WHERE offer_number LIKE ?);",
        (PREFIX + "%",),
    )
    conn.execute(
        "DELETE FROM offers WHERE offer_number LIKE ?;", (PREFIX + "%",))
    conn.execute(
        "DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",))
    conn.commit()
    try:
        yield
    finally:
        conn.execute(
            "DELETE FROM offer_items WHERE offer_id IN "
            "(SELECT id FROM offers WHERE offer_number LIKE ?);",
            (PREFIX + "%",),
        )
        conn.execute(
            "DELETE FROM offers WHERE offer_number LIKE ?;", (PREFIX + "%",))
        conn.execute(
            "DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",))
        conn.commit()
        conn.close()


def _offer():
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO offers (offer_number, date, client_name) "
            "VALUES (?, '2026-12-26', 'TEMP Kupac');",
            (PREFIX + " OFFER",),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _post_temp(client, offer_id, name, qty="1", price="", desc="TEMP opis"):
    return client.post(
        f"/offer/offers/{offer_id}/edit",
        data={
            "_csrf_token": csrf_token_for(client),
            "action": "create_temp_product",
            "new_product_name": name,
            "new_product_desc": desc,
            "quantity": qty,
            "unit_price": price,
            "discount_percent": "0",
        },
    )


def test_temp_product_is_saved_and_immediately_added_to_offer():
    client = login_client(app.test_client(), "offer")
    offer_id = _offer()

    resp = _post_temp(client, offer_id, PREFIX + " Servis",
                      qty="2", price="1500", desc="Opis temp")
    assert resp.status_code == 302
    assert "saved=1" in resp.headers["Location"]

    conn = get_db()
    try:
        product = conn.execute(
            "SELECT * FROM products WHERE name = ?;",
            (PREFIX + " Servis",),
        ).fetchone()
        assert product is not None
        assert product["brand"] == "TEMP"
        assert product["category"] == "TEMP"
        assert product["item_type"] == "proizvod"

        item = conn.execute(
            "SELECT * FROM offer_items WHERE offer_id = ?;", (offer_id,)
        ).fetchone()
        assert item["product_id"] == product["id"]
        assert item["item_name"] == PREFIX + " Servis"
        assert item["item_description"] == "Opis temp"
        assert item["quantity"] == pytest.approx(2.0)
        assert item["unit_price"] == pytest.approx(1500.0)
        assert item["line_net"] == pytest.approx(3000.0)
    finally:
        conn.close()

    # Posting the same TEMP name reuses the product and appends another line.
    resp = _post_temp(client, offer_id, PREFIX + " Servis",
                      qty="1", price="500")
    assert resp.status_code == 302
    conn = get_db()
    try:
        product_count = conn.execute(
            "SELECT COUNT(*) FROM products WHERE name = ?;",
            (PREFIX + " Servis",),
        ).fetchone()[0]
        item_count = conn.execute(
            "SELECT COUNT(*) FROM offer_items WHERE offer_id = ?;",
            (offer_id,),
        ).fetchone()[0]
        assert product_count == 1
        assert item_count == 2
    finally:
        conn.close()


def test_temp_form_carries_add_form_quantity_price_and_discount():
    client = login_client(app.test_client(), "offer")
    html = client.get(f"/offer/offers/{_offer()}/edit").data.decode()
    assert 'id="new_product_quantity"' in html
    assert 'id="new_product_unit_price"' in html
    assert 'id="new_product_discount"' in html
    assert "sa količinom i cenom iz forme iznad" in html
