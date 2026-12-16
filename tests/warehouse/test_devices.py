"""Device-table tests (P5-ROBA, 2026-12-10).

Pins the Excel-replacement lifecycle end to end:

    to_order -> ordered -> in_stock -> delivered          (+ loan/test/return)

and the rules the user stated explicitly: one row per machine, exact arrival
and delivery timestamps, a delivered device leaves the ACTIVE table but keeps
its history, serial numbers are optional until arrival, and nothing is ever
deleted (scrap/return are transitions).

The package conftest deletes every row these tests create (children first),
so the shared session database is left as found.
"""
import itertools

import pytest

from conftest import csrf_token_for, login_client

from qp_crm.services import device_service as devices
from qp_crm.shared.auth import get_user_modules, set_user_modules
from qp_crm.shared.db import get_db


_SEQ = itertools.count(1)


def _db(temp_db):
    return temp_db


def _new_product(name, brand="Hofmann", category="Geodyna",
                 regime="serialized", min_stock=None, product_code=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, item_type, brand, category, "
            "tracking_regime, min_stock, product_code) "
            "VALUES (?, 'proizvod', ?, ?, ?, ?, ?);",
            (name, brand, category, regime, min_stock, product_code),
        )
        product_id = cur.lastrowid
        conn.commit()
        return product_id
    finally:
        conn.close()


def _contact(name):
    # A main billing address gives the contact the virtual "Glavna adresa"
    # site (contact_location_id = 0), which delivery now requires.
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO contacts (display_name, kind, billing_address, city) "
            "VALUES (?, 'company', 'Test adresa 1', 'Beograd');",
            (name,))
        contact_id = cur.lastrowid
        conn.commit()
        return contact_id
    finally:
        conn.close()


def _warehouse():
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id FROM warehouses WHERE is_active = 1 ORDER BY name LIMIT 1;"
        ).fetchone()
    finally:
        conn.close()
    return row["id"] if row else None


def _create(product_id=None, status="in_stock", **kwargs):
    """create_device + the mandatory warehouse for 'in_stock' (2026-12-10)."""
    if status == "in_stock" and kwargs.get("warehouse_id") is None:
        kwargs["warehouse_id"] = _warehouse()
    return devices.create_device(product_id=product_id, status=status, **kwargs)


def _device(device_id):
    return devices.get_device(device_id)


def _movements(device_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM stock_movements WHERE equipment_id = ? "
            "ORDER BY id;", (device_id,)).fetchall()
    finally:
        conn.close()


@pytest.fixture()
def product_id(temp_db):
    # products.name is UNIQUE (case-insensitive): every test gets its own row.
    return _new_product(f"Test uređaj 7340 {next(_SEQ)}")


@pytest.fixture()
def client():
    from qp_crm.main import app
    return app.test_client()


# ---------------------------------------------------------------------------
# service: lifecycle
# ---------------------------------------------------------------------------

def test_create_to_order_has_no_movement(product_id):
    ok, device_id = _create(
        product_id=product_id, status="to_order", customer_name="Kupac A",
        payment_status="deposit")
    assert ok, device_id
    device = _device(device_id)
    assert device["status"] == "to_order"
    assert device["custodian_type"] == "supplier"
    assert device["payment_status"] == "deposit"
    assert device["customer_name"] == "Kupac A"
    assert _movements(device_id) == []


def test_order_then_receive_sets_exact_timestamps(product_id):
    ok, device_id = _create(product_id=product_id,
                                          status="to_order")
    assert ok
    ok, message = devices.mark_ordered(
        device_id, ordered_at="2026-12-01", expected_at="2026-12-20")
    assert ok, message
    device = _device(device_id)
    assert device["status"] == "ordered"
    assert device["ordered_at"] == "2026-12-01"
    assert device["expected_at"] == "2026-12-20"
    assert _movements(device_id) == []  # ordering is not a physical move

    ok, message = devices.receive_device(device_id, warehouse_id=_warehouse(), serial_number="SN-42",
                                         arrived_at="2026-12-15T09:30:00+00:00")
    assert ok, message
    device = _device(device_id)
    assert device["status"] == "in_stock"
    assert device["custodian_type"] == "warehouse"
    assert device["serial_number"] == "SN-42"
    assert device["arrived_at"] == "2026-12-15T09:30:00+00:00"
    movements = _movements(device_id)
    assert len(movements) == 1
    assert movements[0]["direction"] == "in"
    assert movements[0]["reason"] == "purchase_in"


def test_deliver_requires_customer_and_leaves_active_table(product_id):
    contact_id = _contact("Kupac isporuka DOO")
    ok, device_id = _create(product_id=product_id,
                                          status="in_stock")
    assert ok
    ok, message = devices.deliver_device(device_id)
    assert not ok and "kupca" in message.lower()

    ok, message = devices.deliver_device(
        device_id, customer_contact_id=contact_id, contact_location_id=0,
        payment_status="paid",
        delivered_at="2026-12-16T14:05:00+00:00")
    assert ok, message
    device = _device(device_id)
    assert device["status"] == "delivered"
    assert device["custodian_type"] == "customer"
    assert device["delivered_at"] == "2026-12-16T14:05:00+00:00"
    assert device["payment_status"] == "paid"
    movements = _movements(device_id)
    assert movements[-1]["direction"] == "out"
    assert movements[-1]["reason"] == "sale"
    assert movements[-1]["contact_id"] == contact_id

    active = devices.list_device_groups()
    assert all(d["id"] != device_id
               for group in active["groups"] for d in group["devices"])
    everything = devices.list_device_groups(include_delivered=True)
    assert any(d["id"] == device_id
               for group in everything["groups"] for d in group["devices"])


def test_return_from_customer_clears_promise_but_keeps_history(product_id):
    contact_id = _contact("Kupac povraćaj DOO")
    ok, device_id = _create(product_id=product_id,
                                          status="in_stock")
    assert ok
    devices.deliver_device(device_id, customer_contact_id=contact_id, contact_location_id=0)
    ok, message = devices.return_device(device_id, warehouse_id=_warehouse(), note="Nije odgovaralo")
    assert ok, message
    device = _device(device_id)
    assert device["status"] == "in_stock"
    assert device["customer_contact_id"] is None
    assert device["customer_name"] is None
    assert device["delivered_at"] is None
    reasons = [m["reason"] for m in _movements(device_id)]
    assert reasons == ["sale", "return"]


def test_test_demo_and_loan_are_custody_out(product_id):
    contact_id = _contact("Kupac test DOO")
    ok, device_id = _create(product_id=product_id,
                                          status="in_stock")
    assert ok
    ok, message = devices.give_out(device_id, "test_demo",
                                   customer_contact_id=contact_id,
                                   contact_location_id=0)
    assert ok, message
    assert _device(device_id)["status"] == "test_demo"
    assert _movements(device_id)[-1]["reason"] == "test_demo"

    ok, message = devices.return_device(device_id, warehouse_id=_warehouse())
    assert ok, message
    ok, message = devices.give_out(device_id, "loaned",
                                   customer_contact_id=contact_id,
                                   contact_location_id=0)
    assert ok, message
    assert _device(device_id)["status"] == "loaned"
    assert _movements(device_id)[-1]["reason"] == "loan"


def test_scrap_is_terminal_and_never_deletes(product_id):
    ok, device_id = _create(product_id=product_id,
                                          status="in_stock")
    assert ok
    ok, message = devices.scrap_device(device_id, note="Nepopravljivo")
    assert ok, message
    device = _device(device_id)
    assert device["status"] == "scrapped"
    assert device["custodian_type"] == "scrap"
    assert _movements(device_id)[-1]["reason"] == "scrap"
    ok, message = devices.receive_device(device_id, warehouse_id=_warehouse())
    assert not ok
    ok, message = devices.deliver_device(
        device_id, customer_contact_id=_contact("Scrap Kupac DOO"),
        contact_location_id=0)
    assert not ok


def test_duplicate_serial_is_rejected(product_id):
    ok, first = _create(product_id=product_id, status="in_stock",
                                      serial_number="DUP-1")
    assert ok
    ok, message = _create(product_id=product_id,
                                        status="in_stock",
                                        serial_number="dup-1")
    assert not ok and "već postoji" in message
    ok, message = devices.receive_device(first, warehouse_id=_warehouse(), serial_number="DUP-1")
    assert not ok  # already in stock -> not receiving


def test_update_only_touches_given_fields(product_id):
    ok, device_id = _create(
        product_id=product_id, status="ordered", ordered_at="2026-12-01",
        notes="prva napomena")
    assert ok
    ok, message = devices.update_device(device_id, serial_number="SN-UPDATE-1")
    assert ok, message
    device = _device(device_id)
    assert device["serial_number"] == "SN-UPDATE-1"
    assert device["notes"] == "prva napomena"
    assert device["ordered_at"] == "2026-12-01"
    ok, message = devices.update_device(device_id, notes="")
    assert ok, message
    assert _device(device_id)["notes"] is None


def _second_warehouse():
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id, name FROM warehouses WHERE is_active = 1 "
            "ORDER BY name LIMIT 1 OFFSET 1;").fetchone()
    finally:
        conn.close()
    return row


def test_change_location_requires_note_and_records_transfer(product_id):
    ok, device_id = _create(product_id=product_id, status="in_stock")
    assert ok
    target = _second_warehouse()
    assert target is not None
    ok, message = devices.change_location(device_id, warehouse_id=target["id"])
    assert not ok and "Napomena" in message
    ok, message = devices.change_location(device_id, warehouse_id=target["id"],
                                         note="Premešteno u drugi magacin")
    assert ok, message
    assert _device(device_id)["location"] == target["name"]
    movement = _movements(device_id)[-1]
    assert movement["reason"] == "transfer"
    assert target["name"] in movement["note"]


# ---------------------------------------------------------------------------
# service: table read model
# ---------------------------------------------------------------------------

def test_groups_are_sorted_brand_category_machine(product_id):
    second = _new_product("AAA model", brand="Atek", category="Dizalice")
    ok, _ = _create(product_id=second, status="in_stock")
    assert ok
    ok, _ = _create(product_id=product_id, status="in_stock")
    assert ok
    groups = devices.list_device_groups()["groups"]
    keys = [(g["brand"], g["category"], g["product"]) for g in groups]
    assert keys == sorted(keys)


def test_filters_and_search(product_id):
    ok, device_id = _create(
        product_id=product_id, status="in_stock", serial_number="SRCH-77",
        customer_name="Pretraga Kupac")
    assert ok
    assert devices.list_device_groups(search="SRCH-77")["total"] == 1
    assert devices.list_device_groups(search="pretraga kupac")["total"] == 1
    assert devices.list_device_groups(search="nema-ovoga")["total"] == 0
    assert devices.list_device_groups(status="in_stock")["total"] >= 1
    assert devices.list_device_groups(brand="Hofmann")["stats"]["in_stock"] >= 1


def test_search_products_normalizes_diacritics(temp_db):
    # norm() strips diacritics on BOTH sides, so "cacak djakovo" finds the
    # product whose name carries "Čačak Đakovo".
    unique = f"Pretraga Čačak Đakovo {next(_SEQ)}"
    new_id = _new_product(unique)
    matches = devices.search_products("cacak djakovo", limit=50)
    assert any(p["id"] == new_id for p in matches)


def test_search_products_matches_product_code_and_numeric_id():
    code = f"ZZWH-CODE-{next(_SEQ)}"
    new_id = _new_product(f"Pretraga kod {next(_SEQ)}", product_code=code)

    by_code = devices.search_products(code, limit=50)
    assert any(p["id"] == new_id for p in by_code)
    by_id = devices.search_products(str(new_id), limit=50)
    assert any(p["id"] == new_id for p in by_id)


def test_device_table_search_matches_product_code_and_numeric_id():
    code = f"ZZWH-TABLE-{next(_SEQ)}"
    new_id = _new_product(f"Pretraga tabela {next(_SEQ)}", product_code=code)
    ok, _ = _create(product_id=new_id, status="in_stock")
    assert ok

    for term in (code, str(new_id)):
        result = devices.list_device_groups(search=term, include_qty=False)
        assert any(g["product_id"] == new_id for g in result["groups"]), term


def test_qty_group_search_matches_product_code_and_numeric_id():
    code = f"ZZWH-QTY-{next(_SEQ)}"
    new_id = _new_product(
        f"Pretraga količina {next(_SEQ)}", regime="qty", min_stock=5,
        product_code=code)

    for term in (code, str(new_id)):
        result = devices.list_device_groups(search=term, include_qty=True)
        assert any(g.get("is_qty") and g["product_id"] == new_id
                   for g in result["groups"]), term


# ---------------------------------------------------------------------------
# HTTP: the table + lifecycle actions + picker APIs
# ---------------------------------------------------------------------------

def _grant(client, username="rent"):
    login_client(client, username)
    uid = None
    conn = get_db()
    try:
        uid = conn.execute("SELECT id FROM users WHERE username = ?;",
                           (username,)).fetchone()["id"]
    finally:
        conn.close()
    set_user_modules(uid, list(set(get_user_modules(uid)) | {"warehouse"}))
    return uid


def test_device_table_renders_for_granted_staff(client, product_id):
    _grant(client)
    ok, device_id = _create(
        product_id=product_id, status="in_stock", serial_number="HTTP-1")
    assert ok
    response = client.get("/warehouse/")
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Tabela uređaja" in body
    assert "HTTP-1" in body


def test_device_new_and_deliver_roundtrip(client, product_id):
    _grant(client)
    token = csrf_token_for(client)
    customer_id = _contact("Kupac iz forme DOO")
    response = client.post("/warehouse/devices/new", data={
        "product_id": product_id, "status": "in_stock",
        "warehouse_id": _warehouse(), "customer_contact_id": customer_id,
        "payment_status": "paid",
        "serial_number": "HTTP-2", "_csrf_token": token,
    }, follow_redirects=False)
    assert response.status_code == 302
    conn = get_db()
    try:
        device_id = conn.execute(
            "SELECT id FROM equipment WHERE serial_number = 'HTTP-2';"
        ).fetchone()["id"]
    finally:
        conn.close()

    response = client.post(f"/warehouse/devices/{device_id}/deliver",
                           data={"_csrf_token": token,
                                 "customer_contact_id": customer_id,
                                 "contact_location_id": 0,
                                 "payment_status": "paid"})
    assert response.status_code == 302
    assert _device(device_id)["status"] == "delivered"


def test_device_receive_via_http(client, product_id):
    _grant(client)
    ok, device_id = _create(product_id=product_id,
                                          status="ordered")
    assert ok
    token = csrf_token_for(client)
    response = client.post(f"/warehouse/devices/{device_id}/receive",
                           data={"_csrf_token": token,
                                 "warehouse_id": _warehouse(),
                                 "serial_number": "HTTP-3"})
    assert response.status_code == 302
    device = _device(device_id)
    assert device["status"] == "in_stock"
    assert device["serial_number"] == "HTTP-3"


def test_picker_apis_are_json(client):
    _grant(client)
    products = client.get("/warehouse/api/products?q=geodyna").get_json()
    assert "items" in products
    contacts = client.get("/warehouse/api/contacts?q=a").get_json()
    assert "items" in contacts


def test_csrf_is_enforced_on_lifecycle_actions(client, product_id):
    _grant(client)
    ok, device_id = _create(product_id=product_id,
                                          status="in_stock")
    assert ok
    response = client.post(f"/warehouse/devices/{device_id}/scrap", data={})
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# pagination (user request 2026-12-10: pages like every other list)
# ---------------------------------------------------------------------------

def test_table_paginates_by_product_group(temp_db):
    brand = f"PageBrand{next(_SEQ)}"
    for index in range(3):
        pid = _new_product(f"{brand} model {index}", brand=brand,
                           category="Test")
        ok, _device_id = _create(product_id=pid,
                                               status="in_stock")
        assert ok
    first = devices.list_device_groups(brand=brand, per_page=2)
    assert first["total_groups"] == 3
    assert first["total_devices"] == 3
    assert first["total_pages"] == 2
    assert len(first["groups"]) == 2
    assert first["page"] == 1

    second = devices.list_device_groups(brand=brand, per_page=2, page=2)
    assert len(second["groups"]) == 1
    assert second["page"] == 2
    # a page beyond the end is clamped to the last page, never empty
    clamped = devices.list_device_groups(brand=brand, per_page=2, page=99)
    assert clamped["page"] == 2 and len(clamped["groups"]) == 1


def test_table_pagination_keeps_filters(client):
    _grant(client)
    brand = f"PageFilter{next(_SEQ)}"
    for index in range(2):
        pid = _new_product(f"{brand} model {index}", brand=brand)
        ok, _ = _create(product_id=pid, status="in_stock")
        assert ok
    # shrink the page size so the brand spans two pages, then restore it
    conn = get_db()
    had_setting = conn.execute(
        "SELECT 1 FROM global_settings WHERE key = 'default_items_per_page'"
    ).fetchone() is not None
    try:
        conn.execute(
            "INSERT OR REPLACE INTO global_settings (key, value) "
            "VALUES ('default_items_per_page', '1');")
        conn.commit()
        response = client.get(f"/warehouse/?brand={brand}&page=1")
        body = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Page 1 of 2" in body
        assert f"brand={brand}" in body  # pager links keep the active filter
        page_two = client.get(f"/warehouse/?brand={brand}&page=2")
        assert "Page 2 of 2" in page_two.get_data(as_text=True)
    finally:
        if had_setting:
            conn.execute(
                "UPDATE global_settings SET value = '25' "
                "WHERE key = 'default_items_per_page';")
        else:
            conn.execute(
                "DELETE FROM global_settings WHERE key = 'default_items_per_page';")
        conn.commit()
        conn.close()


def test_brand_panels_nest_categories_and_devices(temp_db):
    """The table layout (user request 2026-12-10): BREND panel -> category
    sub-heading -> devices. The service must expose exactly that nesting."""
    brand = f"NestBrand{next(_SEQ)}"
    first = _new_product(f"{brand} A", brand=brand, category="Cat A")
    second = _new_product(f"{brand} B", brand=brand, category="Cat B")
    assert _create(product_id=first, status="in_stock")[0]
    assert _create(product_id=second, status="ordered")[0]
    data = devices.list_device_groups(brand=brand)
    assert len(data["brands"]) == 1
    block = data["brands"][0]
    assert block["brand"] == brand
    assert [c["category"] for c in block["categories"]] == ["Cat A", "Cat B"]
    assert block["count"] == 2
    assert block["in_stock"] == 1 and block["ordered"] == 1
    assert block["categories"][0]["groups"][0]["devices"]


def test_product_band_separates_products(client):
    """Two products in ONE category: each gets its own product band (sub-
    heading) above its device rows, so the boundary is structural -- the old
    faint 2px line was unreadable on the dark theme."""
    _grant(client)
    brand = f"SepBrand{next(_SEQ)}"
    for index in range(2):
        pid = _new_product(f"{brand} model {index}", brand=brand,
                           category="SepCat")
        assert _create(product_id=pid, status="in_stock")[0]
    body = client.get(f"/warehouse/?brand={brand}").get_data(as_text=True)
    assert body.count('class="product-row"') == 2
    assert f"{brand} model 0" in body and f"{brand} model 1" in body
    assert "SepCat" in body


# ---------------------------------------------------------------------------
# location rules (user answers 2026-12-10)
# ---------------------------------------------------------------------------

def test_create_in_stock_requires_a_warehouse(product_id):
    ok, message = devices.create_device(product_id=product_id, status="in_stock")
    assert not ok
    assert "magacin" in message.lower()


def test_delivery_requires_a_customer_site(product_id):
    contact_id = _contact("Bez lokacije DOO")
    ok, device_id = _create(product_id=product_id)
    assert ok
    ok, message = devices.deliver_device(device_id, customer_contact_id=contact_id)
    assert not ok and "lokaciju" in message.lower()


def test_delivery_can_add_a_new_site_inline(client, product_id):
    """The "+ Dodaj novu lokaciju" fields on the delivery form: the site is
    created for the customer and the device is delivered to it in one POST."""
    _grant(client)
    customer_id = _contact("Kupac nova lokacija DOO")
    ok, device_id = _create(product_id=product_id)
    assert ok
    token = csrf_token_for(client)
    response = client.post(f"/warehouse/devices/{device_id}/deliver", data={
        "_csrf_token": token,
        "customer_contact_id": customer_id,
        "new_location_name": "Nova hala",
        "new_location_address": "Industrijska 5",
        "new_location_city": "Novi Sad",
        "payment_status": "paid",
    })
    assert response.status_code == 302
    device = _device(device_id)
    assert device["status"] == "delivered"
    assert "Industrijska 5" in device["location"]
    assert "Novi Sad" in device["location"]
    conn = get_db()
    try:
        site = conn.execute(
            "SELECT * FROM contact_locations WHERE contact_id = ? AND name = 'Nova hala';",
            (customer_id,)).fetchone()
    finally:
        conn.close()
    assert site is not None


def test_delivered_device_can_move_to_another_customer_site(product_id):
    contact_id = _contact("Kupac sa dve hale DOO")
    ok, device_id = _create(product_id=product_id)
    assert ok
    assert devices.deliver_device(device_id, customer_contact_id=contact_id,
                                  contact_location_id=0)[0]
    # add a second site and move the device there, with a mandatory note
    from qp_crm.services import contact_service
    ok, site_id = contact_service.create_contact_location(
        contact_id, "Druga hala", address="Druga 7", city="Beograd")
    assert ok
    ok, message = devices.change_location(device_id, contact_location_id=site_id,
                                         note="Premešteno u drugu halu")
    assert ok, message
    assert _device(device_id)["contact_location_id"] == site_id
    assert _movements(device_id)[-1]["reason"] == "transfer"


def test_return_requires_a_warehouse_and_clears_the_site(product_id):
    contact_id = _contact("Kupac povratak DOO")
    ok, device_id = _create(product_id=product_id)
    assert ok
    assert devices.deliver_device(device_id, customer_contact_id=contact_id,
                                  contact_location_id=0)[0]
    ok, message = devices.return_device(device_id)
    assert not ok and "magacin" in message.lower()
    ok, message = devices.return_device(device_id, warehouse_id=_warehouse())
    assert ok, message
    device = _device(device_id)
    assert device["status"] == "in_stock"
    assert device["contact_location_id"] is None
    assert device["location"]


def test_quick_payment_switch_via_header_buttons(client, product_id):
    """Header payment pills (user request 2026-12-10): one POST changes the
    payment state and returns to the device page; garbage is ignored."""
    _grant(client)
    ok, device_id = _create(product_id=product_id)
    assert ok
    token = csrf_token_for(client)
    response = client.post(f"/warehouse/devices/{device_id}/payment",
                           data={"_csrf_token": token,
                                 "payment_status": "deposit"})
    assert response.status_code == 302
    assert _device(device_id)["payment_status"] == "deposit"

    client.post(f"/warehouse/devices/{device_id}/payment",
                data={"_csrf_token": token, "payment_status": "nonsense"})
    assert _device(device_id)["payment_status"] == "deposit"


# ---------------------------------------------------------------------------
# quantity-tracked products in the SAME table (user request 2026-12-10)
# ---------------------------------------------------------------------------

def _stock(pid, qty):
    from qp_crm.services import warehouse_service as wh
    ok, result = wh.record_movement(product_id=pid, qty=qty, direction="in",
                                    reason="purchase_in")
    assert ok, result


def test_qty_product_is_a_row_in_the_table(client):
    _grant(client)
    brand = f"QtyBrand{next(_SEQ)}"
    name = f"{brand} filter ulja"
    pid = _new_product(name, brand=brand, category="Delovi", regime="qty")
    _stock(pid, 12)
    body = client.get(f"/warehouse/?brand={brand}").get_data(as_text=True)
    assert name in body
    assert "— (količinski)" in body
    assert "Na stanju: 12" in body
    # No action column on the list (user request 2026-12-11: actions only on
    # the device page). The qty product name links into its Ulaz/Izlaz screen.
    assert "Akcije" not in body
    assert "Ulaz/Izlaz" in body


def test_qty_product_below_minimum_is_flagged(client):
    _grant(client)
    brand = f"QtyLow{next(_SEQ)}"
    name = f"{brand} zaptivke"
    pid = _new_product(name, brand=brand, category="Delovi", regime="qty",
                       min_stock=5)
    _stock(pid, 3)
    body = client.get(f"/warehouse/?brand={brand}").get_data(as_text=True)
    assert name in body
    assert "Ispod minimuma: 3" in body


def test_qty_rows_hidden_behind_a_status_filter(client):
    _grant(client)
    brand = f"QtyStat{next(_SEQ)}"
    name = f"{brand} ulje"
    pid = _new_product(name, brand=brand, category="Delovi", regime="qty")
    _stock(pid, 7)
    # status filters address device lifecycle, which qty products don't have
    body = client.get(f"/warehouse/?brand={brand}&status=in_stock").get_data(as_text=True)
    assert name not in body


# ---------------------------------------------------------------------------
# new-device form: the customer is always from the Imenik (2026-12-10)
# ---------------------------------------------------------------------------

def test_new_device_requires_a_customer(client, product_id):
    _grant(client)
    token = csrf_token_for(client)
    response = client.post("/warehouse/devices/new", data={
        "product_id": product_id, "status": "in_stock",
        "warehouse_id": _warehouse(), "_csrf_token": token,
    }, follow_redirects=True)
    body = response.get_data(as_text=True)
    assert "Kupac je obavezan" in body
    conn = get_db()
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM equipment WHERE product_id = ?;",
            (product_id,)).fetchone()[0]
    finally:
        conn.close()
    assert count == 0


def test_free_text_customer_is_not_accepted(client, product_id):
    """The old 'ili kupac kao slobodan tekst' field is gone: posting
    customer_name alone must NOT create a customer."""
    _grant(client)
    token = csrf_token_for(client)
    client.post("/warehouse/devices/new", data={
        "product_id": product_id, "status": "in_stock",
        "warehouse_id": _warehouse(),
        "customer_name": "Slobodan Tekst DOO", "_csrf_token": token,
    })
    conn = get_db()
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM equipment WHERE product_id = ?;",
            (product_id,)).fetchone()[0]
    finally:
        conn.close()
    assert count == 0


def test_new_device_form_links_and_no_free_text(client):
    _grant(client)
    body = client.get("/warehouse/devices/new").get_data(as_text=True)
    assert 'name="customer_name"' not in body
    assert "data-add-url" in body
    assert "+ Dodaj proizvod" in body
    assert "+ Kreiraj kupca" in body


def test_new_device_requires_explicit_status_and_payment(client, product_id):
    _grant(client)
    token = csrf_token_for(client)
    customer_id = _contact("Obavezno Stanje Kupac DOO")
    base = {"product_id": product_id, "warehouse_id": _warehouse(),
            "customer_contact_id": customer_id,
            "serial_number": "REQ-1", "_csrf_token": token}

    # no status
    body = client.post("/warehouse/devices/new",
                       data={**base, "payment_status": "paid"},
                       follow_redirects=True).get_data(as_text=True)
    assert "Izaberi status" in body

    # status but no payment
    body = client.post("/warehouse/devices/new",
                       data={**base, "status": "in_stock"},
                       follow_redirects=True).get_data(as_text=True)
    assert "Izaberi plaćanje" in body

    conn = get_db()
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM equipment WHERE serial_number = 'REQ-1';"
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == 0

    # both selected -> created
    response = client.post("/warehouse/devices/new",
                           data={**base, "status": "in_stock",
                                 "payment_status": "unpaid"})
    assert response.status_code == 302
    conn = get_db()
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM equipment WHERE serial_number = 'REQ-1';"
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == 1


def test_sve_chip_shows_every_status_and_scrapped_filters(client):
    """User request 2026-12-11: the combined archive chip became "Sve" --
    everything (active + delivered + scrapped) in one view, while the
    "Rashodovano" chip narrows to scrapped only."""
    _grant(client)
    brand = f"ArchBrand{next(_SEQ)}"
    contact_id = _contact("Arch Kupac DOO")

    active_pid = _new_product(f"{brand} aktivan", brand=brand, category="Test")
    ok, active_id = _create(product_id=active_pid, status="in_stock",
                            serial_number=f"{brand}-A")
    assert ok

    delivered_pid = _new_product(f"{brand} isporucen", brand=brand, category="Test")
    ok, delivered_id = _create(product_id=delivered_pid, status="in_stock",
                               serial_number=f"{brand}-D")
    assert ok
    assert devices.deliver_device(delivered_id, customer_contact_id=contact_id,
                                  contact_location_id=0)[0]

    scrapped_pid = _new_product(f"{brand} rashodovan", brand=brand, category="Test")
    ok, scrapped_id = _create(product_id=scrapped_pid, status="in_stock",
                              serial_number=f"{brand}-S")
    assert ok
    assert devices.scrap_device(scrapped_id)[0]

    everything = client.get(
        f"/warehouse/?brand={brand}&all=1").get_data(as_text=True)
    assert f"{brand}-A" in everything
    assert f"{brand}-D" in everything
    assert f"{brand}-S" in everything
    assert ">Sve <" in everything

    scrapped = client.get(
        f"/warehouse/?brand={brand}&status=scrapped").get_data(as_text=True)
    assert f"{brand}-S" in scrapped
    assert f"{brand}-A" not in scrapped
    assert f"{brand}-D" not in scrapped


def test_device_new_rejects_untracked_product(client):
    """Services/software are untracked: the picker hides them, the page warns
    when one arrives via return_to, and the POST is refused (2026-12-11)."""
    _grant(client)
    brand = f"Untracked{next(_SEQ)}"
    name = f"{brand} usluga"
    pid = _new_product(name, brand=brand, category="Usluge", regime="untracked")
    token = csrf_token_for(client)
    customer_id = _contact("Untracked Kupac DOO")

    form = client.get(f"/warehouse/devices/new?product_id={pid}").get_data(as_text=True)
    assert "se ne prati u magacinu" in form

    body = client.post("/warehouse/devices/new", data={
        "product_id": pid, "status": "in_stock",
        "warehouse_id": _warehouse(), "customer_contact_id": customer_id,
        "payment_status": "paid", "serial_number": "UN-1",
        "_csrf_token": token,
    }, follow_redirects=True).get_data(as_text=True)
    assert "se ne prati u magacinu" in body
    conn = get_db()
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM equipment WHERE product_id = ?;", (pid,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == 0

    payload = client.get(
        f"/warehouse/api/products?q={name}&trackable=1").get_json()
    assert all(item["id"] != pid for item in payload["items"])
