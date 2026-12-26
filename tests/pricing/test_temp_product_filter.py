"""Products list: a TEMP filter next to stale price, with a live count."""
import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db

PREFIX = "ZZTEMPFILTER"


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


def _product(name, brand="TEMP", category="TEMP", status="aktivan"):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type, status) "
            "VALUES (?, ?, ?, 'proizvod', ?);",
            (name, brand, category, status),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _temp_count():
    conn = get_db()
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM products p "
            "WHERE p.merged_into IS NULL AND p.status <> 'neaktivan' AND "
            "(UPPER(TRIM(COALESCE(p.brand, ''))) = 'TEMP' OR "
            "UPPER(TRIM(COALESCE(p.category, ''))) = 'TEMP');"
        ).fetchone()[0]
    finally:
        conn.close()


def _temp_page(client, search=PREFIX):
    return client.get(
        "/pricing/products",
        query_string={"search": search, "temp": "1", "temp_filter": "1"},
    ).get_data(as_text=True)


def test_temp_filter_filters_list_and_shows_count_badge():
    _product(PREFIX + " Temp")
    _product(PREFIX + " Real", brand="ZZRealBrand", category="ZZRealCat")
    _product(PREFIX + " Archived", status="neaktivan")
    client = login_client(app.test_client(), "pricing")

    html = _temp_page(client)
    assert PREFIX + " Temp" in html
    assert PREFIX + " Real" not in html
    assert PREFIX + " Archived" not in html
    assert 'name="temp"' in html
    assert 'name="temp_filter"' in html
    expected = _temp_count()
    assert expected > 0
    assert (
        f'<span class="temp-count has-items">{expected}</span>' in html
    )


def test_temp_filter_clears_after_real_brand_and_after_archive():
    temp_id = _product(PREFIX + " Convert")
    archived_id = _product(PREFIX + " Archive")
    client = login_client(app.test_client(), "pricing")

    assert PREFIX + " Convert" in _temp_page(client)

    conn = get_db()
    try:
        conn.execute(
            "UPDATE products SET brand = 'RealBrand', category = 'RealCat' "
            "WHERE id = ?;", (temp_id,))
        conn.execute(
            "UPDATE products SET status = 'neaktivan' WHERE id = ?;",
            (archived_id,))
        conn.commit()
    finally:
        conn.close()

    html = _temp_page(client)
    assert PREFIX + " Convert" not in html
    assert PREFIX + " Archive" not in html
