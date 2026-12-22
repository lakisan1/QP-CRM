"""Effective-date rules for regular prices.

The price date is an effective date: the current price is the newest row
whose date is not in the future. Same-day duplicates are rejected; a new
price may only start today or later.
"""

from datetime import timedelta
import re

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import price_settings_service
from qp_crm.services import promotion_service
from qp_crm.shared.db import get_db

PREFIX = "ZZDATERULE"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "admin")


@pytest.fixture(autouse=True)
def _cleanup_products():
    yield
    conn = get_db()
    try:
        conn.execute(
            "DELETE FROM prices WHERE product_id IN "
            "(SELECT id FROM products WHERE name LIKE ?);",
            (PREFIX + "%",),
        )
        conn.execute(
            "DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",))
        conn.commit()
    finally:
        conn.close()


def _today():
    return price_settings_service.business_today().isoformat()


def _day(offset):
    return (
        price_settings_service.business_today() + timedelta(days=offset)
    ).isoformat()


def _product(suffix="p"):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type) "
            "VALUES (?, 'ZZDATE', 'ZZDATE', 'proizvod');",
            (f"{PREFIX} {suffix}",),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _insert_price(product_id, date_str, final_price, base_price=None):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO prices (product_id, date, base_price, cost_total, "
            "final_price) VALUES (?, ?, ?, ?, ?);",
            (product_id, date_str, base_price or final_price,
             final_price, final_price),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _price_form(date_str=None, **overrides):
    data = {
        "date": date_str or _today(),
        "base_price": "100",
        "extras": "0",
        "import_percent": "0",
        "margin_percent": "0",
        "warranty_percent": "0",
        "service_percent": "0",
        "domestic_transport": "0",
        "instalation": "0",
        "traning": "0",
        "other": "0",
        "final_price": "",
    }
    data.update(overrides)
    return data


def _post_price(client, path, data):
    payload = dict(data)
    payload["_csrf_token"] = csrf_token_for(client)
    return client.post(path, data=payload)


def test_current_price_excludes_future_rows_and_uses_effective_date(client):
    product_id = _product("future")
    _insert_price(product_id, _today(), 111.11)
    _insert_price(product_id, _day(3), 222.22)

    html = client.get(
        "/pricing/products", query_string={"search": f"{PREFIX} future"}
    ).get_data(as_text=True)
    assert "111,11" in html
    assert "Zakazana" in html and "222,22" in html

    sale = client.get(
        "/sale/pricelist", query_string={"search": f"{PREFIX} future"}
    ).get_data(as_text=True)
    assert "111,11" in sale
    assert "222,22" not in sale

    api = client.get(
        "/api/v1/products", query_string={"search": f"{PREFIX} future"}
    ).get_json()
    assert api["data"][0]["current_price"] == pytest.approx(111.11)

    conn = get_db()
    try:
        current = promotion_service.latest_price(conn, product_id)
    finally:
        conn.close()
    assert current["final_price"] == pytest.approx(111.11)


def test_only_future_price_is_not_current(client):
    product_id = _product("only-future")
    _insert_price(product_id, _day(1), 333.33)

    html = client.get(
        "/pricing/products",
        query_string={"search": f"{PREFIX} only-future"},
    ).get_data(as_text=True)
    assert "333,33" in html
    assert "Zakazana" in html

    api = client.get(
        "/api/v1/products",
        query_string={"search": f"{PREFIX} only-future"},
    ).get_json()
    assert api["data"][0]["current_price"] is None


def test_new_price_rejects_past_date_and_duplicate_day(client):
    product_id = _product("validation")
    resp = _post_price(
        client,
        f"/pricing/products/{product_id}/prices/new",
        _price_form(date_str=_day(-1)),
    )
    assert resp.status_code == 302
    assert f"/pricing/products/{product_id}/prices/new" in \
        resp.headers["Location"]
    conn = get_db()
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM prices WHERE product_id = ?;",
            (product_id,)).fetchone()[0] == 0
    finally:
        conn.close()

    existing_id = _insert_price(product_id, _today(), 444.44)
    resp = _post_price(
        client,
        f"/pricing/products/{product_id}/prices/new",
        _price_form(date_str=_today()),
    )
    assert resp.status_code == 302
    expected = f"/pricing/products/{product_id}/prices/{existing_id}/edit"
    assert resp.headers["Location"].endswith(expected)
    conn = get_db()
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM prices WHERE product_id = ?;",
            (product_id,)).fetchone()[0] == 1
    finally:
        conn.close()

    page = client.get(
        f"/pricing/products/{product_id}/prices/{existing_id}/edit"
    ).get_data(as_text=True)
    assert "već postoji cena koja važi od" in page


def test_new_price_form_offers_today_or_future_only(client):
    product_id = _product("date-form")
    html = client.get(
        f"/pricing/products/{product_id}/prices/new"
    ).get_data(as_text=True)
    assert "Datum važenja" in html
    assert f'min="{_today()}"' in html


def test_future_price_is_saved_but_not_current(client):
    product_id = _product("schedule")
    resp = _post_price(
        client,
        f"/pricing/products/{product_id}/prices/new",
        _price_form(date_str=_day(2)),
    )
    assert resp.status_code == 302
    assert "zakazana" in client.get(
        "/pricing/products", query_string={"search": f"{PREFIX} schedule"}
    ).get_data(as_text=True).lower()

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT date FROM prices WHERE product_id = ?;",
            (product_id,)).fetchone()
        current = promotion_service.latest_price(conn, product_id)
    finally:
        conn.close()
    assert row["date"] == _day(2)
    assert current is None


def test_price_history_marks_future_rows_as_scheduled(client):
    product_id = _product("history-mark")
    _insert_price(product_id, _today(), 100.0)
    _insert_price(product_id, _day(1), 200.0)

    html = client.get(
        f"/pricing/products/{product_id}/prices"
    ).get_data(as_text=True)
    assert re.search(
        re.escape(_day(1)) + r".*?Zakazana", html, re.S)


def test_edit_can_save_same_day_but_cannot_move_onto_another_prices_day(client):
    product_id = _product("edit")
    today_id = _insert_price(product_id, _today(), 100.0)
    tomorrow_id = _insert_price(product_id, _day(1), 200.0)

    resp = _post_price(
        client,
        f"/pricing/products/{product_id}/prices/{today_id}/edit",
        _price_form(date_str=_today(), base_price="110", final_price="110"),
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/pricing/products")

    resp = _post_price(
        client,
        f"/pricing/products/{product_id}/prices/{today_id}/edit",
        _price_form(date_str=_day(1), base_price="110", final_price="110"),
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(
        f"/pricing/products/{product_id}/prices/{tomorrow_id}/edit")

    conn = get_db()
    try:
        today = conn.execute(
            "SELECT date, final_price FROM prices WHERE id = ?;",
            (today_id,)).fetchone()
        assert today["date"] == _today()
        assert today["final_price"] == pytest.approx(110.0)
        assert conn.execute(
            "SELECT COUNT(*) FROM prices WHERE product_id = ?;",
            (product_id,)).fetchone()[0] == 2
    finally:
        conn.close()
