"""Sale pricelist uses the same search/filter UI as /pricing/products."""

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db
from qp_crm.shared.utils import get_current_language, translate


PREFIX = "ZZSALEUI"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


@pytest.fixture
def make_product():
    created = []

    def _make(name, item_type, product_code=None, tracking_regime="untracked"):
        conn = get_db()
        try:
            cur = conn.execute(
                "INSERT INTO products (name, brand, category, item_type, "
                "product_code, tracking_regime) "
                "VALUES (?, 'ZZSALEBRAND', 'ZZSALECAT', ?, ?, ?);",
                (name, item_type, product_code, tracking_regime),
            )
            created.append(cur.lastrowid)
            conn.commit()
        finally:
            conn.close()

    yield _make

    conn = get_db()
    try:
        for product_id in created:
            conn.execute("DELETE FROM prices WHERE product_id = ?;", (product_id,))
            conn.execute("DELETE FROM products WHERE id = ?;", (product_id,))
        conn.commit()
    finally:
        conn.close()


def test_sale_filter_ui_matches_products_layout(client):
    html = client.get("/sale/pricelist").data.decode()

    menu_pos = html.index('class="product-filter-menu-row"')
    search_pos = html.index('name="search"')
    itemtype_pos = html.index('class="itemtype-row"')
    reset_pos = html.index('class="products-reset-row"')
    assert menu_pos < search_pos < itemtype_pos < reset_pos

    details_start = html.index('<details class="filter-popover">')
    details_end = html.index("</details>", details_start)
    menu_html = html[details_start:details_end]
    assert 'name="brand"' in menu_html
    assert 'name="category"' in menu_html
    assert 'onchange="this.form.submit()"' in menu_html
    assert "Filteri" in menu_html

    # Brand/Category are in the popover, not inline in the search row.
    filter_row_start = html.index('<div class="filter-row"', menu_pos)
    filter_row_html = html[filter_row_start:itemtype_pos]
    assert 'name="brand"' not in filter_row_html
    assert 'name="category"' not in filter_row_html

    # Item types are toggle chips, like the pricing list.
    assert 'class="itemtype-chips"' in html
    assert 'name="item_type" value="usluga"' in html
    assert 'name="item_type_filter"' in html

    # The unused sort dropdown is gone, matching /pricing/products.
    assert 'name="sort"' not in html
    assert "Sortiraj po" not in html


def test_sale_item_type_chips_are_multi_select(client, make_product):
    make_product(PREFIX + " service", "usluga")
    make_product(PREFIX + " part", "deo")
    make_product(PREFIX + " product", "proizvod")

    html = client.get("/sale/pricelist", query_string=[
        ("search", PREFIX),
        ("item_type", "usluga"),
        ("item_type", "deo"),
        ("item_type_filter", "1"),
    ]).data.decode()
    assert PREFIX + " service" in html
    assert PREFIX + " part" in html
    assert PREFIX + " product" not in html


def test_sale_item_type_selection_is_kept_in_session(client, make_product):
    make_product(PREFIX + " persisted service", "usluga")
    make_product(PREFIX + " persisted product", "proizvod")

    client.get("/sale/pricelist", query_string={
        "item_type": "usluga", "item_type_filter": "1",
    })

    # A later request without item_type falls back to the stored selection.
    html = client.get("/sale/pricelist", query_string={
        "search": PREFIX + " persisted",
    }).data.decode()
    assert "persisted service" in html
    assert "persisted product" not in html

    client.get("/sale/pricelist", query_string={"clear": "1"})
    html = client.get("/sale/pricelist", query_string={
        "search": PREFIX + " persisted",
    }).data.decode()
    assert "persisted service" in html
    assert "persisted product" in html


def test_sale_list_tags_are_own_row_above_id(client, make_product):
    make_product("ZZSALE Badge Row", "dodatna_oprema",
                 product_code="ZZ-SALE-BADGE", tracking_regime="qty")
    html = client.get(
        "/sale/pricelist", query_string={"search": "ZZSALE Badge Row"},
    ).data.decode()

    table_pos = html.index('<table class="larg-table product-table">')
    table_html = html[table_pos:]
    name_pos = table_html.index("ZZSALE Badge Row")
    badges_pos = table_html.index('class="product-badges"', name_pos)
    code_label = translate("Code", get_current_language())
    id_pos = table_html.index(f"{code_label}: ZZ-SALE-BADGE", badges_pos)
    assert name_pos < badges_pos < id_pos
    badges_html = table_html[badges_pos:table_html.index("</div>", badges_pos)]
    assert "Količinski" in badges_html
    assert ("Dodatna oprema" in badges_html
            or "Additional equipment" in badges_html)
