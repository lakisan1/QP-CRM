"""Product list: image/name/current price open the price history, and the
current price + promo sit right after the product name."""
import re

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db
from qp_crm.shared.utils import get_current_language, translate

PREFIX = "ZZPLINK"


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
        cur.execute("DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _clean_state():
    _cleanup()
    yield
    _cleanup()


def _make_product_with_price():
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, brand, category, item_type, photo_path) "
            "VALUES (?, ?, ?, 'proizvod', 'test.png');",
            (PREFIX + " Product", PREFIX + " Brand", PREFIX + " Category"),
        )
        product_id = cur.lastrowid
        cur.execute(
            "INSERT INTO prices (product_id, date, base_price, final_price) "
            "VALUES (?, '2026-01-01', 100.0, 120.0);",
            (product_id,),
        )
        conn.commit()
        return product_id
    finally:
        conn.close()


def test_product_row_links_and_column_order():
    product_id = _make_product_with_price()
    client = login_client(app.test_client(), "pricing")
    html = client.get(
        "/pricing/products", query_string={"search": PREFIX}
    ).data.decode()

    table = html.split('<table class="larg-table product-table">', 1)[1]
    table = table.split("</table>", 1)[0]

    lang = get_current_language()
    headers = [
        re.sub(r"<[^>]+>", "", h).strip()
        for h in re.findall(r'<th scope="col">(.*?)</th>', table, re.S)
    ]
    assert headers == [
        translate("Image", lang),
        translate("Product", lang),
        translate("Current Price", lang),
        "Akcija",
        translate("Category", lang),
        translate("Brand", lang),
        translate("Actions", lang),
    ]

    price_url = f'/pricing/products/{product_id}/prices'
    assert table.count(f'href="{price_url}"') == 3
    assert 'class="product-image-link"' in table
    assert 'class="product-price-link"' in table
    # Name link still points at the price history as well.
    assert re.search(
        rf'<a href="{re.escape(price_url)}">\s*{re.escape(PREFIX)} Product',
        table,
    )
