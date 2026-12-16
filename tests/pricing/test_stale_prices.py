"""Global stale-price setting, filters, red pills and offer hint."""

import re
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import price_settings_service
from qp_crm.shared.db import get_db
from qp_crm.shared.config import STATIC_DIR

PREFIX = "ZZSTALE"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


def _cleanup():
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM prices WHERE product_id IN "
            "(SELECT id FROM products WHERE name LIKE ?);",
            (PREFIX + "%",),
        )
        cur.execute(
            "DELETE FROM offer_items WHERE offer_id IN "
            "(SELECT id FROM offers WHERE offer_number LIKE ?);",
            (PREFIX + "%",),
        )
        cur.execute(
            "DELETE FROM offers WHERE offer_number LIKE ?;", (PREFIX + "%",)
        )
        cur.execute(
            "DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",)
        )
        cur.execute(
            "DELETE FROM global_settings WHERE key IN (?, ?);",
            (price_settings_service.STALE_ENABLED_KEY,
             price_settings_service.STALE_DAYS_KEY),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _clean_state():
    _cleanup()
    yield
    _cleanup()


def _set_stale(enabled, days):
    conn = get_db()
    try:
        cur = conn.cursor()
        price_settings_service.save_settings(cur, enabled, days)
        conn.commit()
    finally:
        conn.close()


def _insert_product(name, price_date, final_price=100.0):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, brand, category, item_type, status) "
            "VALUES (?, 'ZZSTALEBRAND', 'ZZSTALECAT', 'proizvod', 'aktivan');",
            (name,),
        )
        product_id = cur.lastrowid
        if price_date:
            cur.execute(
                "INSERT INTO prices (product_id, date, base_price, final_price) "
                "VALUES (?, ?, ?, ?);",
                (product_id, price_date, final_price - 10, final_price),
            )
        conn.commit()
        return product_id
    finally:
        conn.close()


def _insert_offer():
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO offers (offer_number, date, client_name, country, "
            "currency, exchange_rate, vat_percent) "
            "VALUES (?, ?, 'ZZSTALE Kupac', 'Srbija', 'EUR', 1.0, 20.0);",
            (PREFIX + " Offer", "2026-12-16"),
        )
        offer_id = cur.lastrowid
        conn.commit()
        return offer_id
    finally:
        conn.close()


def test_price_settings_page_saves_and_validates_days():
    admin = login_client(app.test_client(), "admin")
    html = admin.get("/admin/price_settings").data.decode()
    assert "Price settings" in html
    assert "Zastarele cene" in html
    assert "stale_price_enabled" in html
    assert 'value="180"' in html

    token = csrf_token_for(admin)
    invalid = admin.post("/admin/price_settings/stale", data={
        "_csrf_token": token,
        "stale_price_enabled": "1",
        "stale_price_days": "1000",
    })
    assert invalid.status_code == 302
    conn = get_db()
    try:
        assert price_settings_service.get_settings(conn) == {
            "enabled": False, "days": 180,
        }
    finally:
        conn.close()

    valid = admin.post("/admin/price_settings/stale", data={
        "_csrf_token": csrf_token_for(admin),
        "stale_price_enabled": "1",
        "stale_price_days": "6",
    })
    assert valid.status_code == 302
    conn = get_db()
    try:
        assert price_settings_service.get_settings(conn) == {
            "enabled": True, "days": 6,
        }
    finally:
        conn.close()


def test_stale_filter_and_red_pills_on_lists_and_quick_update():
    _set_stale(True, 180)
    today = price_settings_service.business_today()
    old_name = PREFIX + " old product"
    fresh_name = PREFIX + " fresh product"
    _insert_product(old_name, (today - timedelta(days=200)).isoformat())
    _insert_product(fresh_name, (today - timedelta(days=10)).isoformat())

    for path in (
        "/pricing/products",
        "/sale/pricelist",
        "/pricing/products/quick_update",
    ):
        client = login_client(app.test_client(), "pricing")
        html = client.get(path, query_string={
            "search": PREFIX, "stale_price": "1",
        }).data.decode()
        assert old_name in html, path
        assert fresh_name not in html, path
        assert "Zastarela cena" in html, path
        assert "stale-pill" in html, path

        # Without the filter both rows are visible, but the stale row keeps
        # its red pills (the marker is not tied to the filter).
        html = client.get(path, query_string={
            "search": PREFIX, "stale_price": "",
        }).data.decode()
        assert old_name in html, path
        assert fresh_name in html, path
        assert "stale-pill" in html, path


def test_stale_filter_is_hidden_and_no_pills_when_setting_is_off():
    _set_stale(False, 180)
    today = price_settings_service.business_today()
    _insert_product(
        PREFIX + " off old", (today - timedelta(days=200)).isoformat())

    client = login_client(app.test_client(), "pricing")
    html = client.get(
        "/pricing/products", query_string={"search": PREFIX}
    ).data.decode()
    assert "Zastarela cena" not in html
    assert "stale-pill" not in html


def test_price_history_shows_stale_warning_for_latest_price():
    _set_stale(True, 180)
    today = price_settings_service.business_today()
    old_id = _insert_product(
        PREFIX + " history old",
        (today - timedelta(days=200)).isoformat(),
    )
    fresh_id = _insert_product(
        PREFIX + " history fresh",
        (today - timedelta(days=10)).isoformat(),
    )
    client = login_client(app.test_client(), "pricing")

    old_html = client.get(
        f"/pricing/products/{old_id}/prices"
    ).data.decode()
    assert "Zastarela cena" in old_html
    assert "starija od 180 dana" in old_html
    assert "stale-pill" in old_html

    fresh_html = client.get(
        f"/pricing/products/{fresh_id}/prices"
    ).data.decode()
    assert "Zastarela cena" not in fresh_html


def test_offer_form_marks_stale_picker_option_without_pdf_change():
    _set_stale(True, 180)
    today = price_settings_service.business_today()
    old_id = _insert_product(
        PREFIX + " offer old", (today - timedelta(days=200)).isoformat())
    fresh_id = _insert_product(
        PREFIX + " offer fresh", (today - timedelta(days=10)).isoformat())
    offer_id = _insert_offer()

    offer_client = login_client(app.test_client(), "offer")
    html = offer_client.get(
        f"/offer/offers/{offer_id}/edit",
        query_string={"search": PREFIX},
    ).data.decode()
    assert "Zastarela cena" in html
    assert re.search(
        r'<option value="' + str(old_id) + r'"[^>]*data-stale="1"',
        html,
    )
    assert re.search(
        r'<option value="' + str(fresh_id) + r'"[^>]*data-stale="0"',
        html,
    )


def test_offer_add_layout_keeps_button_on_own_row_and_compact_hint():
    css = Path(STATIC_DIR, "css", "main.css").read_text()
    assert "grid-template-columns: 90px 130px minmax(0, 1fr);" in css
    assert "width: min(100%, 600px);" in css
    assert "grid-row: 3;" in css
    assert "white-space: nowrap;" in css
    assert "width: max-content;" in css
