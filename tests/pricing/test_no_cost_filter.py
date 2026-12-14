"""Products list: filter showing only products without a purchase price."""

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db
from qp_crm.shared.utils import _


BRAND = "ZZNOCOSTBRAND"
OTHER_BRAND = "ZZNOCOSTOTHER"
CAT = "ZZNOCOSTCAT"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


def _new_product(name, brand, price, item_type="proizvod"):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type) "
            "VALUES (?, ?, ?, ?);",
            (name, brand, CAT, item_type),
        )
        product_id = cur.lastrowid
        if price is not None:
            conn.execute(
                """
                INSERT INTO prices (product_id, date, base_price, extras,
                                    import_percent, margin_percent,
                                    warranty_percent, service_percent,
                                    domestic_transport, instalation, traning, other)
                VALUES (?, '2026-01-01', ?, 0, 0, 0.4, 0, 0, 0, 0, 0, 0);
                """,
                (product_id, price),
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


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


@pytest.fixture
def make_product():
    created = []

    def _make(name, brand=BRAND, price=None, item_type="proizvod"):
        product_id = _new_product(name, brand, price, item_type)
        created.append(product_id)
        return product_id

    yield _make
    for product_id in created:
        _drop(product_id)


def test_no_cost_filter_shows_only_products_without_purchase_price(client, make_product):
    make_product("ZZNOCOST With Price", price=1000.0)
    make_product("ZZNOCOST Missing")
    make_product("ZZNOCOST Zero", price=0.0)
    make_product("ZZNOCOST Other Brand", brand=OTHER_BRAND)

    html = client.get("/pricing/products", query_string={
        "brand": BRAND,
        "search": "",
        "no_cost": "1",
        "item_type_filter": "1",
    }).data.decode()

    assert "ZZNOCOST Missing" in html
    assert "ZZNOCOST Zero" in html
    assert "ZZNOCOST With Price" not in html
    assert "ZZNOCOST Other Brand" not in html
    assert '<span id="product-total-count">2</span>' in html
    assert html.index(_('Item type')) < html.index(_('Without purchase price')) < html.index('class="products-reset-row"')


def test_no_cost_filter_composes_with_search_and_item_type(client, make_product):
    make_product("ZZNOCOST Match Proizvod")
    make_product("ZZNOCOST Match Usluga", item_type="usluga")
    make_product("ZZNOCOST Match Priced", price=1000.0)

    html = client.get("/pricing/products", query_string={
        "brand": BRAND,
        "search": "Match",
        "no_cost": "1",
        "item_type": "proizvod",
        "item_type_filter": "1",
    }).data.decode()

    assert "ZZNOCOST Match Proizvod" in html
    assert "ZZNOCOST Match Usluga" not in html
    assert "ZZNOCOST Match Priced" not in html


def test_unticking_the_no_cost_filter_clears_it(client, make_product):
    make_product("ZZNOCOST Clear Missing")
    make_product("ZZNOCOST Clear Priced", price=1000.0)

    filtered = client.get("/pricing/products", query_string={
        "brand": BRAND,
        "search": "",
        "no_cost": "1",
        "item_type_filter": "1",
    }).data.decode()
    assert "ZZNOCOST Clear Missing" in filtered
    assert "ZZNOCOST Clear Priced" not in filtered

    # This is what the form submits when the checkbox is unticked: the hidden
    # marker is present but there is no no_cost=1.
    cleared = client.get("/pricing/products", query_string={
        "brand": BRAND,
        "search": "",
        "no_cost_filter": "1",
        "item_type_filter": "1",
    }).data.decode()
    assert "ZZNOCOST Clear Missing" in cleared
    assert "ZZNOCOST Clear Priced" in cleared
