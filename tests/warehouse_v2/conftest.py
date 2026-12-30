"""Cleanup for the warehouse-v2 test module.

The suite shares one session database. The new stock tables are only used by
this package, so they are emptied after the module; products/contacts created
here are removed by id watermark. Legacy warehouse tables are untouched.
"""
import pytest

from qp_crm.shared.db import get_db


def _max_id(conn, table):
    return conn.execute(f"SELECT COALESCE(MAX(id), 0) AS m FROM {table};").fetchone()["m"]


@pytest.fixture(scope="module", autouse=True)
def _stock_cleanup(temp_db):
    conn = get_db()
    try:
        product_mark = _max_id(conn, "products")
        contact_mark = _max_id(conn, "contacts")
    finally:
        conn.close()

    yield

    conn = get_db()
    try:
        cur = conn.cursor()
        for table in ("stock_ledger", "stock_units", "stock_balances",
                      "stock_obligations", "stock_orders"):
            cur.execute(f"DELETE FROM {table};")
        cur.execute("DELETE FROM product_aliases WHERE product_id > ?;",
                    (product_mark,))
        cur.execute("UPDATE products SET merged_into = NULL WHERE id > ?;",
                    (product_mark,))
        if any(row[1] == "replaced_by" for row in cur.execute(
                "PRAGMA table_info(products);").fetchall()):
            cur.execute("UPDATE products SET replaced_by = NULL WHERE id > ?;",
                        (product_mark,))
        cur.execute("DELETE FROM contact_roles WHERE contact_id > ?;", (contact_mark,))
        cur.execute("DELETE FROM contact_locations WHERE contact_id > ?;", (contact_mark,))
        cur.execute("DELETE FROM contacts WHERE id > ?;", (contact_mark,))
        cur.execute("DELETE FROM products WHERE id > ?;", (product_mark,))
        conn.commit()
    finally:
        conn.close()
