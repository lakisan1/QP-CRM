"""Product Sync page UI contract (user request 2026-12-15).

The page follows the rest of the pricing app: controls and table live in
cards, filters are the blue type-chip controls from the product list, search
filters live (min 3 chars, 250 ms debounce) and has a reset button. One
unified table always shows a QP side and a WEB side; a missing side stays a
full-width placeholder instead of a separate section/table.
"""

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.auth import get_db


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def test_controls_use_cards_blue_chips_and_live_search(client):
    html = client.get("/pricing/products/product_sync").data.decode()
    assert "Ručno poređenje proizvoda" not in html
    assert 'class="card sync-controls-card"' in html
    assert 'class="type-chip"' in html
    assert 'type="radio" name="sync-filter"' in html
    assert 'aria-label="Filter proizvoda"' in html
    assert 'value="suggested"' in html
    assert 'value="suggested" checked' in html
    assert 'value="all" checked' not in html
    assert "let currentFilter = 'suggested';" in html
    assert "Predlozi" in html
    assert "Nepovezani" not in html
    assert 'id="search-q"' in html
    assert 'aria-label="Pretraga po imenu"' in html
    assert 'id="btn-reset-search"' in html
    assert 'id="btn-search"' not in html
    assert "setTimeout(runSearchNow, 250)" in html
    assert "value.length < 3" in html
    assert "sync-section" not in html


def test_one_unified_qp_web_table(client):
    html = client.get("/pricing/products/product_sync").data.decode()
    assert 'class="card sync-table-card"' in html
    assert 'class="sync-sticky-head"' in html
    assert 'class="sync-sticky-crm">CRM</div>' in html
    assert 'class="sync-sticky-web">WEB</div>' in html
    assert 'class="sync-sticky-action">Akcija</div>' in html
    assert 'class="action-head" aria-label="Akcija"' in html
    assert "QP</div>" not in html
    assert 'class="btn btn-primary" id="add-save"' in html
    assert 'class="btn btn-primary btn-sm" data-add="' in html
    assert "position: sticky" in html
    assert "app-header-offset" in html
    assert "crmProductUrlTemplate" in html
    assert "pricing/products/0/prices" in html
    assert "buildSyncRows" in html
    assert "renderSyncRow" in html
    assert "emptySide" in html
    # the old three separate section tables / headers are gone
    assert "section-header" not in html
    assert "Povezani / predloženi parovi" not in html
    assert "Samo na sajtu — fali u CRM-u" not in html
    assert "Samo u CRM-u" not in html


def test_suggested_filter_returns_only_suggestions(client):
    match_name = "ZZSYNC UI suggested match"
    crm_only_name = "ZZSYNC UI suggested crm only"
    site_only_name = "ZZSYNC UI suggested site only"
    conn = get_db()
    try:
        cur = conn.cursor()
        site_a = cur.execute(
            "SELECT COALESCE(MAX(id), 0) + 1 FROM site_products;"
        ).fetchone()[0]
        site_b = site_a + 1
        cur.execute(
            "INSERT INTO site_products (id, name, url) VALUES (?, ?, ?);",
            (site_a, match_name, "https://example.com/suggested-match"),
        )
        cur.execute(
            "INSERT INTO site_products (id, name, url) VALUES (?, ?, ?);",
            (site_b, site_only_name, "https://example.com/suggested-site-only"),
        )
        cur.execute("INSERT INTO products (name) VALUES (?);", (match_name,))
        match_id = cur.lastrowid
        cur.execute("INSERT INTO products (name) VALUES (?);", (crm_only_name,))
        crm_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    try:
        resp = client.get("/api/v1/sync/table?filter=suggested")
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        pairs = {p["name"]: p for p in data["pairs"]}
        assert match_name in pairs
        assert pairs[match_name]["suggested"] is True
        assert pairs[match_name]["site_id"] == site_a
        assert all(p.get("suggested") for p in data["pairs"])
        assert data["crm_only"] == []
        assert data["site_only"] == []
    finally:
        conn = get_db()
        try:
            cur = conn.cursor()
            cur.execute(
                "DELETE FROM products WHERE id IN (?, ?);", (match_id, crm_id))
            cur.execute(
                "DELETE FROM site_products WHERE id IN (?, ?);", (site_a, site_b))
            conn.commit()
        finally:
            conn.close()


def test_site_source_endpoint_returns_readable_plain_text(client, monkeypatch):
    """The product sync modal's 'Podaci sa sajta' pane reads these raw texts."""
    from qp_crm.pricing import api_v1

    item = {
        "title": {"rendered": "Test proizvod"},
        "link": "https://example.com/proizvod/test",
        "excerpt": {
            "rendered": "<p>Kratak <strong>opis</strong>.</p><p>Druga rečenica.</p>"
        },
        "content": {
            "rendered": (
                "<p>Uvodni tekst.</p><ul><li>Prva stavka</li>"
                "<li>Druga stavka</li></ul>"
                "<table><tr><td>Nosivost</td><td>5 t</td></tr></table>"
            )
        },
        "acf": {"included_items": "Mašina\nPribor"},
    }

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return item

    def fake_get(url, **kwargs):
        assert url.endswith("/product/88")
        return FakeResponse()

    monkeypatch.setattr(api_v1.http_requests, "get", fake_get)
    resp = client.get("/api/v1/sync/product_source?site_id=88")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["site_id"] == 88
    assert data["name"] == "Test proizvod"
    assert data["url"] == "https://example.com/proizvod/test"
    assert data["short_description"] == "Kratak opis.\nDruga rečenica."
    assert data["description"] == (
        "Uvodni tekst.\n- Prva stavka\n- Druga stavka\n\nNosivost | 5 t"
    )
    assert data["included_items"] == "Mašina\nPribor"
    assert "<" not in data["short_description"]
    assert "<" not in data["description"]

    missing = client.get("/api/v1/sync/product_source")
    assert missing.status_code == 400
