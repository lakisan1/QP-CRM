"""Product item_type — physical product vs service (user request, 2026-09-23).

Contract pinned here:
1. item_type is REQUIRED on the pricing product form: 'proizvod'
   (physical product, the default for every pre-existing row) or
   'usluga' (service); an empty/invalid value re-renders the form with
   an error and the user's input preserved.
2. The migration backfills every existing row to 'proizvod'
   (NOT NULL DEFAULT 'proizvod' on the idempotent ALTER).
3. Filter dropdown on the pricing products list and the sale list;
   'usluga' rows carry a visible badge on both lists and the sale view.
4. api_v1: create requires item_type; update: absent keeps, present must
   be valid; list/detail expose it.
5. Offer-invisible like the product_code/links family: never in offer
   item snapshots (add_item snapshots only name/description/photo_path).
"""

import pytest

from conftest import csrf_token_for, login_client

from qp_crm.main import app
from qp_crm.shared.db import get_db


def _csrf(client):
    return csrf_token_for(client)


def _product_row_by_name(name):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM products WHERE name = ? COLLATE NOCASE;", (name,))
    row = cur.fetchone()
    conn.close()
    return row


def _create_product(client, name, item_type="proizvod", **extra):
    data = {
        "_csrf_token": _csrf(client),
        "name": name,
        "category": "Alati",
        "brand": "TestBrand",
        "description": "opis",
        "item_type": item_type,
    }
    data.update(extra)
    return client.post("/pricing/products/add", data=data, follow_redirects=True)


@pytest.fixture(scope="module", autouse=True)
def _initialized_db(temp_db):
    yield


# ---------- required field + round-trip ----------

def test_add_product_defaults_to_physical():
    client = login_client(app.test_client(), "pricing")
    resp = _create_product(client, "Default Type Product", item_type="proizvod")
    assert resp.status_code == 200
    row = _product_row_by_name("Default Type Product")
    assert row["item_type"] == "proizvod"


def test_add_service_roundtrip():
    client = login_client(app.test_client(), "pricing")
    resp = _create_product(client, "Montaža i servis opreme", item_type="usluga")
    assert resp.status_code == 200
    row = _product_row_by_name("Montaža i servis opreme")
    assert row["item_type"] == "usluga"


def test_missing_item_type_rejected_with_error_and_preserved_input():
    client = login_client(app.test_client(), "pricing")
    resp = _create_product(client, "No Type Product", item_type="")
    assert resp.status_code == 200
    assert "Vrsta stavke je obavezna" in resp.data.decode()
    row = _product_row_by_name("No Type Product")
    assert row is None  # nothing inserted
    # the form must still render with the typed name preserved
    assert 'value="No Type Product"' in resp.data.decode()


def test_edit_product_changes_type():
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Switchable Type Product", item_type="proizvod")
    product = _product_row_by_name("Switchable Type Product")

    resp = client.post(
        f"/pricing/products/{product['id']}/edit",
        data={
            "_csrf_token": _csrf(client),
            "name": "Switchable Type Product",
            "category": "Alati",
            "brand": "TestBrand",
            "description": "opis",
            "item_type": "usluga",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert _product_row_by_name("Switchable Type Product")["item_type"] == "usluga"


def test_form_renders_required_select():
    client = login_client(app.test_client(), "pricing")
    html = client.get("/pricing/products/add").data.decode()
    assert 'name="item_type"' in html
    assert "required" in html


# ---------- migration backfill ----------

def test_legacy_rows_carry_default_proizvod(temp_db):
    """NOT NULL DEFAULT 'proizvod' on the ALTER: the migration backfills
    every pre-existing row to physical product without a data fix. A row
    inserted without item_type lands on the default."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO products (name, category, brand, description) VALUES (?, ?, ?, ?);",
        ("Backfill Type Product", "Alati", "TestBrand", "opis"),
    )
    pid = cur.lastrowid
    conn.commit()
    conn.close()
    assert _product_row_by_name("Backfill Type Product")["item_type"] == "proizvod"


# ---------- filters + badges ----------

def test_products_list_filter_and_badge():
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Filter Fiz Product", item_type="proizvod")
    _create_product(client, "Filter Usl Product", item_type="usluga")

    html = client.get("/pricing/products?item_type=usluga").data.decode()
    assert "Filter Usl Product" in html
    assert "Filter Fiz Product" not in html

    # Searched, not assumed page 1: the list is paginated (ORDER BY name ASC,
    # LIMIT from 'default_items_per_page'), so the service row is only on the
    # first page while the catalogue stays under one page.
    all_html = client.get(
        "/pricing/products?search=Filter+Usl+Product").data.decode()
    assert ">Service<" in all_html  # badge on the service row


def test_sale_list_filter_and_badge():
    sale = login_client(app.test_client(), "pricing")
    _create_product(sale, "Sale Fiz Product", item_type="proizvod")
    _create_product(sale, "Sale Usl Product", item_type="usluga")

    html = sale.get("/sale/pricelist?item_type=usluga").data.decode()
    assert "Sale Usl Product" in html
    assert "Sale Fiz Product" not in html


def test_sale_view_shows_item_type():
    pricing = login_client(app.test_client(), "pricing")
    _create_product(pricing, "View Type Product", item_type="usluga")
    product = _product_row_by_name("View Type Product")
    html = pricing.get(f"/sale/product/{product['id']}").data.decode()
    assert ">Service<" in html


# ---------- api_v1 ----------

def test_api_create_requires_item_type():
    client = login_client(app.test_client(), "pricing")
    resp = client.post("/api/v1/products", json={"name": "API No Type"})
    assert resp.status_code == 400
    assert "item_type" in resp.get_json()["error"]

    resp = client.post("/api/v1/products", json={"name": "API Usl", "item_type": "usluga"})
    assert resp.status_code == 201
    assert resp.get_json()["data"]["item_type"] == "usluga"


def test_api_update_absent_keeps_invalid_rejected():
    client = login_client(app.test_client(), "pricing")
    client.post("/pricing/products/add", data={
        "_csrf_token": _csrf(client), "name": "API Type Keep",
        "category": "Alati", "brand": "TestBrand", "item_type": "usluga",
    }, follow_redirects=True)
    product = _product_row_by_name("API Type Keep")

    # absent -> keep
    resp = client.put(f"/api/v1/products/{product['id']}", json={"description": "novo"})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["item_type"] == "usluga"

    # invalid -> 400
    resp = client.put(f"/api/v1/products/{product['id']}", json={"item_type": "bogus"})
    assert resp.status_code == 400


def test_edit_product_with_invalid_item_type_shows_error_not_500():
    """Regression: the invalid-item_type branch re-rendered the form using
    `categories`/`brand_options` before either was assigned, so a POST with a
    missing or bogus item_type raised UnboundLocalError -> HTTP 500 instead of
    showing the validation message."""
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Edit Invalid ItemType Product", item_type="proizvod")
    product = _product_row_by_name("Edit Invalid ItemType Product")

    for bad_value in ("", "nesto-trece"):
        r = client.post(
            f"/pricing/products/{product['id']}/edit",
            data={
                "_csrf_token": csrf_token_for(client),
                "name": "Edit Invalid ItemType Product",
                "category": "Test",
                "brand": "Test",
                "item_type": bad_value,
            },
        )
        assert r.status_code == 200, f"item_type={bad_value!r} gave {r.status_code}"
        assert "Vrsta stavke je obavezna" in r.data.decode()
    # the product is untouched
    assert _product_row_by_name("Edit Invalid ItemType Product")["item_type"] == "proizvod"


# ---------- P5-ROBA follow-up (2026-12-10): software / part / additional equipment ----------

@pytest.mark.parametrize("item_type", ["softver", "deo", "dodatna_oprema"])
def test_new_item_types_roundtrip(item_type):
    """The user asked for three more catalog types next to product/service."""
    client = login_client(app.test_client(), "pricing")
    name = f"Novi tip {item_type}"
    resp = _create_product(client, name, item_type=item_type)
    assert resp.status_code == 200
    row = _product_row_by_name(name)
    assert row is not None and row["item_type"] == item_type


def test_new_item_types_are_filterable():
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Filter Deo Product", item_type="deo")
    _create_product(client, "Filter Softver Product", item_type="softver")
    html = client.get("/pricing/products?item_type=deo").data.decode()
    assert "Filter Deo Product" in html
    assert "Filter Softver Product" not in html


def test_form_renders_all_item_types():
    from qp_crm.shared.schema import ITEM_TYPE_VALUES
    client = login_client(app.test_client(), "pricing")
    html = client.get("/pricing/products/add").data.decode()
    for value in ITEM_TYPE_VALUES:
        assert f'value="{value}"' in html, value


def test_invalid_item_type_rejected():
    client = login_client(app.test_client(), "pricing")
    resp = _create_product(client, "Nepostojeći tip", item_type="materijal")
    assert resp.status_code == 200
    assert "Vrsta stavke je obavezna" in resp.data.decode()
    assert _product_row_by_name("Nepostojeći tip") is None


def test_api_accepts_new_item_type_and_rejects_unknown():
    client = login_client(app.test_client(), "pricing")
    ok = client.post("/api/v1/products",
                     json={"name": "API Deo Product", "item_type": "deo"})
    assert ok.status_code in (200, 201), ok.get_data(as_text=True)
    bad = client.post("/api/v1/products",
                      json={"name": "API Bad Type", "item_type": "materijal"})
    assert bad.status_code == 400
    assert "deo" in bad.get_json()["error"]


def _checked_types(html):
    """The item types whose checkbox carries `checked` in the filter bar."""
    import re
    return {match.group(1) for match in re.finditer(
        r'<input type="checkbox" name="item_type" value="([\w]+)"\s*checked',
        html)}


def test_item_type_checkboxes_default_to_all_and_multi_select():
    """User request 2026-12-10: checkboxes (not a single select) choose which
    item types are listed; EVERYTHING is ticked by default."""
    from qp_crm.shared.schema import ITEM_TYPE_VALUES
    client = login_client(app.test_client(), "pricing")

    html = client.get("/pricing/products").data.decode()
    assert _checked_types(html) == set(ITEM_TYPE_VALUES)

    html = client.get(
        "/pricing/products?item_type=usluga&item_type=deo&item_type_filter=1"
    ).data.decode()
    assert _checked_types(html) == {"usluga", "deo"}

    # unticking every box means "no type filter" -> back to everything
    html = client.get("/pricing/products?item_type_filter=1").data.decode()
    assert _checked_types(html) == set(ITEM_TYPE_VALUES)
