"""Product Sync: bidirectional link dialog, unlinked search, fuzzy suggestions.

User requests (2026-12-16):
* The "Poveži" action must exist on CRM-only rows too, not just on site-only
  rows (linking CRM -> site was previously impossible from the table).
* The search inside the "Poveži" dialogs must not offer products that are
  already linked to the other side.
* Pair suggestions must be more aggressive: more wrong candidates that can
  be ignored, rather than missing real pairs.  Suggestions do not hide the
  manual CRM-only / site-only rows, so an ignored suggestion is harmless.
"""

import pytest

from conftest import login_client
from qp_crm.pricing import api_v1
from qp_crm.main import app
from qp_crm.shared.db import get_db

PREFIX = "ZZSYNCLINK"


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
            "DELETE FROM site_sync_ignored_pairs "
            "WHERE product_id IN (SELECT id FROM products WHERE name LIKE ?) "
            "OR site_id IN (SELECT id FROM site_products WHERE name LIKE ?);",
            (PREFIX + "%", PREFIX + "%"),
        )
        cur.execute(
            "DELETE FROM site_sync_ignored_products "
            "WHERE (side = 'crm' AND entity_id IN "
            "(SELECT id FROM products WHERE name LIKE ?)) "
            "OR (side = 'site' AND entity_id IN "
            "(SELECT id FROM site_products WHERE name LIKE ?));",
            (PREFIX + "%", PREFIX + "%"),
        )
        cur.execute("DELETE FROM products WHERE name LIKE ?;", (PREFIX + "%",))
        cur.execute(
            "DELETE FROM site_products WHERE name LIKE ?;", (PREFIX + "%",)
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _clean_state():
    _cleanup()
    yield
    _cleanup()


def _insert_product(name, brand=None, status="aktivan", product_code=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, brand, status, product_code) "
            "VALUES (?, ?, ?, ?);",
            (name, brand, status, product_code),
        )
        product_id = cur.lastrowid
        conn.commit()
        return product_id
    finally:
        conn.close()


def _insert_site(name, brand=None, category=None, sku=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        site_id = cur.execute(
            "SELECT COALESCE(MAX(id), 0) + 1 FROM site_products;"
        ).fetchone()[0]
        cur.execute(
            "INSERT INTO site_products "
            "(id, name, url, brand_name, cat_name, sku) "
            "VALUES (?, ?, ?, ?, ?, ?);",
            (site_id, name, f"https://example.com/{site_id}", brand, category,
             sku),
        )
        conn.commit()
        return site_id
    finally:
        conn.close()


def test_sync_page_offers_crm_to_site_link_dialog(client):
    html = client.get("/pricing/products/product_sync").data.decode()
    assert 'data-link-crm="' in html
    assert "openLinkCrm" in html
    assert 'id="link-crm-modal"' in html
    assert 'id="link-site-select"' in html
    assert "Poveži sa proizvodom na sajtu" in html
    assert "/api/v1/sync/site_products" in html
    assert "products?per_page=50&unlinked=1" in html
    assert 'id="add-product-code"' in html
    assert "r.data.product_code" in html


def test_fetch_loading_indicator_has_animated_dots(client):
    html = client.get("/pricing/products/product_sync").data.decode()
    assert "Povlačenje snapshot-a sa sajta... (može potrajati)" in html
    assert "+ loadingDots()" in html
    assert 'class="loading-dots"' in html
    assert "sync-dot-scale" in html
    assert "prefers-reduced-motion" in html


def test_crm_only_product_can_be_linked_to_a_site_product(client):
    product_id = _insert_product(PREFIX + " CRM only product", brand="EAE")
    site_id = _insert_site(PREFIX + " Site product", brand="EAE")

    table = client.get(
        f"/api/v1/sync/table?filter=site_missing&q={PREFIX}"
    ).get_json()["data"]
    assert product_id in {row["product_id"] for row in table["crm_only"]}

    resp = client.post("/api/v1/sync/link", json={
        "product_id": product_id,
        "site_id": site_id,
    })
    assert resp.status_code == 200
    assert resp.get_json()["success"] is True

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT site_product_id, website_url FROM products WHERE id = ?;",
            (product_id,),
        ).fetchone()
    finally:
        conn.close()
    assert row["site_product_id"] == site_id
    assert row["website_url"] == f"https://example.com/{site_id}"


def test_link_search_excludes_already_linked_products(client):
    linked_crm = _insert_product(PREFIX + " CRM linked", brand="EAE")
    free_crm = _insert_product(PREFIX + " CRM free", brand="EAE")
    linked_site = _insert_site(PREFIX + " Site linked", brand="EAE")
    free_site = _insert_site(PREFIX + " Site free", brand="EAE")

    link = client.post("/api/v1/sync/link", json={
        "product_id": linked_crm,
        "site_id": linked_site,
    })
    assert link.status_code == 200

    crm_rows = client.get(
        f"/api/v1/products?search={PREFIX}&unlinked=1&per_page=100"
    ).get_json()["data"]
    crm_ids = {row["id"] for row in crm_rows}
    assert free_crm in crm_ids
    assert linked_crm not in crm_ids

    site_rows = client.get(
        f"/api/v1/sync/site_products?search={PREFIX}"
    ).get_json()["data"]
    site_ids = {row["id"] for row in site_rows}
    assert free_site in site_ids
    assert linked_site not in site_ids


def test_suggestions_match_models_and_article_codes(client):
    model_crm = _insert_product(
        PREFIX + " EAE EE62CE 6.0T", brand="EAE"
    )
    model_site = _insert_site(PREFIX + " EAE 62C | 6T", brand="EAE")
    code_crm = _insert_product(
        PREFIX + " 023-1905-000 Podnožje sa posudom", brand="MECLUBE"
    )
    code_site = _insert_site(
        PREFIX + " Tankvana metalna Art. 023-1905-000", brand="MeClube"
    )

    data = client.get(
        f"/api/v1/sync/table?filter=suggested&q={PREFIX}"
    ).get_json()["data"]
    pairs = {(p["product_id"], p["site_id"]): p for p in data["pairs"]}

    assert (model_crm, model_site) in pairs
    assert pairs[(model_crm, model_site)]["suggested"] is True
    assert (code_crm, code_site) in pairs
    assert "šifra" in pairs[(code_crm, code_site)]["match_reason"]


def test_multiple_suggestions_are_offered_without_hiding_manual_rows(client):
    product_id = _insert_product(PREFIX + " EE62C 4.2t", brand="EAE")
    site_a = _insert_site(PREFIX + " EAE 62C 4.2t", brand="EAE")
    site_b = _insert_site(PREFIX + " EAE 62C 4.5t", brand="EAE")

    suggested = client.get(
        f"/api/v1/sync/table?filter=suggested&q={PREFIX}"
    ).get_json()["data"]["pairs"]
    offered_sites = {
        p["site_id"] for p in suggested if p["product_id"] == product_id
    }
    assert {site_a, site_b} <= offered_sites

    everything = client.get(
        f"/api/v1/sync/table?filter=all&q={PREFIX}"
    ).get_json()["data"]
    assert product_id in {
        row["product_id"] for row in everything["crm_only"]
    }
    assert {site_a, site_b} <= {
        row["site_id"] for row in everything["site_only"]
    }


def test_ignore_pair_hides_suggestion_and_can_be_restored(client):
    product_id = _insert_product(PREFIX + " EE62C 4.2t", brand="EAE")
    site_id = _insert_site(PREFIX + " EAE 62C 4.2t", brand="EAE")

    suggested = client.get(
        f"/api/v1/sync/table?filter=suggested&q={PREFIX}"
    ).get_json()["data"]["pairs"]
    assert any(
        p["product_id"] == product_id and p["site_id"] == site_id
        for p in suggested
    )

    ignored = client.post("/api/v1/sync/ignore", json={
        "product_id": product_id,
        "site_id": site_id,
    })
    assert ignored.status_code == 200
    assert ignored.get_json()["success"] is True

    suggested = client.get(
        f"/api/v1/sync/table?filter=suggested&q={PREFIX}"
    ).get_json()["data"]["pairs"]
    assert not any(
        p["product_id"] == product_id and p["site_id"] == site_id
        for p in suggested
    )
    ignored_table = client.get(
        f"/api/v1/sync/table?filter=ignored&q={PREFIX}"
    ).get_json()["data"]
    assert any(
        p.get("ignored") and p["product_id"] == product_id
        and p["site_id"] == site_id
        for p in ignored_table["pairs"]
    )

    restored = client.post("/api/v1/sync/unignore", json={
        "product_id": product_id,
        "site_id": site_id,
    })
    assert restored.status_code == 200
    suggested = client.get(
        f"/api/v1/sync/table?filter=suggested&q={PREFIX}"
    ).get_json()["data"]["pairs"]
    assert any(
        p["product_id"] == product_id and p["site_id"] == site_id
        for p in suggested
    )


def test_ignore_crm_product_hides_it_from_site_missing(client):
    product_id = _insert_product(PREFIX + " CRM ignore me", brand="EAE")
    resp = client.post(
        "/api/v1/sync/ignore", json={"product_id": product_id}
    )
    assert resp.status_code == 200

    missing = client.get(
        f"/api/v1/sync/table?filter=site_missing&q={PREFIX}"
    ).get_json()["data"]["crm_only"]
    assert product_id not in {row["product_id"] for row in missing}

    ignored = client.get(
        f"/api/v1/sync/table?filter=ignored&q={PREFIX}"
    ).get_json()["data"]["crm_only"]
    assert any(
        row["product_id"] == product_id and row.get("ignored")
        for row in ignored
    )

    assert client.post(
        "/api/v1/sync/unignore", json={"product_id": product_id}
    ).status_code == 200
    missing = client.get(
        f"/api/v1/sync/table?filter=site_missing&q={PREFIX}"
    ).get_json()["data"]["crm_only"]
    assert product_id in {row["product_id"] for row in missing}


def test_ignore_site_product_hides_it_from_crm_missing(client):
    site_id = _insert_site(PREFIX + " Site ignore me", brand="EAE")
    resp = client.post("/api/v1/sync/ignore", json={"site_id": site_id})
    assert resp.status_code == 200

    missing = client.get(
        f"/api/v1/sync/table?filter=crm_missing&q={PREFIX}"
    ).get_json()["data"]["site_only"]
    assert site_id not in {row["site_id"] for row in missing}

    ignored = client.get(
        f"/api/v1/sync/table?filter=ignored&q={PREFIX}"
    ).get_json()["data"]["site_only"]
    assert any(
        row["site_id"] == site_id and row.get("ignored")
        for row in ignored
    )

    assert client.post(
        "/api/v1/sync/unignore", json={"site_id": site_id}
    ).status_code == 200
    missing = client.get(
        f"/api/v1/sync/table?filter=crm_missing&q={PREFIX}"
    ).get_json()["data"]["site_only"]
    assert site_id in {row["site_id"] for row in missing}


def test_sync_search_matches_code_brand_category_and_ids(client):
    product_id = _insert_product(
        PREFIX + " CRM code search", brand="EAE",
        product_code="ZZSYNCCODE123",
    )
    site_id = _insert_site(
        PREFIX + " Site brand search",
        brand="ZZSYNCBRAND", category="ZZSYNCCAT",
    )

    by_code = client.get(
        f"/api/v1/sync/table?filter=site_missing&q={PREFIX}+CRM+code+search"
    ).get_json()["data"]["crm_only"]
    assert product_id in {row["product_id"] for row in by_code}
    by_code = client.get(
        "/api/v1/sync/table?filter=site_missing&q=ZZSYNCCODE123"
    ).get_json()["data"]["crm_only"]
    assert product_id in {row["product_id"] for row in by_code}

    by_brand = client.get(
        "/api/v1/sync/table?filter=crm_missing&q=ZZSYNCBRAND"
    ).get_json()["data"]["site_only"]
    assert site_id in {row["site_id"] for row in by_brand}
    by_category = client.get(
        "/api/v1/sync/table?filter=crm_missing&q=ZZSYNCCAT"
    ).get_json()["data"]["site_only"]
    assert site_id in {row["site_id"] for row in by_category}


def test_ignore_buttons_and_double_click_guards_are_present(client):
    html = client.get("/pricing/products/product_sync").data.decode()
    assert 'value="ignored"' in html
    assert "Ignorisani" in html
    assert "Ignoriši" in html
    assert 'data-ignore-pair="' in html
    assert 'data-ignore-crm="' in html
    assert 'data-ignore-site="' in html
    assert "Poveži sa sajtom" in html
    assert "Poveži sa CRM-om" in html
    assert "Potvrdi vezu" in html
    assert "if (btn && btn.disabled) return;" in html
    assert "saveBtn.disabled = true" in html


def test_sync_rows_expose_only_crm_product_code(client):
    product_id = _insert_product(
        PREFIX + " CRM with code", brand="EAE",
        product_code="ZZSYNCID42",
    )
    site_id = _insert_site(PREFIX + " Site with id", brand="EAE")

    data = client.get(
        f"/api/v1/sync/table?filter=site_missing&q={PREFIX}"
    ).get_json()["data"]
    row = next(
        r for r in data["crm_only"] if r["product_id"] == product_id
    )
    assert row["product_code"] == "ZZSYNCID42"

    site_data = client.get(
        f"/api/v1/sync/table?filter=crm_missing&q={PREFIX}"
    ).get_json()["data"]
    assert any(r["site_id"] == site_id for r in site_data["site_only"])

    html = client.get("/pricing/products/product_sync").data.decode()
    assert "šifra:" in html
    assert 'class="sync-sub"' in html
    assert "crmSub" in html
    assert "Sajt ID:" not in html
    assert "siteSub" not in html


def test_add_crm_product_copies_site_sku_to_product_code(client):
    site_id = _insert_site(PREFIX + " SKU site", brand="EAE",
                           sku="ZZSYNC-SKU-001")
    name = PREFIX + " SKU CRM"
    resp = client.post("/api/v1/sync/add_product", json={
        "site_id": site_id,
        "name": name,
        "description": "",
        "brand": "EAE",
        "category": "ZZSYNC Kategorija",
        "image_url": "",
    })
    assert resp.status_code == 200
    product_id = resp.get_json()["data"]["product_id"]
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT product_code FROM products WHERE id = ?;", (product_id,)
        ).fetchone()
    finally:
        conn.close()
    assert row["product_code"] == "ZZSYNC-SKU-001"


def test_add_crm_product_prefers_explicit_product_code(client):
    site_id = _insert_site(PREFIX + " SKU site explicit", brand="EAE",
                           sku="SITE-SKU")
    name = PREFIX + " SKU CRM explicit"
    resp = client.post("/api/v1/sync/add_product", json={
        "site_id": site_id,
        "name": name,
        "description": "",
        "brand": "EAE",
        "category": "ZZSYNC Kategorija",
        "image_url": "",
        "product_code": "DIALOG-CODE",
    })
    assert resp.status_code == 200
    product_id = resp.get_json()["data"]["product_id"]
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT product_code FROM products WHERE id = ?;", (product_id,)
        ).fetchone()
    finally:
        conn.close()
    assert row["product_code"] == "DIALOG-CODE"


def test_product_info_supplies_site_sku_as_product_code(client, monkeypatch):
    site_id = _insert_site(PREFIX + " product info", brand="EAE", sku=None)

    class FakeResponse:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    def fake_get(url, **kwargs):
        if url.endswith("/product_brand") or url.endswith("/product_cat"):
            return FakeResponse([])
        if "/wc/store/products/" in url:
            return FakeResponse({"id": site_id, "sku": "STORE-SKU-9"})
        if url.endswith(f"/product/{site_id}"):
            return FakeResponse({
                "id": site_id,
                "title": {"rendered": PREFIX + " product info"},
                "link": "https://example.com/site",
                "product_brand": [],
                "product_cat": [],
                "featured_media": 0,
                "excerpt": {"rendered": ""},
                "content": {"rendered": ""},
                "acf": {},
            })
        raise AssertionError("unexpected URL: " + url)

    monkeypatch.setattr(api_v1.http_requests, "get", fake_get)
    resp = client.get(f"/api/v1/sync/product_info?site_id={site_id}")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["product_code"] == "STORE-SKU-9"
