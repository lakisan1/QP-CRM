"""Artikal lifecycle, temporary queue, guarded delete and site-link URL.

User decisions 2026-12-15.  Tests use unique names because the suite shares
one session database; assertions are membership-based.
"""

import sqlite3
import time

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import product_alias_service as aliases
from qp_crm.services import product_catalog_service as catalog
from qp_crm.shared.auth import create_user, get_db, get_user_modules, set_user_modules

PREFIX = "ZZLIFE"


def _db():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    return conn


def _new_product(name, status="aktivan", regime="qty", item_type="deo",
                 brand="TestBrand", category="TestCat", site_product_id=None):
    conn = _db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type, "
            "tracking_regime, status, site_product_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?);",
            (name, brand, category, item_type, regime, status, site_product_id),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _row(product_id):
    conn = _db()
    try:
        return conn.execute(
            "SELECT * FROM products WHERE id = ?;", (product_id,)
        ).fetchone()
    finally:
        conn.close()


def _scalar(sql, params=()):
    conn = _db()
    try:
        row = conn.execute(sql, params).fetchone()
        return None if row is None else row[0]
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def _session_db(temp_db):
    yield


@pytest.fixture()
def pricing_client():
    return login_client(app.test_client(), "pricing")


# ---------------------------------------------------------------------------
# status transitions
# ---------------------------------------------------------------------------

def test_temporary_cannot_become_active_without_required_fields():
    pid = _new_product(
        f"{PREFIX} incomplete", status="privremen",
        brand=None, category=None,
    )
    ok, message = catalog.change_status(pid, "aktivan")
    assert not ok
    assert "brend" in message and "kategorija" in message
    assert _row(pid)["status"] == "privremen"


def test_active_inactive_roundtrip_stores_reason_and_successor():
    pid = _new_product(f"{PREFIX} deactivate")
    successor = _new_product(f"{PREFIX} successor")
    ok, message = catalog.change_status(
        pid, "neaktivan", note="više se ne nabavlja",
        replaced_by=successor, set_replaced_by=True,
    )
    assert ok, message
    row = _row(pid)
    assert row["status"] == "neaktivan"
    assert row["deactivation_note"] == "više se ne nabavlja"
    assert row["deactivated_at"]
    assert row["replaced_by"] == successor

    ok, message = catalog.change_status(pid, "aktivan")
    assert ok, message
    assert _row(pid)["status"] == "aktivan"
    # the last deactivation remains visible as history; the audit has the act
    assert _row(pid)["deactivation_note"] == "više se ne nabavlja"


def test_successor_cycle_is_refused():
    first = _new_product(f"{PREFIX} cycle-first")
    second = _new_product(f"{PREFIX} cycle-second")
    conn = _db()
    try:
        conn.execute("UPDATE products SET replaced_by = ? WHERE id = ?;", (second, first))
        conn.commit()
    finally:
        conn.close()
    ok, message = catalog.change_status(
        second, "neaktivan", replaced_by=first, set_replaced_by=True)
    assert not ok
    assert "ciklus" in message.lower()


def test_merged_source_is_terminal_for_status_actions():
    source = _new_product(f"{PREFIX} archived")
    conn = _db()
    try:
        conn.execute(
            "UPDATE products SET merged_into = ? WHERE id = ?;",
            (_new_product(f"{PREFIX} archive-target"), source),
        )
        conn.commit()
    finally:
        conn.close()
    ok, message = catalog.change_status(source, "aktivan")
    assert not ok
    assert "arhiviran" in message


def test_status_page_renders_and_deactivates(pricing_client):
    pid = _new_product(f"{PREFIX} page")
    resp = pricing_client.get(f"/pricing/products/{pid}/status")
    assert resp.status_code == 200
    assert b"Status artikla" in resp.data

    resp = pricing_client.post(
        f"/pricing/products/{pid}/status",
        data={
            "_csrf_token": csrf_token_for(pricing_client),
            "status": "neaktivan",
            "note": "test deaktivacije",
        },
    )
    assert resp.status_code == 302
    assert _row(pid)["status"] == "neaktivan"
    assert _row(pid)["deactivation_note"] == "test deaktivacije"


# ---------------------------------------------------------------------------
# temporary queue + audit
# ---------------------------------------------------------------------------

def test_queue_reads_created_audit_and_index_exists(pricing_client):
    conn = _db()
    try:
        triggers = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index';").fetchall()]
        assert "idx_audit_log_table_action_row_ts" in triggers
    finally:
        conn.close()

    pid = _new_product(f"{PREFIX} queue-audit", status="privremen")
    # The direct insert above already produced the one 'created' trigger row;
    # stamp it like a real request would. (A second created row would be
    # ignored -- the earliest one is the entry time.)
    conn = _db()
    try:
        conn.execute(
            "UPDATE audit_log SET username = 'test-user', source = 'web' "
            "WHERE table_name = 'products' AND row_id = ? AND action = 'created';",
            (pid,),
        )
        conn.commit()
    finally:
        conn.close()
    data = catalog.queue_page(page=1, per_page=100)
    item = next(row for row in data["rows"] if row["id"] == pid)
    assert item["created"]["username"] == "test-user"
    assert item["created"]["age"]
    assert item["context"] is not None

    html = pricing_client.get("/pricing/products/temporary").data.decode()
    assert f"{PREFIX} queue-audit" in html
    assert "test-user" in html


def test_warehouse_only_user_can_create_temporary_without_pricing():
    username = f"zzlife_wh_{time.time():.0f}"
    password = "WarehousePass1!"
    ok, message = create_user(
        username, password, password, role="staff", modules=["warehouse"])
    assert ok, message
    user = None
    try:
        client = login_client(app.test_client(), username, password)
        assert client.get("/pricing/products").status_code == 403
        assert client.get("/warehouse/products/quick").status_code == 200
        name = f"{PREFIX} quick warehouse"
        resp = client.post(
            "/warehouse/products/quick",
            data={
                "_csrf_token": csrf_token_for(client),
                "name": name,
                "item_type": "deo",
                "brand": "TestBrand",
                "category": "TestCat",
                "return_to": "/warehouse/intake",
            },
        )
        assert resp.status_code == 302
        assert "/warehouse/intake" in resp.headers["Location"]
        conn = _db()
        try:
            row = conn.execute(
                "SELECT * FROM products WHERE name = ?;", (name,)
            ).fetchone()
            assert row["status"] == "privremen"
            assert row["tracking_regime"] == "qty"
            audit = conn.execute(
                "SELECT action, username, source FROM audit_log "
                "WHERE table_name='products' AND row_id=? AND action='created';",
                (row["id"],),
            ).fetchone()
            assert audit["username"] == username
            assert audit["source"] == "web"
        finally:
            conn.close()
    finally:
        conn = _db()
        try:
            user = conn.execute(
                "SELECT id FROM users WHERE username = ?;", (username,)
            ).fetchone()
            if user:
                conn.execute("DELETE FROM user_modules WHERE user_id = ?;", (user["id"],))
                conn.execute("DELETE FROM users WHERE id = ?;", (user["id"],))
                conn.commit()
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# visibility + alias search
# ---------------------------------------------------------------------------

def test_pickers_respect_status_and_merge_marker():
    active = _new_product(f"{PREFIX} Visible Active", regime="qty")
    temp = _new_product(f"{PREFIX} Visible Temp", status="privremen", regime="qty")
    inactive = _new_product(f"{PREFIX} Visible Inactive", status="neaktivan", regime="qty")
    source = _new_product(f"{PREFIX} Visible Source", regime="qty")
    ok, summary = aliases.merge_products(source, active)
    assert ok, summary

    admin = login_client(app.test_client(), "admin")
    data = admin.get(
        "/warehouse/api/products?q=ZZLIFE%20Visible"
    ).json
    ids = {item["id"] for item in data["items"]}
    assert active in ids and temp in ids
    assert inactive not in ids and source not in ids

    data = admin.get(
        "/warehouse/api/products?trackable=1&include_inactive=1&q=ZZLIFE%20Visible"
    ).json
    ids = {item["id"] for item in data["items"]}
    assert inactive in ids and source not in ids

    pricing = login_client(app.test_client(), "pricing")
    html = pricing.get(
        "/pricing/products?search=ZZLIFE+Visible"
    ).data.decode()
    assert f"{PREFIX} Visible Active" in html
    assert f"{PREFIX} Visible Temp" in html
    # inactive rows are hidden by default now
    assert f"{PREFIX} Visible Inactive" not in html
    assert f"{PREFIX} Visible Source" not in html
    assert "Prikaži neaktivne" in html
    assert html.index("Without purchase price") < html.index("Prikaži neaktivne")

    shown_html = pricing.get(
        "/pricing/products?search=ZZLIFE+Visible&show_inactive=1"
    ).data.decode()
    assert f"{PREFIX} Visible Active" in shown_html
    assert f"{PREFIX} Visible Temp" in shown_html
    assert f"{PREFIX} Visible Inactive" in shown_html
    assert f"{PREFIX} Visible Source" not in shown_html

    # aliases participate in the search: old name leads to the survivor once
    alias_html = pricing.get(
        "/pricing/products?search=ZZLIFE+Visible+Source"
    ).data.decode()
    assert f"{PREFIX} Visible Active" in alias_html

    sale_html = pricing.get(
        "/sale/pricelist?search=ZZLIFE+Visible"
    ).data.decode()
    assert f"{PREFIX} Visible Active" in sale_html
    assert f"{PREFIX} Visible Temp" not in sale_html
    assert f"{PREFIX} Visible Inactive" not in sale_html


def test_api_list_defaults_to_active_and_hides_merged():
    active = _new_product(f"{PREFIX} API Active", regime="qty")
    temp = _new_product(f"{PREFIX} API Temp", status="privremen", regime="qty")
    source = _new_product(f"{PREFIX} API Source", regime="qty")
    aliases.merge_products(source, active)

    admin = login_client(app.test_client(), "admin")
    data = admin.get("/api/v1/products?search=ZZLIFE%20API").json["data"]
    assert active in {p["id"] for p in data}
    assert temp not in {p["id"] for p in data}
    assert source not in {p["id"] for p in data}

    data = admin.get("/api/v1/products?search=ZZLIFE%20API&status=all").json["data"]
    assert temp in {p["id"] for p in data}
    assert source not in {p["id"] for p in data}


# ---------------------------------------------------------------------------
# delete guard
# ---------------------------------------------------------------------------

def test_delete_unused_product_removes_prices(pricing_client):
    name = f"{PREFIX} Delete Unused"
    pid = _new_product(name)
    conn = _db()
    try:
        conn.execute(
            "INSERT INTO prices (product_id, date, base_price) VALUES (?, '2026-01-01', 10);",
            (pid,),
        )
        conn.commit()
    finally:
        conn.close()
    resp = pricing_client.post(
        f"/pricing/products/{pid}/delete",
        data={"_csrf_token": csrf_token_for(pricing_client)},
    )
    assert resp.status_code == 302
    assert _row(pid) is None
    assert _scalar("SELECT COUNT(*) FROM prices WHERE product_id = ?;", (pid,)) == 0


def test_delete_is_refused_when_used_or_site_linked(pricing_client):
    used = _new_product(f"{PREFIX} Delete Used")
    linked = _new_product(f"{PREFIX} Delete Linked")
    site_id = _scalar("SELECT COALESCE(MAX(id), 0) + 1 FROM site_products;")
    conn = _db()
    try:
        conn.execute(
            "INSERT INTO site_products (id, name) VALUES (?, ?);",
            (site_id, f"{PREFIX} site"),
        )
        conn.execute(
            "UPDATE products SET site_product_id = ? WHERE id = ?;",
            (site_id, linked),
        )
        offer_id = conn.execute(
            "INSERT INTO offers (offer_number, date) VALUES (?, '2026-01-01');",
            (f"{PREFIX}-del-offer",),
        ).lastrowid
        conn.execute(
            "INSERT INTO offer_items (offer_id, product_id, item_name, quantity, "
            "unit_price, line_net) VALUES (?, ?, 'x', 1, 1, 1);",
            (offer_id, used),
        )
        conn.commit()
    finally:
        conn.close()
    for pid in (used, linked):
        resp = pricing_client.post(
            f"/pricing/products/{pid}/delete",
            data={"_csrf_token": csrf_token_for(pricing_client)},
        )
        assert resp.status_code == 302
        assert _row(pid) is not None, f"product {pid} should be blocked"


def test_api_delete_refuses_used_product_with_409(admin_client):
    pid = _new_product(f"{PREFIX} API Delete Used")
    conn = _db()
    try:
        offer_id = conn.execute(
            "INSERT INTO offers (offer_number, date) VALUES (?, '2026-01-01');",
            (f"{PREFIX}-api-del",),
        ).lastrowid
        conn.execute(
            "INSERT INTO offer_items (offer_id, product_id, item_name, quantity, "
            "unit_price, line_net) VALUES (?, ?, 'x', 1, 1, 1);",
            (offer_id, pid),
        )
        conn.commit()
    finally:
        conn.close()
    resp = admin_client.delete(f"/api/v1/products/{pid}")
    assert resp.status_code == 409
    assert _row(pid) is not None


# ---------------------------------------------------------------------------
# merge integration (marker, site link, preview)
# ---------------------------------------------------------------------------

def test_merge_preview_and_site_link_transfer():
    target = _new_product(f"{PREFIX} merge target", regime="qty")
    site_id = _scalar("SELECT COALESCE(MAX(id), 0) + 1 FROM site_products;")
    source = _new_product(
        f"{PREFIX} merge source", status="privremen", regime="qty",
        site_product_id=site_id,
    )
    conn = _db()
    try:
        conn.execute(
            "INSERT INTO site_products (id, name, url) VALUES (?, ?, ?);",
            (site_id, f"{PREFIX} site source", "https://autoservisnaoprema.com/p/x"),
        )
        conn.execute(
            "UPDATE products SET website_url = ? WHERE id = ?;",
            ("https://autoservisnaoprema.com/p/x", source),
        )
        conn.commit()
    finally:
        conn.close()

    ok, preview = aliases.merge_preview(source, target)
    assert ok, preview
    assert preview["site_link"]["moves"] is True
    assert preview["counts"]["prices.product_id"] == 0

    ok, summary = aliases.merge_products(source, target)
    assert ok, summary
    target_row = _row(target)
    source_row = _row(source)
    assert target_row["site_product_id"] == site_id
    assert target_row["website_url"] == "https://autoservisnaoprema.com/p/x"
    assert source_row["site_product_id"] is None
    assert source_row["merged_into"] == target
    assert target_row["status"] == "aktivan"


def test_merge_refuses_different_tracking_regimes():
    source = _new_product(f"{PREFIX} regime source", regime="qty")
    target = _new_product(f"{PREFIX} regime target", regime="serialized")
    ok, message = aliases.merge_products(source, target)
    assert not ok
    assert "režim" in message
    assert _row(source)["merged_into"] is None


def test_dismissed_suggestion_is_not_offered_again():
    source = _new_product(f"{PREFIX} suggestion source", status="privremen")
    candidate = _new_product(f"{PREFIX} suggestion source extended")
    found = catalog.find_suggestions(source)
    assert candidate in {row["id"] for row in found}
    ok, message = catalog.dismiss_suggestion(source, candidate)
    assert ok, message
    assert catalog.find_suggestions(source) == []


def test_complete_temporary_can_become_active():
    pid = _new_product(f"{PREFIX} complete temp", status="privremen")
    ok, message = catalog.change_status(pid, "aktivan")
    assert ok, message
    assert _row(pid)["status"] == "aktivan"


def test_similar_name_needs_explicit_confirmation_on_add(pricing_client):
    base = _new_product(f"{PREFIX} warn base")
    new_name = f"{PREFIX} warn base extended"
    data = {
        "_csrf_token": csrf_token_for(pricing_client),
        "name": new_name,
        "category": "TestCat",
        "brand": "TestBrand",
        "description": "opis",
        "item_type": "proizvod",
    }
    resp = pricing_client.post("/pricing/products/add", data=data, follow_redirects=True)
    assert resp.status_code == 200
    assert "Postoje slični artikli" in resp.data.decode()
    assert _scalar("SELECT id FROM products WHERE name = ?;", (new_name,)) is None

    data["confirm_similar"] = "1"
    resp = pricing_client.post("/pricing/products/add", data=data, follow_redirects=True)
    assert resp.status_code == 200
    created = _scalar("SELECT id FROM products WHERE name = ?;", (new_name,))
    assert created is not None
    assert base != created


def test_auditless_temporary_shows_unknown_entry():
    pid = _new_product(f"{PREFIX} no audit", status="privremen")
    conn = _db()
    try:
        conn.execute(
            "DELETE FROM audit_log WHERE table_name='products' AND row_id=? "
            "AND action='created';", (pid,),
        )
        conn.commit()
    finally:
        conn.close()
    data = catalog.queue_page(page=1, per_page=100)
    item = next(row for row in data["rows"] if row["id"] == pid)
    assert item["created"] is None


def test_site_link_fills_website_url_and_unlink_clears_it(pricing_client):
    site_id = _scalar("SELECT COALESCE(MAX(id), 0) + 1 FROM site_products;")
    conn = _db()
    try:
        conn.execute(
            "INSERT INTO site_products (id, name, url) VALUES (?, ?, ?);",
            (site_id, f"{PREFIX} link site", "https://autoservisnaoprema.com/p/link"),
        )
        conn.commit()
    finally:
        conn.close()
    pid = _new_product(f"{PREFIX} link product")
    resp = pricing_client.post(
        "/api/v1/sync/link", json={"product_id": pid, "site_id": site_id})
    assert resp.status_code == 200
    assert _row(pid)["site_product_id"] == site_id
    assert _row(pid)["website_url"] == "https://autoservisnaoprema.com/p/link"

    resp = pricing_client.post(
        "/api/v1/sync/unlink", json={"product_id": pid})
    assert resp.status_code == 200
    assert _row(pid)["site_product_id"] is None
    assert _row(pid)["website_url"] is None


def test_temporary_cannot_be_linked_to_site(pricing_client):
    site_id = _scalar("SELECT COALESCE(MAX(id), 0) + 1 FROM site_products;")
    conn = _db()
    try:
        conn.execute(
            "INSERT INTO site_products (id, name, url) VALUES (?, ?, ?);",
            (site_id, f"{PREFIX} temp link site", "https://autoservisnaoprema.com/p/t"),
        )
        conn.commit()
    finally:
        conn.close()
    pid = _new_product(f"{PREFIX} temp link", status="privremen")
    resp = pricing_client.post(
        "/api/v1/sync/link", json={"product_id": pid, "site_id": site_id})
    assert resp.status_code == 400
    assert _row(pid)["site_product_id"] is None


def test_merge_refuses_two_different_site_links():
    site_a = _scalar("SELECT COALESCE(MAX(id), 0) + 1 FROM site_products;")
    site_b = site_a + 1
    conn = _db()
    try:
        conn.execute(
            "INSERT INTO site_products (id, name, url) VALUES (?, ?, ?);",
            (site_a, f"{PREFIX} conflict a", "https://autoservisnaoprema.com/a"),
        )
        conn.execute(
            "INSERT INTO site_products (id, name, url) VALUES (?, ?, ?);",
            (site_b, f"{PREFIX} conflict b", "https://autoservisnaoprema.com/b"),
        )
        conn.commit()
    finally:
        conn.close()
    source = _new_product(f"{PREFIX} conflict source", site_product_id=site_a)
    target = _new_product(f"{PREFIX} conflict target", site_product_id=site_b)
    ok, message = aliases.merge_products(source, target)
    assert not ok
    assert "link" in message.lower()
    assert _row(source)["site_product_id"] == site_a
    assert _row(target)["site_product_id"] == site_b


def test_merged_source_cannot_be_hard_deleted():
    target = _new_product(f"{PREFIX} delete merge target")
    source = _new_product(f"{PREFIX} delete merge source")
    ok, message = aliases.merge_products(source, target)
    assert ok, message
    ok, message, _product = catalog.delete_if_unused(source)
    assert not ok
    assert "spojen" in message


def test_merge_flattens_successor_pointers():
    old = _new_product(f"{PREFIX} old successor-pointer")
    source = _new_product(f"{PREFIX} successor source")
    target = _new_product(f"{PREFIX} successor target")
    conn = _db()
    try:
        conn.execute(
            "UPDATE products SET replaced_by = ? WHERE id = ?;", (source, old))
        conn.commit()
    finally:
        conn.close()
    ok, summary = aliases.merge_products(source, target)
    assert ok, summary
    assert summary["replaced_by_repointed"] == 1
    assert _row(old)["replaced_by"] == target


def test_merge_route_previews_and_executes(pricing_client):
    source = _new_product(f"{PREFIX} route merge source", status="privremen")
    target = _new_product(f"{PREFIX} route merge target")
    resp = pricing_client.get(
        f"/pricing/products/{source}/merge?target_id={target}")
    assert resp.status_code == 200
    html = resp.data.decode()
    assert "Pregled spajanja" in html
    assert f"{PREFIX} route merge target" in html

    resp = pricing_client.post(
        f"/pricing/products/{source}/merge",
        data={
            "_csrf_token": csrf_token_for(pricing_client),
            "target_id": str(target),
        },
    )
    assert resp.status_code == 302
    assert _row(source)["merged_into"] == target
    assert _row(target)["status"] == "aktivan"


def test_temporary_queue_route_renders_with_suggestions(pricing_client):
    source = _new_product(f"{PREFIX} queue route source", status="privremen")
    candidate = _new_product(f"{PREFIX} queue route source extended")
    html = pricing_client.get("/pricing/products/temporary").data.decode()
    assert f"{PREFIX} queue route source" in html
    assert f"{PREFIX} queue route source extended" in html
    assert f"/pricing/products/{source}/merge" in html
    # the direct "spoji" suggestion points at the candidate
    assert f"target_id={candidate}" in html


def test_inactive_and_temporary_articles_cannot_be_added_to_a_new_offer_line(offer_client):
    inactive = _new_product(f"{PREFIX} offer inactive", status="neaktivan")
    temp = _new_product(f"{PREFIX} offer temp", status="privremen")
    conn = _db()
    try:
        offer_id = conn.execute(
            "INSERT INTO offers (offer_number, date) VALUES (?, '2026-01-01');",
            (f"{PREFIX}-offer-block",),
        ).lastrowid
        conn.commit()
    finally:
        conn.close()
    for product in (inactive, temp):
        resp = offer_client.post(
            f"/offer/offers/{offer_id}/edit",
            data={
                "_csrf_token": csrf_token_for(offer_client),
                "action": "add_item",
                "product_id": str(product),
                "quantity": "1",
                "unit_price": "10",
            },
        )
        assert resp.status_code == 400
    assert _scalar(
        "SELECT COUNT(*) FROM offer_items WHERE offer_id = ?;", (offer_id,)
    ) == 0


def test_suggestion_uses_shared_warehouse_context():
    brand = f"{PREFIX} WH brand"
    category = f"{PREFIX} WH cat"
    temp = _new_product(
        f"{PREFIX} WH temp", status="privremen", brand=brand, category=category)
    candidate = _new_product(
        f"{PREFIX} WH candidate", brand=brand, category=category)
    conn = _db()
    try:
        warehouse_id = conn.execute(
            "SELECT id FROM warehouses WHERE is_active = 1 ORDER BY id LIMIT 1;"
        ).fetchone()["id"]
        for pid in (temp, candidate):
            conn.execute(
                "INSERT INTO stock_movements (product_id, qty, direction, reason, "
                "moved_at, warehouse_id) VALUES (?, 1, 'in', 'purchase_in', "
                "'2026-01-01', ?);", (pid, warehouse_id),
            )
        conn.commit()
    finally:
        conn.close()
    found = catalog.find_suggestions(temp)
    match = next((s for s in found if s["id"] == candidate), None)
    assert match is not None
    assert "isti magacin" in match["reasons"]


def test_status_change_is_in_edit_form_not_the_actions_column(pricing_client):
    pid = _new_product(f"{PREFIX} edit status")
    edit_html = pricing_client.get(
        f"/pricing/products/{pid}/edit").data.decode()
    assert "Status artikla" in edit_html
    assert 'name="status"' in edit_html
    assert "Promeni status" in edit_html
    assert "confirm(" in edit_html
    assert "Da li si siguran" in edit_html

    list_html = pricing_client.get(
        "/pricing/products?search=" + f"{PREFIX}+edit+status".replace(" ", "+")
    ).data.decode()
    assert f"/pricing/products/{pid}/status" not in list_html
