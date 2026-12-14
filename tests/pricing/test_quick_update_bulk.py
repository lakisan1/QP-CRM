"""Quick Update: bulk percentage change of the purchase price.

User request (2026-12-14): change the purchase price of every product in one
brand, one category, or a brand+category intersection by +/- percent.
The bulk flow is a read-only preview followed by a confirmed POST; products
without a valid latest purchase price are skipped and reported.
"""

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db


BRAND = "ZZBULKBRAND"
OTHER_BRAND = "ZZBULKOTHER"
CAT_A = "ZZBULKCAT_A"
CAT_B = "ZZBULKCAT_B"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


def _new_product(suffix, brand, category, base_price):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type) "
            "VALUES (?, ?, ?, 'proizvod');",
            (f"ZZBULK {suffix}", brand, category),
        )
        product_id = cur.lastrowid
        if base_price is not None:
            conn.execute(
                """
                INSERT INTO prices (product_id, date, base_price, extras,
                                    import_percent, margin_percent,
                                    warranty_percent, service_percent,
                                    domestic_transport, instalation, traning, other)
                VALUES (?, '2026-01-01', ?, 0, 0, 0.4, 0, 0, 0, 0, 0, 0);
                """,
                (product_id, base_price),
            )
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


def _latest_price(product_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM prices WHERE product_id = ? ORDER BY id DESC LIMIT 1;",
            (product_id,),
        ).fetchone()
    finally:
        conn.close()


def _price_count(product_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM prices WHERE product_id = ?;",
            (product_id,),
        ).fetchone()["n"]
    finally:
        conn.close()


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


@pytest.fixture
def make_product():
    created = []

    def _make(suffix, brand, category, base_price=1000.0):
        product_id = _new_product(suffix, brand, category, base_price)
        created.append(product_id)
        return product_id

    yield _make
    for product_id in created:
        _drop(product_id)


def _preview(client, **query):
    return client.get("/pricing/products/quick_update_bulk", query_string=query)


def _apply(client, **fields):
    data = {"_csrf_token": csrf_token_for(client)}
    data.update(fields)
    return client.post("/pricing/products/quick_update_bulk_apply", data=data)


def test_quick_update_page_shows_the_bulk_form(client, make_product):
    make_product("form", BRAND, CAT_A)
    html = client.get(
        "/pricing/products/quick_update", query_string={"brand": BRAND}
    ).data.decode()
    assert 'name="percent"' in html
    assert 'step="1" name="percent"' in html
    assert "/pricing/products/quick_update_bulk" in html
    assert "Review changes" in html
    # A product category that has no category_pricing_defaults row must still
    # be selectable in the filter (otherwise this bulk scope is unreachable).
    assert f'<option value="{CAT_A}"' in html



def test_preview_lists_only_brand_matches_and_writes_nothing(client, make_product):
    p1 = make_product("preview1", BRAND, CAT_A, 1000.0)
    p2 = make_product("preview2", BRAND, CAT_B, 2000.0)
    p3 = make_product("preview3", OTHER_BRAND, CAT_A, 3000.0)

    resp = _preview(client, brand=BRAND, percent="10")
    html = resp.data.decode()
    assert resp.status_code == 200
    assert "ZZBULK preview1" in html
    assert "ZZBULK preview2" in html
    assert "ZZBULK preview3" not in html
    assert "+10%" in html
    assert "1.100,00" in html  # p1: old 1.000,00 -> new 1.100,00
    assert "2.200,00" in html  # p2: old 2.000,00 -> new 2.200,00
    assert _price_count(p1) == 1
    assert _price_count(p2) == 1
    assert _price_count(p3) == 1


def test_apply_by_brand_only_changes_that_brand(client, make_product):
    p1 = make_product("brand1", BRAND, CAT_A, 1000.0)
    p2 = make_product("brand2", BRAND, CAT_B, 2000.0)
    p3 = make_product("brand3", OTHER_BRAND, CAT_A, 3000.0)

    resp = _apply(client, brand=BRAND, percent="10")
    assert resp.status_code == 302
    assert "bulk_updated=2" in resp.headers["Location"]
    assert _latest_price(p1)["base_price"] == pytest.approx(1100.0)
    assert _latest_price(p2)["base_price"] == pytest.approx(2200.0)
    assert _latest_price(p3)["base_price"] == pytest.approx(3000.0)
    assert _price_count(p1) == 2
    assert _price_count(p2) == 2
    assert _price_count(p3) == 1


def test_apply_by_category_only_changes_that_category(client, make_product):
    p1 = make_product("cat1", BRAND, CAT_A, 1000.0)
    p2 = make_product("cat2", OTHER_BRAND, CAT_A, 2000.0)
    p3 = make_product("cat3", BRAND, CAT_B, 3000.0)

    resp = _apply(client, category=CAT_A, percent="-10")
    assert resp.status_code == 302
    assert "bulk_updated=2" in resp.headers["Location"]
    assert _latest_price(p1)["base_price"] == pytest.approx(900.0)
    assert _latest_price(p2)["base_price"] == pytest.approx(1800.0)
    assert _latest_price(p3)["base_price"] == pytest.approx(3000.0)


def test_apply_brand_and_category_is_an_intersection(client, make_product):
    p1 = make_product("inter1", BRAND, CAT_A, 1000.0)
    p2 = make_product("inter2", BRAND, CAT_B, 2000.0)
    p3 = make_product("inter3", OTHER_BRAND, CAT_A, 3000.0)

    resp = _apply(client, brand=BRAND, category=CAT_A, percent="10")
    assert resp.status_code == 302
    assert "bulk_updated=1" in resp.headers["Location"]
    assert _latest_price(p1)["base_price"] == pytest.approx(1100.0)
    assert _latest_price(p2)["base_price"] == pytest.approx(2000.0)
    assert _latest_price(p3)["base_price"] == pytest.approx(3000.0)


def test_products_without_a_price_are_skipped_and_reported(client, make_product):
    with_price = make_product("skip_ok", BRAND, CAT_A, 1000.0)
    no_price = make_product("skip_none", BRAND, CAT_A, None)
    zero_price = make_product("skip_zero", BRAND, CAT_A, 0.0)

    preview = _preview(client, brand=BRAND, percent="10").data.decode()
    assert "ZZBULK skip_none" in preview
    assert "ZZBULK skip_zero" in preview
    assert "Skipped products" in preview

    resp = _apply(client, brand=BRAND, percent="10")
    assert resp.status_code == 302
    assert "bulk_updated=1" in resp.headers["Location"]
    assert "bulk_skipped=2" in resp.headers["Location"]
    assert _latest_price(with_price)["base_price"] == pytest.approx(1100.0)
    assert _price_count(no_price) == 0
    assert _price_count(zero_price) == 1


def test_invalid_bulk_inputs_are_rejected_without_writing(client, make_product):
    p1 = make_product("invalid", BRAND, CAT_A, 1000.0)

    no_scope = _preview(client, percent="10")
    assert no_scope.status_code == 200
    assert "Select at least one brand or category." in no_scope.data.decode()

    zero = _preview(client, brand=BRAND, percent="0")
    assert zero.status_code == 200
    assert "The percentage must not be zero." in zero.data.decode()

    resp = _apply(client, brand=BRAND, percent="abc")
    assert resp.status_code == 302
    assert _price_count(p1) == 1
