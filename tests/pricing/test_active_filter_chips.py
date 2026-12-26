"""Active brand/category chips are shown on every product filter page."""
import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db

PREFIX = "ZZCHIP"
BRAND = PREFIX + "BRAND"
CATEGORY = PREFIX + "CAT"


@pytest.fixture(autouse=True)
def _clean():
    conn = get_db()
    conn.execute("DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",))
    conn.commit()
    try:
        yield
    finally:
        conn.execute(
            "DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",))
        conn.commit()
        conn.close()


def _product():
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO products (name, brand, category, item_type) "
            "VALUES (?, ?, ?, 'proizvod');",
            (PREFIX + " Product", BRAND, CATEGORY),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("path", [
    "/pricing/products",
    "/pricing/products/quick_update",
    "/sale/pricelist",
])
def test_active_brand_and_category_chips_render(path):
    _product()
    client = login_client(app.test_client(), "admin")
    html = client.get(
        path, query_string={"brand": BRAND, "category": CATEGORY}
    ).data.decode()

    assert 'class="filter-chips"' in html
    assert "Brend: " + BRAND in html
    assert "Kategorija: " + CATEGORY in html
    assert "✕" in html
