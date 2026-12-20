"""Pricing list, quick-update and Sale pricelist live search.

User request (2026-12-14): while typing, once 3 characters are present the
result list must refresh immediately (no Enter/blur wait). The browser fetches
the same route with partial=1 and swaps only the result fragment, so the
search input keeps focus and caret position.
"""

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db


BRAND = "ZZLIVEBRAND"
OTHER_BRAND = "ZZLIVEOTHER"
CAT = "ZZLIVECAT"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


def _new_product(name, brand, category, product_code=None):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type, product_code) "
            "VALUES (?, ?, ?, 'proizvod', ?);",
            (name, brand, category, product_code),
        )
        product_id = cur.lastrowid
        conn.commit()
        return product_id
    finally:
        conn.close()


def _drop(product_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM prices WHERE product_id = ?;", (product_id,))
        conn.execute("DELETE FROM products WHERE id = ?;", (product_id,))
        conn.commit()
    finally:
        conn.close()


def _add_price(product_id, base_price=1000.0):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO prices (product_id, date, base_price, extras, "
            "import_percent, margin_percent, warranty_percent, service_percent, "
            "domestic_transport, instalation, traning, other) "
            "VALUES (?, '2026-01-01', ?, 0, 0, 0.4, 0, 0, 0, 0, 0, 0);",
            (product_id, base_price),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


@pytest.fixture
def make_product():
    created = []

    def _make(name, brand=BRAND, category=CAT, product_code=None):
        product_id = _new_product(name, brand, category, product_code)
        created.append(product_id)
        return product_id

    yield _make
    for product_id in created:
        _drop(product_id)


@pytest.mark.parametrize("path, count_id", [
    ("/pricing/products", "product-total-count"),
    ("/pricing/products/quick_update", "quick-update-total-count"),
    ("/sale/pricelist", "sale-total-count"),
])
def test_pages_are_wired_for_live_search(client, path, count_id):
    html = client.get(path).data.decode()
    assert 'data-live-search="1"' in html
    assert 'data-live-results="#live-results"' in html
    assert f'id="{count_id}"' in html
    assert '/static/js/live_search.js' in html


@pytest.mark.parametrize("path", [
    "/pricing/products",
    "/pricing/products/quick_update",
    "/sale/pricelist",
])
def test_partial_returns_only_the_result_fragment(client, make_product, path):
    alpha_id = make_product("ZZLIVE Alpha")
    make_product("ZZLIVE Beta")
    make_product("ZZLIVE Other", brand=OTHER_BRAND)
    if path.endswith("quick_update"):
        # Quick Update only offers the row form when a price history exists.
        _add_price(alpha_id)

    resp = client.get(path, query_string={
        "brand": BRAND,
        "search": "Alpha",
        "partial": "1",
    })
    html = resp.data.decode()

    assert resp.status_code == 200
    assert "<html" not in html.lower()
    assert '<div id="live-results" data-total-count="1">' in html
    assert "ZZLIVE Alpha" in html
    assert "ZZLIVE Beta" not in html
    assert "ZZLIVE Other" not in html

    if path.endswith("quick_update"):
        # Row forms must carry the live search back to quick_update_save.
        assert 'name="ref_search" value="Alpha"' in html


def test_search_matches_product_code_and_numeric_id(make_product):
    client = login_client(app.test_client(), "pricing")
    product_id = make_product(
        "ZZLIVE Code Target", product_code="ZZLIVE-CODE-42")

    for path in ("/pricing/products",
                 "/pricing/products/quick_update",
                 "/sale/pricelist"):
        for term in ("ZZLIVE-CODE-42", str(product_id)):
            html = client.get(path, query_string={
                "brand": BRAND,
                "search": term,
            }).data.decode()
            assert "ZZLIVE Code Target" in html, (path, term)

    for term in ("ZZLIVE-CODE-42", str(product_id)):
        payload = client.get("/api/v1/products", query_string={
            "search": term,
        }).get_json()
        assert any(p["id"] == product_id for p in payload["data"]), term
