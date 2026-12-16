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


def _insert_product():
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, brand, category, status) "
            "VALUES (?, 'ZZPRICEBRAND', 'ZZPRICECAT', 'aktivan');",
            (PREFIX + " Product",),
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
