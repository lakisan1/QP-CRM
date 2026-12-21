"""Brand <-> category filters cascade on every page that has both.

A selected brand limits the category choices to that brand's categories; a
selected category limits the brand choices to brands that contain it.
"""

import re

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db


BRAND_A = "ZZCASCBRANDA"
BRAND_B = "ZZCASCBRANDB"
BRAND_C = "ZZCASCBRANDC"
CAT_A = "ZZCASCA"
CAT_B = "ZZCASCB"
CAT_C = "ZZCASCC"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "admin")


@pytest.fixture(scope="module", autouse=True)
def _catalog(temp_db):
    rows = [
        ("ZZCASC Product 1", BRAND_A, CAT_A),
        ("ZZCASC Product 2", BRAND_A, CAT_B),
        ("ZZCASC Product 3", BRAND_B, CAT_A),
        ("ZZCASC Product 4", BRAND_C, CAT_C),
    ]
    conn = get_db()
    try:
        ids = []
        for name, brand, category in rows:
            cur = conn.execute(
                "INSERT INTO products (name, brand, category, item_type) "
                "VALUES (?, ?, ?, 'proizvod');",
                (name, brand, category),
            )
            ids.append(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    yield
    conn = get_db()
    try:
        for product_id in ids:
            conn.execute("DELETE FROM prices WHERE product_id = ?;", (product_id,))
            conn.execute("DELETE FROM products WHERE id = ?;", (product_id,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module")
def offer_id():
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO offers (offer_number, date, client_name, country, "
            "currency, exchange_rate, vat_percent) "
            "VALUES ('ZZCASC-OFFER', '2026-12-21', 'ZZCASC Kupac', 'Srbija', "
            "'EUR', 1.0, 20.0);"
        )
        offer_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    yield offer_id
    conn = get_db()
    try:
        conn.execute("DELETE FROM offer_items WHERE offer_id = ?;", (offer_id,))
        conn.execute("DELETE FROM offers WHERE id = ?;", (offer_id,))
        conn.commit()
    finally:
        conn.close()


def _select_values(html, name):
    match = re.search(
        r'<select[^>]*name="%s"[^>]*>(.*?)</select>' % re.escape(name),
        html,
        re.S,
    )
    assert match, name
    return re.findall(r'<option value="([^"]*)"', match.group(1))


@pytest.mark.parametrize("path", [
    "/pricing/products",
    "/pricing/products/quick_update",
    "/sale/pricelist",
    "/warehouse/",
])
def test_brand_limits_category_options(client, path):
    html = client.get(path, query_string={
        "brand": BRAND_A, "category": "",
    }).data.decode()
    categories = _select_values(html, "category")
    assert CAT_A in categories
    assert CAT_B in categories
    assert CAT_C not in categories

    brands = _select_values(html, "brand")
    assert BRAND_A in brands
    assert BRAND_B in brands


def test_brand_limits_category_options_on_offer_edit(client, offer_id):
    html = client.get(
        f"/offer/offers/{offer_id}/edit",
        query_string={"brand": BRAND_A, "category": ""},
    ).data.decode()
    categories = _select_values(html, "category")
    assert CAT_A in categories
    assert CAT_B in categories
    assert CAT_C not in categories


@pytest.mark.parametrize("path", [
    "/pricing/products",
    "/pricing/products/quick_update",
    "/sale/pricelist",
    "/warehouse/",
])
def test_category_limits_brand_options(client, path):
    html = client.get(path, query_string={
        "brand": "", "category": CAT_A,
    }).data.decode()
    brands = _select_values(html, "brand")
    assert BRAND_A in brands
    assert BRAND_B in brands
    assert BRAND_C not in brands


def test_category_limits_brand_options_on_offer_edit(client, offer_id):
    html = client.get(
        f"/offer/offers/{offer_id}/edit",
        query_string={"brand": "", "category": CAT_A},
    ).data.decode()
    brands = _select_values(html, "brand")
    assert BRAND_A in brands
    assert BRAND_B in brands
    assert BRAND_C not in brands


def test_inactive_products_do_not_create_filter_choices_by_default(client):
    brand = "ZZCASCINACTIVEBRAND"
    category = "ZZCASCINACTIVECAT"
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type, status) "
            "VALUES ('ZZCASC Inactive Product', ?, ?, 'proizvod', "
            "'neaktivan');",
            (brand, category),
        )
        inactive_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    try:
        html = client.get("/pricing/products", query_string={
            "brand": "", "category": category, "show_inactive_filter": "1",
        }).data.decode()
        assert brand not in _select_values(html, "brand")

        html = client.get("/pricing/products", query_string={
            "brand": "", "category": category, "show_inactive": "1",
            "show_inactive_filter": "1",
        }).data.decode()
        assert brand in _select_values(html, "brand")

        html = client.get("/pricing/products", query_string={
            "brand": brand, "category": "", "show_inactive_filter": "1",
        }).data.decode()
        assert category not in _select_values(html, "category")

        html = client.get("/pricing/products", query_string={
            "brand": brand, "category": "", "show_inactive": "1",
            "show_inactive_filter": "1",
        }).data.decode()
        assert category in _select_values(html, "category")
    finally:
        conn = get_db()
        try:
            conn.execute("DELETE FROM products WHERE id = ?;", (inactive_id,))
            conn.commit()
        finally:
            conn.close()
