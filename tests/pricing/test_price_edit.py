"""Price edit: 'Dodaj kao novu cenu' leaves the edited row untouched."""

from datetime import date, timedelta

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import promotion_service
from qp_crm.shared.db import get_db

PREFIX = "ZZPRICEEDIT"


def _product_with_price():
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO products (name, brand, category, item_type, "
            "tracking_regime) VALUES (?, 'TestBrand', 'TestCat', 'deo', 'qty');",
            (f"{PREFIX} product",),
        )
        pid = conn.execute(
            "SELECT id FROM products WHERE name = ?;", (f"{PREFIX} product",)
        ).fetchone()["id"]
        cur = conn.execute(
            "INSERT INTO prices (product_id, date, base_price, cost_total, "
            "final_price) VALUES (?, ?, 100, 70, 100);",
            (pid, promotion_service.business_today()),
        )
        price_id = cur.lastrowid
        conn.commit()
        return pid, price_id
    finally:
        conn.close()


def _price(price_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM prices WHERE id = ?;", (price_id,)
        ).fetchone()
    finally:
        conn.close()


def _prices(pid):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM prices WHERE product_id = ? ORDER BY id;", (pid,)
        ).fetchall()
    finally:
        conn.close()


def test_edit_form_has_save_as_new_and_it_inserts_without_updating_old():
    client = login_client(app.test_client(), "pricing")
    pid, price_id = _product_with_price()

    html = client.get(
        f"/pricing/products/{pid}/prices/{price_id}/edit").data.decode()
    assert "Dodaj kao novu cenu" in html
    assert 'value="save_as_new"' in html

    resp = client.post(
        f"/pricing/products/{pid}/prices/{price_id}/edit",
        data={
            "_csrf_token": csrf_token_for(client),
            "action": "save_as_new",
            "date": (
                date.fromisoformat(promotion_service.business_today())
                + timedelta(days=1)
            ).isoformat(),
            "base_price": "120",
            "extras": "0",
            "import_percent": "0",
            "margin_percent": "0",
            "warranty_percent": "0",
            "service_percent": "0",
            "domestic_transport": "0",
            "instalation": "0",
            "traning": "0",
            "other": "0",
            "final_price": "120",
        },
    )
    assert resp.status_code == 302

    rows = _prices(pid)
    assert len(rows) == 2
    assert _price(price_id)["final_price"] == pytest.approx(100.0)
    newest = rows[-1]
    assert newest["id"] != price_id
    assert newest["final_price"] == pytest.approx(120.0)
    assert newest["base_price"] == pytest.approx(120.0)
