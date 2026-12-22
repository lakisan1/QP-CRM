"""Product list: image/name/current price open the price history, and the
current price + promo sit right after the product name."""
import re
from pathlib import Path

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.config import STATIC_DIR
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
            "DELETE FROM product_promotions WHERE product_id IN "
            "(SELECT id FROM products WHERE name LIKE ?);",
            (PREFIX + "%",),
        )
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


def _make_product_with_price(product_code=None, name_suffix=""):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, brand, category, item_type, "
            "photo_path, product_code) "
            "VALUES (?, ?, ?, 'proizvod', 'test.png', ?);",
            (
                PREFIX + " Product" + name_suffix,
                PREFIX + " Brand",
                PREFIX + " Category",
                product_code,
            ),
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


def _add_active_promotion(product_id):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO product_promotions (product_id, sale_price, "
            "discount_percent, regular_price, starts_on, ends_on) "
            "VALUES (?, 90.0, 0.25, 120.0, '2000-01-01', '2099-12-31');",
            (product_id,),
        )
        conn.commit()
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
        rf'<a href="{re.escape(price_url)}"[^>]*class="product-name-link"[^>]*>'
        rf'\s*{re.escape(PREFIX)} Product',
        table, re.S,
    )


def test_whole_name_and_action_cells_are_links():
    product_id = _make_product_with_price()
    _add_active_promotion(product_id)
    client = login_client(app.test_client(), "pricing")
    html = client.get(
        "/pricing/products", query_string={"search": PREFIX}
    ).data.decode()

    table = html.split('<table class="larg-table product-table">', 1)[1]
    table = table.split("</table>", 1)[0]
    price_url = f'/pricing/products/{product_id}/prices'

    assert 'class="product-name-cell"' in table
    assert 'class="product-name-link"' in table
    assert 'class="product-action-cell"' in table
    assert 'class="product-action-link"' in table
    # image + name + current price + active action all point to the prices page
    assert table.count(f'href="{price_url}"') == 4

    css = Path(STATIC_DIR, "css", "main.css").read_text()
    assert ".product-name-link::after," in css
    assert ".product-action-link::after {" in css
    assert "inset: 0;" in css
    # nested Website/Manufacturer links must stay clickable above the cell link
    assert ".product-name-cell .product-meta a {" in css
    # no underline anywhere in the product list; color/cursor is the feedback
    assert ".product-table a,\n.product-table a:hover {" in css
    assert "text-decoration: none;" in css


def test_price_history_shows_product_code_below_name():
    product_id = _make_product_with_price("ZZPLINK-274")
    client = login_client(app.test_client(), "pricing")
    html = client.get(
        f"/pricing/products/{product_id}/prices").data.decode()

    lang = get_current_language()
    label = translate("Product code", lang)
    assert 'class="price-history-subtitle"' in html
    assert f"{label}:" in html
    assert "<strong>ZZPLINK-274</strong>" in html
    assert f"<strong>{product_id}</strong>" not in html
    assert "ZZPLINK-274" in html
    assert html.index(PREFIX + " Product") < html.index("ZZPLINK-274")

    # Product list calls the same value "Code", and the edit form labels it
    # simply "Product code" (no ID).
    list_html = client.get(
        "/pricing/products", query_string={"search": PREFIX}
    ).data.decode()
    assert f"{translate('Code', lang)}: ZZPLINK-274" in list_html
    assert "ID: ZZPLINK-274" not in list_html
    edit_html = client.get(
        f"/pricing/products/{product_id}/edit").data.decode()
    assert f"{label}:" in edit_html
    assert "ID / šifra" not in edit_html
    assert "Product ID / code" not in edit_html

    # The displayed identifier is the UI-entered product code, not the DB id.
    plain_id = _make_product_with_price(name_suffix=" Plain")
    plain_html = client.get(
        f"/pricing/products/{plain_id}/prices").data.decode()
    assert "<strong>—</strong>" in plain_html
    assert f"<strong>{plain_id}</strong>" not in plain_html
