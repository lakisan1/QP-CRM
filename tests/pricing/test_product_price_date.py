"""The product list shows since when the current price applies."""

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db

PREFIX = "ZZPRICEDATE"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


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
            "DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",)
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _clean_state():
    _cleanup()
    yield
    _cleanup()


def _insert_product(name=None, product_code=None, website_url=None,
                    manufacturer_url=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products "
            "(name, brand, category, status, product_code, website_url, "
            "manufacturer_url) "
            "VALUES (?, 'ZZPRICEBRAND', 'ZZPRICECAT', 'aktivan', ?, ?, ?);",
            (name or (PREFIX + " Product"), product_code, website_url,
             manufacturer_url),
        )
        product_id = cur.lastrowid
        conn.commit()
        return product_id
    finally:
        conn.close()


def test_product_list_shows_current_price_date(client):
    product_id = _insert_product()
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO prices (product_id, date, base_price, final_price) "
            "VALUES (?, ?, ?, ?);",
            (product_id, "2026-12-01", 100.0, 123.45),
        )
        conn.commit()
    finally:
        conn.close()

    response = client.get(
        "/pricing/products", query_string={"search": PREFIX}
    )
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "od 2026-12-01" in html
    assert "123,45" in html

    # Editing the price row updates the date shown in the list, so the
    # operator can see since when the current price applies.
    conn = get_db()
    try:
        conn.execute(
            "UPDATE prices SET date = ?, final_price = ? "
            "WHERE product_id = ?;",
            ("2026-12-15", 130.0, product_id),
        )
        conn.commit()
    finally:
        conn.close()

    html = client.get(
        "/pricing/products", query_string={"search": PREFIX}
    ).get_data(as_text=True)
    assert "od 2026-12-15" in html
    assert "130,00" in html


def test_sale_pricelist_has_price_date_links_and_no_edit_actions(client):
    product_id = _insert_product(
        name=PREFIX + " Sale product",
        product_code="ZZPRICESKU",
        website_url="https://our-shop.example/product/1",
        manufacturer_url="https://maker.example/product/1",
    )
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO prices (product_id, date, base_price, final_price) "
            "VALUES (?, ?, ?, ?);",
            (product_id, "2026-12-01", 100.0, 123.45),
        )
        conn.commit()
    finally:
        conn.close()

    html = client.get(
        "/sale/pricelist", query_string={"search": PREFIX + " Sale"}
    ).get_data(as_text=True)
    assert f"/sale/product/{product_id}" in html
    assert "od 2026-12-01" in html
    assert "123,45" in html
    assert "ZZPRICESKU" in html
    assert "https://our-shop.example/product/1" in html
    assert "https://maker.example/product/1" in html
    assert f"/pricing/products/{product_id}/edit" not in html
    assert "Edit Product" not in html
