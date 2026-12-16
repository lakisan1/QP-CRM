"""Product Sync: 'Add to CRM' — required brand/category + open edit form.

User requests (2026-11-06):
* after clicking «Dodaj u CRM» in the sync modal, the Save button creates the
  product AND takes the user straight to that product's edit form (the API
  returns `edit_url` built with url_for, so the JS never hard-codes a route);
* brand and category are MANDATORY in that dialog — an unclassified product
  cannot be saved. The modal checks it client-side and the API enforces it
  server-side (a bypassed/blocked JS must not get around the rule).

Rows created here use a ZZSYNC prefix / fixed site id and are cleaned up so
the shared session temp DB catalogue is not polluted.
"""

import json

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db

SITE_ID = 990001


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def _cleanup(name):
    conn = get_db()
    row = conn.execute("SELECT id FROM products WHERE name = ?;", (name,)).fetchone()
    if row is not None:
        conn.execute("DELETE FROM prices WHERE product_id = ?;", (row["id"],))
        conn.execute("DELETE FROM products WHERE id = ?;", (row["id"],))
    conn.execute("DELETE FROM site_products WHERE id = ?;", (SITE_ID,))
    conn.commit()
    conn.close()


def _site_row():
    conn = get_db()
    conn.execute(
        "INSERT OR REPLACE INTO site_products (id, name, url) VALUES (?, ?, ?);",
        (SITE_ID, "Sajt proizvod", "https://example.com/p"),
    )
    conn.commit()
    conn.close()


def _product_exists(name):
    conn = get_db()
    row = conn.execute("SELECT id FROM products WHERE name = ?;", (name,)).fetchone()
    conn.close()
    return row is not None


def test_add_to_crm_returns_edit_url_and_opens_edit_form(client):
    name = "ZZSYNC AddToCrm 1"
    _cleanup(name)
    _site_row()
    try:
        resp = client.post("/api/v1/sync/add_product", json={
            "site_id": SITE_ID,
            "name": name,
            "description": "Opis sa sajta",
            "brand": "ZZTEST BREND",
            "category": "ZZTEST KATEGORIJA",
            "image_url": "",
        })
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        product_id = data["data"]["product_id"]
        # the API tells the page WHERE to go — url_for, not a JS literal
        assert data["data"]["edit_url"] == f"/pricing/products/{product_id}/edit"
        # that target is a real, reachable edit page (the redirect works)
        assert client.get(data["data"]["edit_url"]).status_code == 200
        # and the product really is linked to the site product (1:1)
        conn = get_db()
        row = conn.execute(
            "SELECT site_product_id, brand, category, description, description_data "
            "FROM products WHERE id = ?;",
            (product_id,),
        ).fetchone()
        conn.close()
        assert row["site_product_id"] == SITE_ID
        assert row["brand"] == "ZZTEST BREND"
        assert row["category"] == "ZZTEST KATEGORIJA"
        assert row["description"] == "Opis sa sajta"
        assert row["description_data"] is None
    finally:
        _cleanup(name)


def test_add_to_crm_stores_structured_description(client):
    name = "ZZSYNC AddToCrm Structured"
    _cleanup(name)
    _site_row()
    try:
        resp = client.post("/api/v1/sync/add_product", json={
            "site_id": SITE_ID,
            "name": name,
            "brand": "ZZTEST BREND",
            "category": "ZZTEST KATEGORIJA",
            "image_url": "",
            "description_structured": {
                "subtitle": "Kratak opis sa sajta",
                "intro": "Uvodni tekst sa sajta.",
                "specifications": [
                    {"parameter": "Nosivost", "specification": "5 t"}
                ],
                "scope_of_delivery": ["Mašina", "Pribor"],
            },
        })
        assert resp.status_code == 200
        product_id = resp.get_json()["data"]["product_id"]
        conn = get_db()
        row = conn.execute(
            "SELECT description, description_data, site_product_id "
            "FROM products WHERE id = ?;",
            (product_id,),
        ).fetchone()
        conn.close()
        data = json.loads(row["description_data"])
        assert data["subtitle"] == "Kratak opis sa sajta"
        assert data["intro"] == "Uvodni tekst sa sajta."
        assert data["specs"] == [
            {"name": "Nosivost", "description": "5 t"}
        ]
        assert data["scope"] == ["Mašina", "Pribor"]
        assert row["site_product_id"] == SITE_ID
        assert row["description"].startswith(f"**{name}**")
        assert "**TEHNIČKE SPECIFIKACIJE:**" in row["description"]
        assert "**OBIM ISPORUKE:**" in row["description"]
    finally:
        _cleanup(name)


def test_add_to_crm_rejects_missing_brand(client):
    name = "ZZSYNC NoBrand"
    _cleanup(name)
    _site_row()
    try:
        resp = client.post("/api/v1/sync/add_product", json={
            "site_id": SITE_ID,
            "name": name,
            "description": "",
            "brand": "",
            "category": "ZZTEST KATEGORIJA",
        })
        assert resp.status_code == 400
        assert resp.get_json()["error"] == "Brand is required."
        assert not _product_exists(name)
    finally:
        _cleanup(name)


def test_add_to_crm_rejects_missing_category(client):
    name = "ZZSYNC NoCat"
    _cleanup(name)
    _site_row()
    try:
        resp = client.post("/api/v1/sync/add_product", json={
            "site_id": SITE_ID,
            "name": name,
            "description": "",
            "brand": "ZZTEST BREND",
            "category": "",
        })
        assert resp.status_code == 400
        assert resp.get_json()["error"] == "Category is required."
        assert not _product_exists(name)
    finally:
        _cleanup(name)


def test_product_sync_js_redirects_and_requires_brand_category(client):
    """The modal's success handler navigates to edit_url instead of just
    reloading the table, and the save handler refuses a blank brand/category
    before any request is made."""
    html = client.get("/pricing/products/product_sync").data.decode()
    assert "edit_url" in html
    assert "window.location.href = target" in html
    assert "Brend je obavezan" in html
    assert "Kategorija je obavezna" in html
    assert 'id="add-brand" required' in html
    assert 'id="add-cat" required' in html
    for marker in (
        'id="add-source-short"',
        'id="add-source-long"',
        'id="add-source-scope"',
        'data-copy-target="add-source-short"',
        'id="add-subtitle"',
        'id="add-intro"',
        'id="add-specs-rows"',
        'id="add-scope-rows"',
        'id="add-spec-row-template"',
        'id="add-scope-row-template"',
        "/api/v1/sync/product_source?site_id=",
        "js/description_rows.js",
        "description_structured",
        "specifications: specifications",
        "scope_of_delivery: scopeOfDelivery",
    ):
        assert marker in html
    assert 'id="add-desc"' not in html


def test_link_modal_load_callback_passes_options_as_single_argument(client):
    """The «Poveži» modal's TomSelect gets its options from a remote load()
    callback. TomSelect calls `callback(options)` — the old code used the
    jQuery-UI style `callback(null, options)`, so TomSelect fed null into
    setupOptions and the dropdown always came up empty ("search doesn't
    work", reported 2026-11-06; reproduced with jsdom against TomSelect
    2.2.2: 0 rendered options vs 2 with the single-argument form)."""
    html = client.get("/pricing/products/product_sync").data.decode()
    assert "callback(data.map(p => ({ id: p.id, name: p.name })));" in html
    assert "callback(null, data" not in html
