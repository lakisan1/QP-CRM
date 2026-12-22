"""Product tracking follows the ITEM TYPE (user request 2026-12-11).

The product form no longer offers a "Tracking regime" selector; the catalog
row's item type decides:

    proizvod        -> serialized (one row per unit, serial number)
    deo             -> qty        (counted parts)
    dodatna_oprema  -> qty
    usluga          -> untracked  (never in the warehouse)
    softver         -> untracked  (never in the warehouse)

Changing the item type of an existing row is therefore how a wrongly
classified product is fixed. The qty-only fields (min_stock / unit_base /
pack_size) are still persisted; they are shown by JS for deo/dodatna_oprema.

These tests hit the real routes through the throwaway DB (conftest temp_db)
and read the row back with raw SQL, so they cover form -> route -> DB
round-trips, not just HTTP status codes.
"""

import pytest

from conftest import csrf_token_for, login_client

from qp_crm.main import app
from qp_crm.shared.db import get_db
from qp_crm.shared.utils import get_current_language, translate


def _csrf(client):
    return csrf_token_for(client)


def _product_row_by_name(name):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM products WHERE name = ? COLLATE NOCASE;", (name,)
        ).fetchone()
    finally:
        conn.close()


def _add_data(name, **extra):
    data = {
        "name": name,
        "category": "Alati",
        "brand": "TestBrand",
        "description": "opis",
        "item_type": "proizvod",
    }
    data.update(extra)
    return data


def _create_product(client, name, **extra):
    data = _add_data(name, **extra)
    data["_csrf_token"] = _csrf(client)
    return client.post("/pricing/products/add", data=data, follow_redirects=True)


def _edit_product(client, product_id, name, **extra):
    data = _add_data(name, **extra)
    data["_csrf_token"] = _csrf(client)
    return client.post(
        f"/pricing/products/{product_id}/edit", data=data, follow_redirects=True
    )


@pytest.fixture(scope="module", autouse=True)
def _initialized_db(temp_db):
    yield


# ---------- item type -> tracking ----------

def test_proizvod_is_serialized():
    client = login_client(app.test_client(), "pricing")
    assert _create_product(client, "Tracked Proizvod Product").status_code == 200
    row = _product_row_by_name("Tracked Proizvod Product")
    assert row["item_type"] == "proizvod"
    assert row["tracking_regime"] == "serialized"


def test_deo_is_qty_and_keeps_qty_fields():
    client = login_client(app.test_client(), "pricing")
    assert _create_product(
        client, "Tracked Deo Part", item_type="deo",
        min_stock="5", unit_base="kom", pack_size="10").status_code == 200
    row = _product_row_by_name("Tracked Deo Part")
    assert row["tracking_regime"] == "qty"
    assert row["min_stock"] == 5.0
    assert row["unit_base"] == "kom"
    assert row["pack_size"] == 10.0


def test_dodatna_oprema_is_qty():
    client = login_client(app.test_client(), "pricing")
    assert _create_product(
        client, "Tracked Oprema Row", item_type="dodatna_oprema",
        min_stock="2").status_code == 200
    row = _product_row_by_name("Tracked Oprema Row")
    assert row["tracking_regime"] == "qty"


def test_usluga_is_untracked():
    client = login_client(app.test_client(), "pricing")
    assert _create_product(
        client, "Tracked Usluga Row", item_type="usluga").status_code == 200
    row = _product_row_by_name("Tracked Usluga Row")
    assert row["tracking_regime"] == "untracked"


def test_softver_is_untracked():
    client = login_client(app.test_client(), "pricing")
    assert _create_product(
        client, "Tracked Softver Row", item_type="softver").status_code == 200
    row = _product_row_by_name("Tracked Softver Row")
    assert row["tracking_regime"] == "untracked"


def test_changing_item_type_changes_tracking():
    """Fixing a wrongly entered row: deo (qty) -> proizvod (serialized)."""
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Reclassify Row", item_type="deo")
    row = _product_row_by_name("Reclassify Row")
    assert row["tracking_regime"] == "qty"
    assert _edit_product(client, row["id"], "Reclassify Row",
                         item_type="proizvod").status_code == 200
    assert _product_row_by_name("Reclassify Row")["tracking_regime"] == "serialized"


def test_going_to_a_service_turns_tracking_off():
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Downgrade Row", item_type="proizvod")
    row = _product_row_by_name("Downgrade Row")
    _edit_product(client, row["id"], "Downgrade Row", item_type="usluga")
    assert _product_row_by_name("Downgrade Row")["tracking_regime"] == "untracked"


# ---------- the form ----------

def test_form_has_no_tracking_regime_select_and_marks_required():
    client = login_client(app.test_client(), "pricing")
    html = client.get("/pricing/products/add").data.decode()
    assert 'name="tracking_regime"' not in html
    assert "Tracking regime" not in html
    assert "Obavezno — šta je ova stavka" not in html
    assert 'name="item_type"' in html
    assert "Naziv *" in html
    # qty extras stay in the form (JS shows them for deo/oprema)
    assert 'id="tracking-qty-fields"' in html


def test_edit_form_keeps_item_type_selected():
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Edit Form Row", item_type="deo")
    row = _product_row_by_name("Edit Form Row")
    html = client.get(f"/pricing/products/{row['id']}/edit").data.decode()
    assert 'name="tracking_regime"' not in html
    assert 'value="deo" selected' in html


# ---------- the list filter/badges still work ----------

def test_products_list_shows_regime_badges():
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Badge Qty Row", item_type="deo")
    _create_product(client, "Badge Serialized Row", item_type="proizvod")
    _create_product(client, "Badge Untracked Row", item_type="usluga")

    html = client.get("/pricing/products",
                      query_string={"search": "Badge Qty Row"}).data.decode()
    assert "Badge Qty Row" in html and ">Količinski<" in html

    html = client.get("/pricing/products",
                      query_string={"search": "Badge Serialized Row"}).data.decode()
    assert ">Serijski<" in html

    # untracked rows carry the item-type pill (Service/Software), not a
    # tracking badge -- "Ne prati" as a filter/label no longer exists.
    html = client.get("/pricing/products",
                      query_string={"search": "Badge Untracked Row"}).data.decode()
    assert "Service" in html
    assert "Ne prati" not in html


def test_products_list_has_no_tracking_or_sort_filters():
    """2026-12-11: the tracking filter and the unused sort dropdown were
    removed from the products list."""
    client = login_client(app.test_client(), "pricing")
    html = client.get("/pricing/products").data.decode()
    assert 'name="tracking_regime"' not in html
    assert 'name="sort"' not in html
    assert "Sortiraj po" not in html


def test_category_is_required():
    client = login_client(app.test_client(), "pricing")
    data = _add_data("No Category Row")
    data.pop("category")
    data["_csrf_token"] = _csrf(client)
    resp = client.post("/pricing/products/add", data=data, follow_redirects=True)
    assert "Kategorija je obavezna" in resp.data.decode()
    assert _product_row_by_name("No Category Row") is None


def test_brand_is_required():
    client = login_client(app.test_client(), "pricing")
    data = _add_data("No Brand Row")
    data.pop("brand")
    data["_csrf_token"] = _csrf(client)
    resp = client.post("/pricing/products/add", data=data, follow_redirects=True)
    assert "Brend je obavezan" in resp.data.decode()
    assert _product_row_by_name("No Brand Row") is None


def test_item_type_has_no_default_selection():
    """User request 2026-12-11: like brand/category, the item type starts
    empty and must be chosen explicitly (no accidental 'proizvod')."""
    client = login_client(app.test_client(), "pricing")
    html = client.get("/pricing/products/add").data.decode()
    assert 'value="" selected' in html
    assert 'value="proizvod" selected' not in html


def test_product_list_tags_are_own_row_above_id():
    client = login_client(app.test_client(), "pricing")
    _create_product(client, "Badge Row Layout", item_type="dodatna_oprema",
                    product_code="ZZ-BADGE-ROW")
    html = client.get(
        "/pricing/products",
        query_string={"search": "Badge Row Layout"},
    ).data.decode()

    table_pos = html.index('<table class="larg-table product-table">')
    table_html = html[table_pos:]
    name_pos = table_html.index("Badge Row Layout")
    badges_pos = table_html.index('class="product-badges"', name_pos)
    code_label = translate("Code", get_current_language())
    id_pos = table_html.index(f"{code_label}: ZZ-BADGE-ROW", badges_pos)
    assert name_pos < badges_pos < id_pos
    badges_html = table_html[badges_pos:table_html.index("</div>", badges_pos)]
    assert ("Dodatna oprema" in badges_html
            or "Additional equipment" in badges_html)
    assert "Količinski" in badges_html
