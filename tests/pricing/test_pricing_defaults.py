"""Pricing defaults: brand-level coefficients, price-history prefill, bulk apply.

2026-12-20 rules:
* new price -> the product's own previous price is the first prefill source;
* first price -> import/warranty/service/margin come from the brand; the rest
  is blank and required (an explicit 0 is allowed, a missing value is not);
* quick/bulk updates never read category defaults (the table is retired).
"""

import re
import sqlite3

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import price_settings_service
from qp_crm.shared.db import get_db
from qp_crm.shared.schema import migrate_categories


BRAND = "ZZPD_BRAND"
OTHER_BRAND = "ZZPD_OTHER"
CATEGORY = "ZZPD_CAT"


def _add_brand(name, import_percent=None, warranty_percent=None,
               service_percent=None, margin_percent=None, about=None):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO brands (name, about, import_percent, warranty_percent, "
            "service_percent, margin_percent) VALUES (?, ?, ?, ?, ?, ?);",
            (name, about, import_percent, warranty_percent,
             service_percent, margin_percent),
        )
        conn.commit()
    finally:
        conn.close()


def _add_product(name, brand, category=CATEGORY):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type) "
            "VALUES (?, ?, ?, 'proizvod');",
            (name, brand, category),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _add_price(product_id, date="2026-01-01", base_price=1000.0,
               extras=0.0, import_percent=0.1, margin_percent=0.4,
               warranty_percent=0.0, service_percent=0.0,
               domestic_transport=0.0, instalation=0.0, traning=0.0,
               other=0.0, final_price=1500.0):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO prices (product_id, date, base_price, extras, "
            "import_percent, margin_percent, warranty_percent, service_percent, "
            "domestic_transport, instalation, traning, other, final_price) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            (product_id, date, base_price, extras, import_percent,
             margin_percent, warranty_percent, service_percent,
             domestic_transport, instalation, traning, other, final_price),
        )
        conn.commit()
    finally:
        conn.close()


def _cleanup(products=(), brands=(),
             categories=()):
    conn = get_db()
    try:
        for name in products:
            rows = conn.execute(
                "SELECT id FROM products WHERE name = ?;", (name,)
            ).fetchall()
            for row in rows:
                conn.execute(
                    "DELETE FROM prices WHERE product_id = ?;", (row["id"],))
            conn.execute("DELETE FROM products WHERE name = ?;", (name,))
        for name in brands:
            conn.execute("DELETE FROM brands WHERE name = ?;", (name,))
        for name in categories:
            conn.execute("DELETE FROM categories WHERE name = ?;", (name,))
        conn.commit()
    finally:
        conn.close()


def _price_rows(product_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM prices WHERE product_id = ? ORDER BY id;",
            (product_id,),
        ).fetchall()
    finally:
        conn.close()


def _input_value(html, name):
    match = re.search(
        rf'name="{re.escape(name)}"[^>]*value="([^"]*)"', html)
    return match.group(1) if match else None


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def test_brand_defaults_are_saved_as_fractions_and_about_only_post_keeps_them(client):
    _cleanup(brands=(BRAND,))
    try:
        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/brands",
            data={
                "_csrf_token": token,
                "name": BRAND,
                "old_name": "",
                "about": "Prvi opis",
                "import_percent": "20",
                "warranty_percent": "2",
                "service_percent": "1",
                "margin_percent": "50",
            },
        )
        assert resp.status_code == 200
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT * FROM brands WHERE name = ?;", (BRAND,)
            ).fetchone()
        finally:
            conn.close()
        assert row["import_percent"] == pytest.approx(0.20)
        assert row["warranty_percent"] == pytest.approx(0.02)
        assert row["service_percent"] == pytest.approx(0.01)
        assert row["margin_percent"] == pytest.approx(0.50)

        # An older caller that posts only name/about must not wipe them.
        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/brands",
            data={"_csrf_token": token, "name": BRAND, "old_name": "",
                  "about": "Drugi opis"},
        )
        assert resp.status_code == 200
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT * FROM brands WHERE name = ?;", (BRAND,)
            ).fetchone()
        finally:
            conn.close()
        assert row["about"] == "Drugi opis"
        assert row["import_percent"] == pytest.approx(0.20)
        assert row["margin_percent"] == pytest.approx(0.50)
    finally:
        _cleanup(brands=(BRAND,))


def test_out_of_range_brand_default_is_rejected(client):
    name = "ZZPD_INVALID"
    _cleanup(brands=(name,))
    try:
        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/brands",
            data={
                "_csrf_token": token, "name": name, "old_name": "",
                "about": "", "import_percent": "150",
                "warranty_percent": "0", "service_percent": "0",
                "margin_percent": "50",
            },
        )
        assert resp.status_code == 302
        conn = get_db()
        try:
            assert conn.execute(
                "SELECT 1 FROM brands WHERE name = ?;", (name,)
            ).fetchone() is None
        finally:
            conn.close()
    finally:
        _cleanup(brands=(name,))


def test_margin_brand_default_can_exceed_100_percent(client):
    """The price form allows margin up to 10,000%, so the brand default
    must use the same limit (other cost percentages stay 0-100%)."""
    name = "ZZPD_HIGH_MARGIN"
    _cleanup(brands=(name,))
    try:
        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/brands",
            data={
                "_csrf_token": token, "name": name, "old_name": "",
                "about": "", "import_percent": "20",
                "warranty_percent": "5", "service_percent": "3",
                "margin_percent": "250",
            },
        )
        assert resp.status_code in (200, 302)
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT * FROM brands WHERE name = ?;", (name,)
            ).fetchone()
        finally:
            conn.close()
        assert row["margin_percent"] == pytest.approx(2.50)
    finally:
        _cleanup(brands=(name,))


def test_new_product_price_form_uses_brand_defaults_and_requires_the_rest(client):
    product_name = "ZZPD NEW PRODUCT"
    _cleanup(products=(product_name,), brands=(BRAND,))
    _add_brand(BRAND, 0.20, 0.02, 0.01, 0.50)
    product_id = _add_product(product_name, BRAND)
    try:
        html = client.get(
            f"/pricing/products/{product_id}/prices/new").data.decode()
        assert _input_value(html, "import_percent") == "20.0"
        assert _input_value(html, "warranty_percent") == "2.0"
        assert _input_value(html, "service_percent") == "1.0"
        assert _input_value(html, "margin_percent") == "50.0"
        # Everything else starts empty (not silently 0) and is required.
        for field in ("base_price", "extras", "domestic_transport",
                      "instalation", "traning", "other"):
            assert _input_value(html, field) == ""
        assert 'name="extras" id="extras" required' in html
        assert "Iz brenda" in html

        token = csrf_token_for(client)
        resp = client.post(
            f"/pricing/products/{product_id}/prices/new",
            data={
                "_csrf_token": token,
                "date": price_settings_service.business_today().isoformat(),
                "base_price": "1000",
                "extras": "",            # blank must be rejected
                "import_percent": "20",
                "margin_percent": "50",
                "warranty_percent": "2",
                "service_percent": "1",
                "domestic_transport": "0",
                "instalation": "0",
                "traning": "0",
                "other": "0",
                "final_price": "",
            },
        )
        assert resp.status_code == 302
        assert f"/pricing/products/{product_id}/prices/new" in resp.headers["Location"]
        assert _price_rows(product_id) == []

        token = csrf_token_for(client)
        resp = client.post(
            f"/pricing/products/{product_id}/prices/new",
            data={
                "_csrf_token": token,
                "date": price_settings_service.business_today().isoformat(),
                "base_price": "1000",
                "extras": "0",           # explicit 0 is accepted
                "import_percent": "20",
                "margin_percent": "50",
                "warranty_percent": "2",
                "service_percent": "1",
                "domestic_transport": "0",
                "instalation": "0",
                "traning": "0",
                "other": "0",
                "final_price": "",
            },
        )
        assert resp.status_code == 302
        rows = _price_rows(product_id)
        assert len(rows) == 1
        row = rows[0]
        assert row["base_price"] == pytest.approx(1000.0)
        assert row["extras"] == pytest.approx(0.0)
        assert row["import_percent"] == pytest.approx(0.20)
        assert row["margin_percent"] == pytest.approx(0.50)
        assert row["warranty_percent"] == pytest.approx(0.02)
        assert row["service_percent"] == pytest.approx(0.01)
    finally:
        _cleanup(products=(product_name,), brands=(BRAND,))


def test_existing_product_new_price_prefills_its_own_last_price(client):
    product_name = "ZZPD EXISTING PRODUCT"
    _cleanup(products=(product_name,), brands=(BRAND,))
    _add_brand(BRAND, 0.25, 0.0, 0.0, 0.50)
    product_id = _add_product(product_name, BRAND)
    _add_price(
        product_id, date="2026-01-15", base_price=1234.0, extras=55.0,
        import_percent=0.10, margin_percent=0.40,
        warranty_percent=0.0, service_percent=0.0,
        domestic_transport=100.0, instalation=0.0, traning=0.0, other=0.0,
        final_price=1700.0,
    )
    try:
        html = client.get(
            f"/pricing/products/{product_id}/prices/new").data.decode()
        assert _input_value(html, "base_price") == "1234.0"
        assert _input_value(html, "extras") == "55.0"
        assert _input_value(html, "import_percent") == "10.0"
        assert _input_value(html, "margin_percent") == "40.0"
        assert _input_value(html, "domestic_transport") == "100.0"
        assert _input_value(html, "final_price") == "1700.0"
        assert "Iz poslednje cene" in html
        # The changed brand default is surfaced as a hint, not auto-applied.
        assert "Brend „ZZPD_BRAND“:" in html
        assert "25.0%" in html  # current brand default
        assert "(bilo 10.0%)" in html
    finally:
        _cleanup(products=(product_name,), brands=(BRAND,))


def test_brand_suggestion_uses_latest_price_and_apply_fills_only_missing(client):
    brand = "ZZPD_SUGGEST"
    p1 = "ZZPD SUGGEST P1"
    p2 = "ZZPD SUGGEST P2"
    _cleanup(products=(p1, p2), brands=(brand,))
    _add_brand(brand)
    try:
        pid1 = _add_product(p1, brand)
        pid2 = _add_product(p2, brand)
        _add_price(pid1, date="2026-01-01", import_percent=0.20,
                   margin_percent=0.45, warranty_percent=0.0,
                   service_percent=0.0)
        # Latest row wins: import 10%, margin 50%.
        _add_price(pid1, date="2026-02-01", import_percent=0.10,
                   margin_percent=0.50, warranty_percent=5999.0,
                   service_percent=0.0)
        _add_price(pid2, date="2026-02-01", import_percent=0.10,
                   margin_percent=0.50, warranty_percent=0.0,
                   service_percent=0.0)

        html = client.get("/pricing/brands").data.decode()
        assert "Predlozi iz istorije" in html
        assert "Uvoz:" in html
        assert "10.0% (2/2)" in html
        assert "5999" not in html
        assert "nevažećih vrednosti" in html

        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/brands/apply-suggestions",
            data={"_csrf_token": token, "brand_name": brand},
        )
        assert resp.status_code == 302
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT * FROM brands WHERE name = ?;", (brand,)
            ).fetchone()
        finally:
            conn.close()
        assert row["import_percent"] == pytest.approx(0.10)  # mode: 2/2
        assert row["margin_percent"] == pytest.approx(0.50)
        assert row["warranty_percent"] == pytest.approx(0.0)
        assert row["service_percent"] == pytest.approx(0.0)
    finally:
        _cleanup(products=(p1, p2), brands=(brand,))


def test_bulk_brand_parameter_apply_uses_brand_values_and_price_history(client):
    brand = "ZZPD_BULK"
    p1 = "ZZPD BULK P1"
    p2 = "ZZPD BULK P2"
    p3 = "ZZPD BULK P3 no price"
    _cleanup(products=(p1, p2, p3), brands=(brand,))
    _add_brand(brand, 0.25, 0.0, 0.0, 0.50)
    try:
        pid1 = _add_product(p1, brand)
        pid2 = _add_product(p2, brand)
        _add_product(p3, brand)
        _add_price(pid1, base_price=1000.0, extras=10.0,
                   import_percent=0.20, margin_percent=0.40,
                   warranty_percent=0.02, service_percent=0.03,
                   domestic_transport=100.0)
        _add_price(pid2, base_price=2000.0, extras=0.0,
                   import_percent=0.15, margin_percent=0.35,
                   warranty_percent=0.01, service_percent=0.0,
                   domestic_transport=200.0)

        page = client.get(
            "/pricing/products/quick_update",
            query_string={"brand": brand},
        ).data.decode()
        assert "Parametri brenda" in page
        assert 'name="import_percent"' in page
        assert "25.0%" in page

        preview = client.get(
            "/pricing/products/quick_update_bulk",
            query_string={"brand": brand, "import_percent": "1"},
        )
        assert preview.status_code == 200
        html = preview.data.decode()
        assert p1 in html and p2 in html
        assert p3 in html  # listed as skipped
        assert "Uvoz:" in html
        assert "20.0%" in html and "25.0%" in html
        assert len(_price_rows(pid1)) == 1  # preview writes nothing

        resp = client.post(
            "/pricing/products/quick_update_bulk_apply",
            data={
                "_csrf_token": csrf_token_for(client),
                "brand": brand,
                "import_percent": "1",
                "percent": "",
            },
        )
        assert resp.status_code == 302
        assert "bulk_updated=2" in resp.headers["Location"]
        assert "bulk_skipped=1" in resp.headers["Location"]

        new1 = _price_rows(pid1)[-1]
        assert new1["base_price"] == pytest.approx(1000.0)
        assert new1["extras"] == pytest.approx(10.0)
        assert new1["import_percent"] == pytest.approx(0.25)  # brand default
        # Everything else still comes from this product's history.
        assert new1["margin_percent"] == pytest.approx(0.40)
        assert new1["warranty_percent"] == pytest.approx(0.02)
        assert new1["service_percent"] == pytest.approx(0.03)
        assert new1["domestic_transport"] == pytest.approx(100.0)
        assert len(_price_rows(pid2)) == 2
        assert _price_rows(pid2)[-1]["import_percent"] == pytest.approx(0.25)
    finally:
        _cleanup(products=(p1, p2, p3), brands=(brand,))


def test_quick_update_refuses_first_price_and_links_to_full_form(client):
    product_name = "ZZPD QUICK NEW"
    _cleanup(products=(product_name,), brands=(OTHER_BRAND,))
    _add_brand(OTHER_BRAND, 0.20, 0.0, 0.0, 0.50)
    product_id = _add_product(product_name, OTHER_BRAND)
    try:
        page = client.get(
            "/pricing/products/quick_update", query_string={"brand": OTHER_BRAND}
        ).data.decode()
        assert "Nema cene" in page
        assert f"/pricing/products/{product_id}/prices/new" in page

        resp = client.post(
            f"/pricing/products/{product_id}/quick_update_save",
            data={"_csrf_token": csrf_token_for(client),
                  "base_price": "100", "extras": "0"},
        )
        assert resp.status_code == 302
        assert f"/pricing/products/{product_id}/prices/new" in resp.headers["Location"]
        assert _price_rows(product_id) == []
    finally:
        _cleanup(products=(product_name,), brands=(OTHER_BRAND,))


def test_categories_api_is_name_only_and_supports_create_list_delete(client):
    name = "ZZPD_API_CAT"
    _cleanup(categories=(name,))
    try:
        resp = client.post(
            "/api/v1/categories",
            json={"category": name, "import_percent": 99},
        )
        assert resp.status_code == 200
        assert resp.get_json()["data"] == {"category": name}

        resp = client.get(
            "/api/v1/categories", query_string={"search": name})
        assert resp.status_code == 200
        assert {"category": name} in resp.get_json()["data"]
        get_json = resp.get_json()
        assert all(set(item) == {"category"} for item in get_json["data"])

        resp = client.delete(f"/api/v1/categories/{name}")
        assert resp.status_code == 200
        resp = client.get(
            "/api/v1/categories", query_string={"search": name})
        assert {"category": name} not in resp.get_json()["data"]
    finally:
        _cleanup(categories=(name,))


def test_migrate_categories_copies_legacy_and_product_names_idempotently():
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE products (category TEXT);")
        conn.execute(
            "CREATE TABLE category_pricing_defaults (category TEXT);")
        conn.execute("INSERT INTO products (category) VALUES ('A');")
        conn.execute("INSERT INTO products (category) VALUES (NULL);")
        conn.execute(
            "INSERT INTO category_pricing_defaults (category) VALUES ('B');")
        migrate_categories(conn.cursor())
        migrate_categories(conn.cursor())
        names = {
            row[0] for row in conn.execute("SELECT name FROM categories;")
        }
        assert names == {"A", "B"}
    finally:
        conn.close()
