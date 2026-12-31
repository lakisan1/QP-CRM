"""Route smoke tests for the new Magacin tabs."""
import io
import itertools
import re
from urllib.parse import quote

from pypdf import PdfReader

from conftest import csrf_token_for, login_client

from qp_crm.main import app
from qp_crm.services import contact_service, stock_service as stock
from qp_crm.shared.auth import DEFAULT_PASSWORDS
from qp_crm.shared.db import get_db

_SEQ = itertools.count(1)


def _client():
    return login_client(app.test_client(), "admin", DEFAULT_PASSWORDS["admin"])


def _product(regime):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, item_type, brand, category, tracking_regime, status) "
            "VALUES (?, ?, 'TestBrand', 'TestCat', ?, 'aktivan');",
            (f"TEST UI STOCK {next(_SEQ)}", "proizvod" if regime == "serialized" else "deo", regime),
        )
        pid = cur.lastrowid
        conn.commit()
        return pid
    finally:
        conn.close()


def _catalog_product(name, item_type, status, tracking_regime,
                     brand="TestBrand", category="TestCat"):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, item_type, brand, category, "
            "tracking_regime, status) VALUES (?, ?, ?, ?, ?, ?);",
            (name, item_type, brand, category, tracking_regime, status),
        )
        pid = cur.lastrowid
        conn.commit()
        return pid
    finally:
        conn.close()


def _contact(name, role="client"):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO contacts (kind, display_name, billing_address, city) "
            "VALUES ('company', ?, 'Test adresa 1', 'Beograd');", (name,),
        )
        cid = cur.lastrowid
        cur.execute("INSERT INTO contact_roles (contact_id, role) VALUES (?, ?);", (cid, role))
        conn.commit()
        return cid
    finally:
        conn.close()


def _warehouse():
    conn = get_db()
    try:
        return conn.execute(
            "SELECT id FROM warehouses WHERE is_active = 1 ORDER BY id LIMIT 1;"
        ).fetchone()["id"]
    finally:
        conn.close()


def test_new_tabs_and_empty_forms_render():
    client = _client()
    for path in (
        "/warehouse/", "/warehouse/manager/unpaid",
        "/warehouse/worker/", "/warehouse/worker/stock",
        "/warehouse/worker/in/new", "/warehouse/worker/import/existing",
        "/warehouse/worker/return", "/warehouse/worker/return/unit",
        "/warehouse/worker/return/qty", "/warehouse/worker/deliver",
        "/warehouse/worker/transfer",
        "/warehouse/worker/deliver/unit", "/warehouse/worker/deliver/qty",
        "/warehouse/worker/transfer/unit", "/warehouse/worker/transfer/qty",
        "/warehouse/service/",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "Magacin" in response.get_data(as_text=True), path
        if path == "/warehouse/worker/":
            body = response.get_data(as_text=True)
            assert body.index(">Ulaz<") < body.index(">Izlaz<") < body.index(">Interni prenos<")
            assert body.index(">Interni prenos<") < body.index(">Povrat od kupca<")
            assert "Novo na stanje" in body
            assert "Prijem po porudžbini" not in body
            assert "Uvezi postojeći" in body
            assert "Povrat od kupca" in body
            assert "Isporuka kupcu" in body
            assert "Premeštanje" in body
            assert "Spremno za isporuku" not in body


def test_worker_new_stock_and_manager_product_detail():
    client = _client()
    product = _product("serialized")
    warehouse = _warehouse()
    body = client.get(f"/warehouse/manager/product/{product}").get_data(as_text=True)
    assert "Dodaj zaduženje" in body
    assert "Dodaj porudžbinu" in body
    assert 'class="stock-form-grid cols-3"' in body
    assert 'class="stock-form-grid cols-2"' in body
    assert 'name="qty" step="1" min="1"' in body
    assert 'step="0.01"' not in body

    token = csrf_token_for(client)
    response = client.post(
        "/warehouse/worker/in/new",
        data={
            "_csrf_token": token,
            "product_id": product,
            "location": f"warehouse:{warehouse}",
            "serial_number": "UI-IN-1",
            "note": "test",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    unit = stock.find_unit_by_serial("UI-IN-1")
    assert unit is not None
    assert unit["status"] == "in_stock"


def test_manager_order_then_worker_receives_partial():
    client = _client()
    product = _product("serialized")
    warehouse = _warehouse()
    token = csrf_token_for(client)
    response = client.post(
        f"/warehouse/manager/product/{product}/order",
        data={
            "_csrf_token": token,
            "qty": "2",
            "expected_at": "2027-01-15",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    order = stock.list_orders(product_id=product)[0]
    page = client.get(
        f"/warehouse/worker/order/{order['id']}/receive").get_data(as_text=True)
    assert page.count('name="serials"') == 2
    assert "Serijski broj 1" in page and "Serijski broj 2" in page
    response = client.post(
        f"/warehouse/worker/order/{order['id']}/receive",
        data={
            "_csrf_token": token,
            "location": f"warehouse:{warehouse}",
            "qty": "1",
            "serials": "UI-ORDER-1",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert stock.get_order(order["id"])["received_qty"] == 1
    assert stock.find_unit_by_serial("UI-ORDER-1")["status"] == "in_stock"


def test_worker_delivery_service_and_return_routes():
    client = _client()
    customer = _contact("TEST UI CUSTOMER")
    product = _product("serialized")
    warehouse = _warehouse()
    ok, unit_id = stock.create_unit(product, "UI-DELIVER-1", "warehouse", warehouse)
    assert ok, unit_id
    token = csrf_token_for(client)
    response = client.post(
        "/warehouse/worker/deliver/unit",
        data={
            "_csrf_token": token,
            "serial_number": "UI-DELIVER-1",
            "customer_contact_id": customer,
            "contact_location_id": "0",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert stock.find_unit_by_serial("UI-DELIVER-1")["status"] == "delivered"

    service_page = client.get("/warehouse/service/").get_data(as_text=True)
    assert "UI-DELIVER-1" not in service_page
    assert "Kod kupca — može na servis" not in service_page

    response = client.post(
        f"/warehouse/service/unit/{unit_id}/return",
        data={
            "_csrf_token": token,
            "location": f"warehouse:{warehouse}",
            "action": "service",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert stock.find_unit_by_serial("UI-DELIVER-1")["status"] == "in_service"
    service_page = client.get("/warehouse/service/").get_data(as_text=True)
    assert "UI-DELIVER-1" in service_page
    assert "Ušlo na servis" in service_page
    assert re.search(r"\d{2}\.\d{2}\.\d{4}\.\s+\d{2}:\d{2}", service_page)
    assert "Da li si siguran" in service_page
    in_service = stock.list_units(status="in_service")
    assert any(u["serial_number"] == "UI-DELIVER-1" and u["service_in_at"]
               for u in in_service)
    response = client.post(
        f"/warehouse/service/unit/{unit_id}/to-customer",
        data={"_csrf_token": token, "contact_location_id": "0"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert stock.find_unit_by_serial("UI-DELIVER-1")["status"] == "delivered"


def test_import_existing_device_is_delivered_and_paid_by_default():
    client = _client()
    customer = _contact("TEST UI LEGACY CUSTOMER")
    product = _product("serialized")
    token = csrf_token_for(client)
    response = client.post(
        "/warehouse/worker/import/existing",
        data={
            "_csrf_token": token,
            "product_id": product,
            "serial_number": "UI-LEGACY-1",
            "customer_contact_id": customer,
            "contact_location_id": "0",
            "payment_status": "paid",
            "imported_at": "2026-12-30",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    unit = stock.find_unit_by_serial("UI-LEGACY-1")
    assert unit["status"] == "delivered"
    assert unit["owner_contact_id"] == customer
    obligation = stock.get_obligation(unit["obligation_id"])
    assert obligation["payment_status"] == "paid"
    assert obligation["delivered_qty"] == 1


def test_contact_stock_card_and_contact_merge_keep_stock_references():
    client = _client()
    keep = _contact("TEST UI KEEP CUSTOMER")
    drop = _contact("TEST UI DROP CUSTOMER")
    product = _product("serialized")
    warehouse = _warehouse()
    ok, unit_id = stock.create_unit(
        product, "UI-CONTACT-MERGE-1", "warehouse", warehouse)
    assert ok, unit_id
    ok, _ = stock.deliver_unit(unit_id, drop, 0)
    assert ok
    html = client.get(f"/contacts/contacts/{drop}").get_data(as_text=True)
    assert "Vrati nama" not in html
    assert "Na servis" not in html
    assert "UI-CONTACT-MERGE-1" in html

    ok, _ = contact_service.merge_contacts(keep, drop)
    assert ok
    unit = stock.find_unit_by_serial("UI-CONTACT-MERGE-1")
    assert unit["owner_contact_id"] == keep
    assert unit["location_id"] == keep
    assert unit["location_kind"] == "customer"
    assert stock.get_obligation(unit["obligation_id"])["customer_contact_id"] == keep


def test_contact_quantity_return_reduces_obligation_and_returns_to_stock():
    client = _client()
    customer = _contact("TEST UI QTY RETURN CUSTOMER")
    product = _product("qty")
    warehouse = _warehouse()
    ok, message = stock.add_quantity_stock(product, 3, "warehouse", warehouse)
    assert ok, message
    ok, obligation_id = stock.create_obligation(product, 3, customer, "paid")
    assert ok, obligation_id
    ok, message = stock.deliver_quantity(
        product, 2, "warehouse", warehouse, customer, 0,
        obligation_id=obligation_id)
    assert ok, message
    html = client.get(f"/contacts/contacts/{customer}").get_data(as_text=True)
    assert "Vrati količinu" not in html
    token = csrf_token_for(client)
    response = client.post(
        "/warehouse/service/quantity/return",
        data={
            "_csrf_token": token,
            "next": f"/contacts/contacts/{customer}",
            "obligation_id": str(obligation_id),
            "product_id": str(product),
            "customer_contact_id": str(customer),
            "qty": "1",
            "location": f"warehouse:{warehouse}",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["Location"] == f"/contacts/contacts/{customer}"
    obligation = stock.get_obligation(obligation_id)
    assert obligation["delivered_qty"] == 1
    assert obligation["returned_qty"] == 1
    assert stock.quantity_balance(product, "warehouse", warehouse) == 2


def test_manager_live_search_filters_and_excludes_non_warehouse_products():
    client = _client()
    prefix = "ZZMGRSEARCH"
    _catalog_product(f"{prefix} Active", "proizvod", "aktivan", "serialized")
    _catalog_product(f"{prefix} Part", "deo", "aktivan", "qty")
    _catalog_product(f"{prefix} Service", "usluga", "aktivan", "untracked")
    _catalog_product(f"{prefix} Software", "softver", "aktivan", "untracked")
    _catalog_product(f"{prefix} Archived", "proizvod", "neaktivan", "serialized")

    full = client.get(f"/warehouse/?search={prefix}").get_data(as_text=True)
    assert 'data-live-search="1"' in full
    assert 'data-live-spinner="#product-search-spinner"' in full
    assert 'id="product-search-spinner"' in full
    assert "live_search.js" in full
    assert f"{prefix} Active" in full
    assert f"{prefix} Part" in full
    assert f"{prefix} Service" not in full
    assert f"{prefix} Software" not in full
    assert f"{prefix} Archived" not in full

    partial = client.get(f"/warehouse/?search={prefix}&partial=1")
    assert partial.status_code == 200
    fragment = partial.get_data(as_text=True)
    assert "<html" not in fragment
    assert "Filteri" not in fragment
    assert f"{prefix} Active" in fragment

    only_products = client.get(
        f"/warehouse/?search={prefix}&item_type=proizvod&partial=1")
    body = only_products.get_data(as_text=True)
    assert f"{prefix} Active" in body
    assert f"{prefix} Part" not in body


def test_manager_product_shows_shortage_warning_and_coverage_row():
    client = _client()
    customer = _contact("TEST UI SHORTAGE CUSTOMER")
    product = _product("serialized")
    ok, obligation_id = stock.create_obligation(product, 4, customer)
    assert ok, obligation_id
    html = client.get(f"/warehouse/manager/product/{product}").get_data(as_text=True)
    assert "Potražnja nije pokrivena" in html
    assert "Treba još naručiti" in html
    assert "Nedostaje još 4" in html
    assert "stock-payment-pill unpaid" in html
    assert '>Plaćanje</button>' not in html
    assert 'href="/warehouse/worker/order/' not in html
    cancel_url = f"/warehouse/manager/obligation/{obligation_id}/cancel"
    assert cancel_url not in html
    edit_html = client.get(
        f"/warehouse/manager/obligation/{obligation_id}/edit").get_data(as_text=True)
    assert cancel_url in edit_html
    token = csrf_token_for(client)
    response = client.post(
        f"/warehouse/manager/obligation/{obligation_id}/ordered",
        data={"_csrf_token": token},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "ne može označiti kao naručeno" in response.get_data(as_text=True)
    assert stock.get_obligation(obligation_id)["state"] == "open"


def test_manager_edit_and_cancel_obligation_and_order_routes():
    client = _client()
    customer = _contact("TEST UI EDIT CUSTOMER")
    product = _product("serialized")
    ok, obligation_id = stock.create_obligation(product, 5, customer)
    assert ok, obligation_id
    ok, order_id = stock.create_order(product, 2)
    assert ok, order_id
    token = csrf_token_for(client)

    assert client.get(
        f"/warehouse/manager/obligation/{obligation_id}/edit").status_code == 200
    response = client.post(
        f"/warehouse/manager/obligation/{obligation_id}/edit",
        data={"_csrf_token": token, "qty": "6", "note": "povećanje"},
        follow_redirects=True,
    )
    assert "novo zaduženje" in response.get_data(as_text=True)
    assert stock.get_obligation(obligation_id)["qty"] == 5

    client.post(
        f"/warehouse/manager/obligation/{obligation_id}/edit",
        data={"_csrf_token": token, "qty": "2", "note": "smanjeno"},
        follow_redirects=False,
    )
    assert stock.get_obligation(obligation_id)["qty"] == 2
    client.post(
        f"/warehouse/manager/obligation/{obligation_id}/cancel",
        data={"_csrf_token": token},
        follow_redirects=False,
    )
    assert stock.get_obligation(obligation_id)["cancelled_at"] is not None

    assert client.get(
        f"/warehouse/manager/order/{order_id}/edit").status_code == 200
    client.post(
        f"/warehouse/manager/order/{order_id}/edit",
        data={"_csrf_token": token, "qty": "3",
              "expected_at": "2027-02-01", "note": "ispravljeno"},
        follow_redirects=False,
    )
    order = stock.get_order(order_id)
    assert order["qty"] == 3
    assert order["expected_at"] == "2027-02-01"
    client.post(
        f"/warehouse/manager/order/{order_id}/cancel",
        data={"_csrf_token": token},
        follow_redirects=False,
    )
    assert stock.get_order(order_id)["cancelled_at"] is not None


def test_worker_stock_product_search_only_returns_in_stock():
    client = _client()
    prefix = "ZZSTOCKPICK"
    _catalog_product(f"{prefix} Empty", "proizvod", "aktivan", "serialized")
    stocked = _catalog_product(f"{prefix} Stocked", "deo", "aktivan", "qty")
    warehouse = _warehouse()
    ok, message = stock.add_quantity_stock(stocked, 2, "warehouse", warehouse)
    assert ok, message
    response = client.get(f"/warehouse/api/stock/products?q={prefix}")
    items = response.get_json()["items"]
    names = {item["name"] for item in items}
    assert f"{prefix} Stocked" in names
    assert f"{prefix} Empty" not in names


def test_worker_unified_delivery_and_transfer_choose_by_product_regime():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI UNIFIED CUSTOMER")
    token = csrf_token_for(client)

    serial_product = _product("serialized")
    ok, unit_id = stock.create_unit(
        serial_product, "UI-UNIFIED-SERIAL-1", "warehouse", warehouse)
    assert ok, unit_id
    client.post(
        "/warehouse/worker/deliver",
        data={
            "_csrf_token": token,
            "product_id": serial_product,
            "serial_number": "UI-UNIFIED-SERIAL-1",
            "customer_contact_id": customer,
            "contact_location_id": "0",
        },
        follow_redirects=False,
    )
    assert stock.find_unit_by_serial("UI-UNIFIED-SERIAL-1")["status"] == "delivered"

    qty_product = _product("qty")
    ok, message = stock.add_quantity_stock(qty_product, 5, "warehouse", warehouse)
    assert ok, message
    client.post(
        "/warehouse/worker/deliver",
        data={
            "_csrf_token": token,
            "product_id": qty_product,
            "qty": "2",
            "location": f"warehouse:{warehouse}",
            "customer_contact_id": customer,
            "contact_location_id": "0",
        },
        follow_redirects=False,
    )
    assert stock.quantity_balance(qty_product, "warehouse", warehouse) == 3

    employee = _contact("TEST UI UNIFIED EMPLOYEE", "employee")
    transfer_product = _product("qty")
    ok, message = stock.add_quantity_stock(transfer_product, 4, "warehouse", warehouse)
    assert ok, message
    client.post(
        "/warehouse/worker/transfer",
        data={
            "_csrf_token": token,
            "product_id": transfer_product,
            "qty": "1",
            "from_location": f"warehouse:{warehouse}",
            "to_kind": "employee",
            "to_id": str(employee),
        },
        follow_redirects=False,
    )
    assert stock.quantity_balance(transfer_product, "warehouse", warehouse) == 3
    assert stock.quantity_balance(transfer_product, "employee", employee) == 1


def test_worker_serial_datalist_and_units_suggestions_for_selected_product():
    client = _client()
    product = _product("serialized")
    warehouse = _warehouse()
    ok, unit_id = stock.create_unit(
        product, "UI-SERIAL-SUGGEST-1", "warehouse", warehouse)
    assert ok, unit_id
    page = client.get("/warehouse/worker/deliver").get_data(as_text=True)
    assert 'data-stock-serial-select' in page
    assert "api/stock/units" in page
    units = client.get(
        f"/warehouse/api/stock/units?product_id={product}").get_json()["items"]
    serials = {item["serial_number"] for item in units}
    assert "UI-SERIAL-SUGGEST-1" in serials


def test_worker_unified_delivery_links_existing_obligation():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI AUTO LINK CUSTOMER")
    product = _product("qty")
    token = csrf_token_for(client)
    ok, message = stock.add_quantity_stock(product, 4, "warehouse", warehouse)
    assert ok, message
    ok, obligation_id = stock.create_obligation(product, 5, customer)
    assert ok, obligation_id
    client.post(
        "/warehouse/worker/deliver",
        data={
            "_csrf_token": token,
            "product_id": product,
            "qty": "2",
            "location": f"warehouse:{warehouse}",
            "customer_contact_id": customer,
            "contact_location_id": "0",
        },
        follow_redirects=False,
    )
    rows = stock.list_obligations(product_id=product, customer_id=customer)
    assert len(rows) == 1
    assert rows[0]["id"] == obligation_id
    assert rows[0]["delivered_qty"] == 2


def test_worker_unified_return_searches_customer_products_and_serial_suggestions():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI RETURN SEARCH CUSTOMER")
    product = _product("serialized")
    empty_product = _product("serialized")
    ok, unit_id = stock.create_unit(
        product, "UI-RETURN-SEARCH-1", "warehouse", warehouse)
    assert ok, unit_id
    ok, message = stock.deliver_unit(unit_id, customer, 0)
    assert ok, message
    items = client.get(
        f"/warehouse/api/stock/return-products?customer_id={customer}").get_json()["items"]
    ids = {item["id"] for item in items}
    assert product in ids
    assert empty_product not in ids
    units = client.get(
        f"/warehouse/api/stock/return-units?product_id={product}&customer_id={customer}").get_json()["items"]
    assert "UI-RETURN-SEARCH-1" in {u["serial_number"] for u in units}


def test_worker_unified_return_handles_serial_and_quantity():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI UNIFIED RETURN CUSTOMER")
    token = csrf_token_for(client)
    serial_product = _product("serialized")
    ok, unit_id = stock.create_unit(
        serial_product, "UI-UNIFIED-RETURN-1", "warehouse", warehouse)
    assert ok, unit_id
    ok, message = stock.deliver_unit(unit_id, customer, 0)
    assert ok, message
    client.post(
        "/warehouse/worker/return",
        data={
            "_csrf_token": token,
            "customer_contact_id": customer,
            "product_id": serial_product,
            "serial_number": "UI-UNIFIED-RETURN-1",
            "action": "permanent",
            "location": f"warehouse:{warehouse}",
        },
        follow_redirects=False,
    )
    assert stock.find_unit_by_serial("UI-UNIFIED-RETURN-1")["status"] == "in_stock"

    qty_product = _product("qty")
    ok, message = stock.add_quantity_stock(qty_product, 3, "warehouse", warehouse)
    assert ok, message
    ok, obligation_id = stock.create_obligation(qty_product, 3, customer)
    assert ok, obligation_id
    ok, message = stock.deliver_quantity(
        qty_product, 2, "warehouse", warehouse, customer, 0,
        obligation_id=obligation_id)
    assert ok, message
    client.post(
        "/warehouse/worker/return",
        data={
            "_csrf_token": token,
            "product_id": qty_product,
            "qty": "1",
            "customer_contact_id": customer,
            "location": f"warehouse:{warehouse}",
        },
        follow_redirects=False,
    )
    assert stock.get_obligation(obligation_id)["delivered_qty"] == 1
    assert stock.get_obligation(obligation_id)["returned_qty"] == 1


def test_worker_return_page_requires_customer_before_products():
    client = _client()
    customer = _contact("TEST UI RETURN CUSTOMER FIRST")
    no_customer = client.get("/warehouse/worker/return").get_data(as_text=True)
    assert "Prikaži proizvode" in no_customer
    assert "data-stock-regime-form" not in no_customer
    with_customer = client.get(
        f"/warehouse/worker/return?customer_contact_id={customer}").get_data(as_text=True)
    assert "data-stock-regime-form" in with_customer
    assert f"customer_id={customer}" in with_customer


def test_worker_transfer_separates_warehouse_and_employee_choices():
    client = _client()
    html = client.get("/warehouse/worker/transfer").get_data(as_text=True)
    assert 'data-stock-kind-select' in html
    assert 'data-stock-qty-locations-url' in html
    assert 'name="from_location"' in html
    assert 'name="from_kind"' not in html
    assert 'name="to_kind"' in html
    assert 'Magacin / vozilo' in html
    assert 'Zaposleni / spoljni saradnik' in html


def test_worker_stock_uses_live_search_and_auto_location_filter():
    client = _client()
    page = client.get("/warehouse/worker/stock").get_data(as_text=True)
    assert "Filtriraj" not in page
    assert 'id="stock-filter-form"' in page
    assert 'products-filter-card' in page
    assert 'Filteri' in page
    assert 'id="stock-total-count"' in page
    assert 'name="search"' in page
    assert 'name="sn"' in page
    assert 'name="location"' in page
    assert 'name="brand"' in page
    assert 'name="category"' in page
    assert 'data-live-search="1"' not in page
    assert 'id="stock-search-spinner"' in page
    assert "Zauzeto po proizvodu" not in page
    assert "/warehouse/worker/stock/units" not in page
    partial = client.get(
        "/warehouse/worker/stock?partial=1&search=DEMO")
    assert partial.status_code == 200
    fragment = partial.get_data(as_text=True)
    assert "<html" not in fragment
    assert 'id="live-results"' in fragment


def test_worker_stock_unified_rows_and_serial_filter():
    client = _client()
    warehouse = _warehouse()
    prefix = f"ZZSTOCKUNIFIED{next(_SEQ)}"
    qty_product = _catalog_product(
        f"{prefix} Filter", "deo", "aktivan", "qty")
    serial_product = _catalog_product(
        f"{prefix} Pumpa", "proizvod", "aktivan", "serialized")
    ok, message = stock.add_quantity_stock(
        qty_product, 3, "warehouse", warehouse)
    assert ok, message
    ok, unit_id = stock.create_unit(
        serial_product, f"{prefix}-SN-1", "warehouse", warehouse)
    assert ok, unit_id

    page = client.get(f"/warehouse/worker/stock?search={prefix}").get_data(as_text=True)
    assert f"{prefix} Filter" in page
    assert f"{prefix} Pumpa" in page
    assert "Uređaj" in page and "Količina" in page
    assert 'class="product-group-start"' in page
    assert "Zaduženo" in page and "Na stanju" in page

    serial_page = client.get(
        f"/warehouse/worker/stock?sn={prefix}-SN-1").get_data(as_text=True)
    assert f"{prefix} Pumpa" in serial_page
    assert f"{prefix} Filter" not in serial_page


def test_worker_incoming_orders_sort_by_expected_and_start_collapsed():
    client = _client()
    early = _catalog_product(
        f"ZZORDER {next(_SEQ)} Early", "proizvod", "aktivan", "serialized")
    late = _catalog_product(
        f"ZZORDER {next(_SEQ)} Late", "proizvod", "aktivan", "serialized")
    assert stock.create_order(late, 1, expected_at="2027-12-01")[0]
    assert stock.create_order(early, 1, expected_at="2027-01-01")[0]
    body = client.get("/warehouse/worker/").get_data(as_text=True)
    assert '<details class="stock-collapse" id="open-orders">' in body
    assert 'id="open-orders" open' not in body
    assert body.index("ZZORDER") != -1
    assert body.index("Early") < body.index("Late")


def test_worker_stock_brand_and_category_filters():
    client = _client()
    warehouse = _warehouse()
    suffix = next(_SEQ)
    brand_a = f"ZZBrand{suffix}A"
    brand_b = f"ZZBrand{suffix}B"
    category_a = f"ZZCategory{suffix}A"
    category_b = f"ZZCategory{suffix}B"
    product_a = _catalog_product(
        f"ZZSTOCKFILTER {suffix} A", "deo", "aktivan", "qty",
        brand=brand_a, category=category_a)
    product_b = _catalog_product(
        f"ZZSTOCKFILTER {suffix} B", "deo", "aktivan", "qty",
        brand=brand_b, category=category_b)
    assert stock.add_quantity_stock(product_a, 2, "warehouse", warehouse)[0]
    assert stock.add_quantity_stock(product_b, 2, "warehouse", warehouse)[0]

    page = client.get(
        f"/warehouse/worker/stock?brand={brand_a}").get_data(as_text=True)
    assert f"ZZSTOCKFILTER {suffix} A" in page
    assert f"ZZSTOCKFILTER {suffix} B" not in page

    page = client.get(
        f"/warehouse/worker/stock?category={category_b}").get_data(as_text=True)
    assert f"ZZSTOCKFILTER {suffix} B" in page
    assert f"ZZSTOCKFILTER {suffix} A" not in page


def test_worker_stock_pagination_uses_admin_page_size():
    client = _client()
    warehouse = _warehouse()
    prefix = f"ZZSTOCKPAGE{next(_SEQ)}"
    first = _catalog_product(
        f"{prefix} A", "deo", "aktivan", "qty")
    second = _catalog_product(
        f"{prefix} B", "deo", "aktivan", "qty")
    assert stock.add_quantity_stock(first, 1, "warehouse", warehouse)[0]
    assert stock.add_quantity_stock(second, 1, "warehouse", warehouse)[0]

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT value FROM global_settings "
            "WHERE key = 'default_items_per_page';").fetchone()
        previous = row["value"] if row else None
        conn.execute(
            "INSERT OR REPLACE INTO global_settings (key, value) "
            "VALUES ('default_items_per_page', '1');")
        conn.commit()
    finally:
        conn.close()
    try:
        page = client.get(
            f"/warehouse/worker/stock?search={prefix}").get_data(as_text=True)
        assert "Strana 1 od 2" in page
        assert f"{prefix} A" in page
        assert f"{prefix} B" not in page
        page = client.get(
            f"/warehouse/worker/stock?search={prefix}&page=2").get_data(as_text=True)
        assert "Strana 2 od 2" in page
        assert f"{prefix} B" in page
        assert f"{prefix} A" not in page
    finally:
        conn = get_db()
        try:
            if previous is None:
                conn.execute(
                    "DELETE FROM global_settings "
                    "WHERE key = 'default_items_per_page';")
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO global_settings (key, value) "
                    "VALUES ('default_items_per_page', ?);", (previous,))
            conn.commit()
        finally:
            conn.close()


def test_worker_deliver_qty_locations_api_and_form_order():
    client = _client()
    warehouse = _warehouse()
    employee = _contact("TEST UI QTY LOCATION EMP", role="employee")
    product = _product("qty")
    assert stock.add_quantity_stock(product, 4, "warehouse", warehouse)[0]
    assert stock.add_quantity_stock(product, 2, "employee", employee)[0]
    items = client.get(
        f"/warehouse/api/stock/qty-locations?product_id={product}"
    ).get_json()["items"]
    values = {item["value"] for item in items}
    quantities = {item["qty"] for item in items}
    assert quantities == {4.0, 2.0}
    assert f"warehouse:{warehouse}" in values
    assert f"employee:{employee}" in values
    assert all("kom" not in item["label"] for item in items)

    page = client.get("/warehouse/worker/deliver").get_data(as_text=True)
    assert "data-stock-qty-locations-url" in page
    assert page.index("data-stock-qty-source") < page.index("data-stock-qty-box")


def test_manager_unpaid_merges_units_and_quantities_in_one_table():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI UNPAID UNIFIED CUSTOMER")

    serial_product = _product("serialized")
    ok, unit_id = stock.create_unit(
        serial_product, "UI-UNPAID-SERIAL-1", "warehouse", warehouse)
    assert ok, unit_id
    ok, _ = stock.deliver_unit(unit_id, customer, 0)
    assert ok

    qty_product = _product("qty")
    ok, message = stock.add_quantity_stock(
        qty_product, 3, "warehouse", warehouse)
    assert ok, message
    ok, obligation_id = stock.create_obligation(
        qty_product, 2, customer, "unpaid")
    assert ok, obligation_id
    ok, message = stock.deliver_quantity(
        qty_product, 2, "warehouse", warehouse, customer, 0,
        obligation_id=obligation_id)
    assert ok, message

    page = client.get("/warehouse/manager/unpaid").get_data(as_text=True)
    assert "UI-UNPAID-SERIAL-1" in page
    assert f"TEST UI STOCK" in page
    assert "Tip" in page and "Količina" in page
    assert "Uređaj" in page and "Količina" in page
    assert 'class="stock-section"' in page
    assert "<h2>Uređaji</h2>" not in page


def test_worker_return_quantity_exposes_customer_available_quantity():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI RETURN QTY AVAILABLE CUSTOMER")
    product = _product("qty")
    assert stock.add_quantity_stock(product, 5, "warehouse", warehouse)[0]
    ok, obligation_id = stock.create_obligation(product, 4, customer)
    assert ok, obligation_id
    ok, message = stock.deliver_quantity(
        product, 3, "warehouse", warehouse, customer, 0,
        obligation_id=obligation_id)
    assert ok, message
    response = client.get(
        f"/warehouse/api/stock/return-quantity?product_id={product}"
        f"&customer_id={customer}")
    assert response.get_json()["qty"] == 3.0
    page = client.get(
        f"/warehouse/worker/return?customer_contact_id={customer}").get_data(as_text=True)
    assert "data-stock-return-qty-url" in page
    assert "data-stock-return-qty-available" in page


def test_manager_ordered_filter_shows_only_products_with_open_orders():
    client = _client()
    suffix = next(_SEQ)
    prefix = f"ZZORDERED{suffix}"
    with_order = _catalog_product(
        f"{prefix} Ordered", "deo", "aktivan", "qty")
    _without_order = _catalog_product(
        f"{prefix} NoOrder", "deo", "aktivan", "qty")
    assert stock.create_order(with_order, 2)[0]
    page = client.get(
        f"/warehouse/?search={prefix}&ordered=1").get_data(as_text=True)
    assert f"{prefix} Ordered" in page
    assert f"{prefix} NoOrder" not in page
    assert 'name="ordered"' in page
    assert "Naručeno" in page


def test_manager_temp_products_is_a_link_not_a_filter():
    client = _client()
    page = client.get("/warehouse/").get_data(as_text=True)
    assert 'name="temp"' not in page
    assert "/pricing/products/temporary" in page


def test_loan_payment_status_behaves_like_unpaid_and_has_purple_badge():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI LOAN PAYMENT CUSTOMER")
    product = _product("qty")
    assert stock.add_quantity_stock(product, 3, "warehouse", warehouse)[0]
    ok, obligation_id = stock.create_obligation(
        product, 2, customer, payment_status="loan")
    assert ok, obligation_id
    ok, message = stock.deliver_quantity(
        product, 2, "warehouse", warehouse, customer, 0,
        obligation_id=obligation_id)
    assert ok, message
    page = client.get("/warehouse/manager/unpaid").get_data(as_text=True)
    assert "Pozajmica" in page
    assert "stock-payment-pill loan" in page
    product_page = client.get(
        f"/warehouse/manager/product/{product}").get_data(as_text=True)
    assert "Pozajmica" in product_page


def test_manager_unpaid_count_is_on_the_tab_not_a_duplicate_header_button():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI UNPAID TAB CUSTOMER")
    product = _product("qty")
    assert stock.add_quantity_stock(product, 2, "warehouse", warehouse)[0]
    ok, obligation_id = stock.create_obligation(product, 1, customer)
    assert ok, obligation_id
    ok, message = stock.deliver_quantity(
        product, 1, "warehouse", warehouse, customer, 0,
        obligation_id=obligation_id)
    assert ok, message
    page = client.get("/warehouse/").get_data(as_text=True)
    assert "Isporučeno neplaćeno (" in page
    assert page.count('href="/warehouse/manager/unpaid"') == 1


def test_warehouse_print_buttons_and_pdf_forms():
    client = _client()
    product = _product("serialized")
    paths = (
        "/warehouse/worker/stock/print",
        "/warehouse/print",
        "/warehouse/manager/unpaid/print",
        "/warehouse/service/print",
        f"/warehouse/manager/product/{product}/print",
    )
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.mimetype == "application/pdf", path
        assert response.data.startswith(b"%PDF-"), path

    text = "\n".join(
        (page.extract_text() or "")
        for page in PdfReader(io.BytesIO(
            client.get("/warehouse/worker/stock/print").data)).pages
    )
    assert "Datum i vreme generisanja" in text

    for page_path, link in (
        ("/warehouse/worker/stock", "/warehouse/worker/stock/print"),
        ("/warehouse/", "/warehouse/print"),
        ("/warehouse/manager/unpaid", "/warehouse/manager/unpaid/print"),
        ("/warehouse/service/", "/warehouse/service/print"),
        (f"/warehouse/manager/product/{product}", f"/warehouse/manager/product/{product}/print"),
    ):
        page = client.get(page_path).get_data(as_text=True)
        assert link in page, page_path


def test_manager_unpaid_sorts_by_delivery_date_and_filters_payment_statuses():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI UNPAID SORT CUSTOMER")
    suffix = next(_SEQ)

    older_name = f"ZZUNPAIDSORT {suffix} Older"
    newer_name = f"ZZUNPAIDSORT {suffix} Newer"
    older_product = _catalog_product(
        older_name, "proizvod", "aktivan", "serialized")
    newer_product = _catalog_product(
        newer_name, "proizvod", "aktivan", "serialized")
    for product, serial, delivered in (
        (older_product, f"UI-UNPAID-OLD-{suffix}", "2027-01-01T08:00:00+00:00"),
        (newer_product, f"UI-UNPAID-NEW-{suffix}", "2027-02-01T08:00:00+00:00"),
    ):
        ok, unit_id = stock.create_unit(
            product, serial, "warehouse", warehouse)
        assert ok, unit_id
        ok, _ = stock.deliver_unit(unit_id, customer, 0)
        assert ok
        conn = get_db()
        try:
            conn.execute(
                "UPDATE stock_units SET delivered_at = ? WHERE id = ?;",
                (delivered, unit_id))
            conn.commit()
        finally:
            conn.close()

    page = client.get("/warehouse/manager/unpaid").get_data(as_text=True)
    assert page.index(newer_name) < page.index(older_name)

    loan_name = f"ZZUNPAIDFILTER {suffix} Loan"
    unpaid_name = f"ZZUNPAIDFILTER {suffix} Unpaid"
    for name, payment in ((loan_name, "loan"), (unpaid_name, "unpaid")):
        product = _catalog_product(
            name, "deo", "aktivan", "qty")
        assert stock.add_quantity_stock(
            product, 2, "warehouse", warehouse)[0]
        ok, obligation_id = stock.create_obligation(
            product, 1, customer, payment_status=payment)
        assert ok, obligation_id
        ok, message = stock.deliver_quantity(
            product, 1, "warehouse", warehouse, customer, 0,
            obligation_id=obligation_id)
        assert ok, message

    page = client.get(
        "/warehouse/manager/unpaid?payment_status=loan").get_data(as_text=True)
    assert loan_name in page
    assert unpaid_name not in page
    page = client.get(
        "/warehouse/manager/unpaid?payment_status=loan&payment_status=unpaid"
    ).get_data(as_text=True)
    assert loan_name in page and unpaid_name in page


def test_warehouse_search_is_fuzzy_and_searches_all_product_fields():
    client = _client()
    warehouse = _warehouse()
    customer = _contact("TEST UI FUZZY CUSTOMER")
    suffix = next(_SEQ)
    prefix = f"ZZFUZZ{suffix}"
    product = _catalog_product(
        f"{prefix} Pumpa P-201", "deo", "aktivan", "qty",
        brand=f"Brend{suffix}", category=f"Kategorija{suffix}")
    assert stock.add_quantity_stock(product, 5, "warehouse", warehouse)[0]
    product_name = f"{prefix} Pumpa P-201"

    typo_query = quote(f"{prefix} Pumppa P-201")
    page = client.get(f"/warehouse/?search={typo_query}").get_data(as_text=True)
    assert product_name in page
    page = client.get(f"/warehouse/?search=Brend{suffix}").get_data(as_text=True)
    assert product_name in page
    page = client.get(
        f"/warehouse/worker/stock?search={typo_query}").get_data(as_text=True)
    assert product_name in page

    for path in (
        f"/warehouse/api/stock/products?q={quote(prefix + ' Pumppa')}",
        f"/warehouse/api/products?q={quote(prefix + ' Pumppa')}&trackable=1",
    ):
        items = client.get(path).get_json()["items"]
        assert product_name in {item["name"] for item in items}, path

    ok, obligation_id = stock.create_obligation(product, 2, customer)
    assert ok, obligation_id
    ok, message = stock.deliver_quantity(
        product, 2, "warehouse", warehouse, customer, 0,
        obligation_id=obligation_id)
    assert ok, message
    items = client.get(
        f"/warehouse/api/stock/return-products?q={quote(prefix + ' Pumppa')}"
        f"&customer_id={customer}").get_json()["items"]
    assert product_name in {item["name"] for item in items}

    contact_name = f"ZZFUZZCONTACT{suffix} Marko"
    _contact(contact_name)
    items = client.get(
        f"/warehouse/api/contacts?q={quote('ZZFUZZCONTACT' + str(suffix) + ' Mrko')}"
    ).get_json()["items"]
    assert contact_name in {item["display_name"] for item in items}


def test_quick_product_form_hides_brand_category_and_requires_type():
    client = _client()
    html = client.get("/warehouse/products/quick").get_data(as_text=True)
    assert 'name="brand"' not in html
    assert 'name="category"' not in html
    assert '<option value="" selected>N/A</option>' in html
    assert "Proizvod (SN)" in html
    assert "Deo (količina)" in html
    assert "Dodatna oprema (količina)" in html
    assert 'name="item_type" required' in html
    assert 'placeholder="Šifra artikla iz kataloga, nije serijski broj uređaja."' in html
    assert '<small>Šifra artikla iz kataloga' not in html
    assert 'id="quick-suggestions"' in html
    assert 'id="quick-duplicate"' in html
    assert "onsubmit=\"return confirm(" in html

    token = csrf_token_for(client)
    name = f"TEST QUICK NO TYPE {next(_SEQ)}"
    response = client.post(
        "/warehouse/products/quick",
        data={"_csrf_token": token, "name": name, "item_type": "",
              "return_to": "/warehouse/worker/in/new"},
        follow_redirects=True,
    )
    assert "Vrsta stavke je obavezna" in response.get_data(as_text=True)
    conn = get_db()
    try:
        assert conn.execute(
            "SELECT 1 FROM products WHERE name = ?;", (name,)).fetchone() is None
    finally:
        conn.close()

    name = f"TEST QUICK CLEAN {next(_SEQ)}"
    response = client.post(
        "/warehouse/products/quick",
        data={"_csrf_token": token, "name": name, "item_type": "deo",
              "product_code": "TEST-KOD", "brand": "Ignored",
              "category": "Ignored",
              "return_to": "/warehouse/worker/in/new"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT brand, category, item_type, product_code "
            "FROM products WHERE name = ?;", (name,)).fetchone()
        assert row["brand"] is None
        assert row["category"] is None
        assert row["item_type"] == "deo"
        assert row["product_code"] == "TEST-KOD"
    finally:
        conn.close()


def test_import_existing_link_with_confirmation_on_deliver_transfer_return():
    client = _client()
    for path in (
        "/warehouse/worker/deliver",
        "/warehouse/worker/transfer",
        "/warehouse/worker/return",
    ):
        page = client.get(path).get_data(as_text=True)
        assert "Uvezi postojeći" in page, path
        assert "btn btn-warning" in page, path
        assert "Da li ste sigurni da ovaj uređaj nije u bazi?" in page, path


def test_temp_product_link_is_yellow_at_bottom_of_new_and_import_forms():
    client = _client()
    for path in (
        "/warehouse/worker/in/new",
        "/warehouse/worker/import/existing",
    ):
        page = client.get(path).get_data(as_text=True)
        assert "Proizvod nije u katalogu?" in page, path
        assert "btn btn-warning" in page, path
        assert "+ privremeni artikal" in page, path
        assert page.index("</form>") < page.index("Proizvod nije u katalogu?"), path


def test_quick_product_live_suggestions_and_duplicate_code_guard():
    client = _client()
    suffix = next(_SEQ)
    name = f"ZZQUICKSUGGEST{suffix} Pumpa"
    code = f"ZZQCODE-{suffix}"
    token = csrf_token_for(client)
    response = client.post(
        "/warehouse/products/quick",
        data={"_csrf_token": token, "name": name, "item_type": "deo",
              "product_code": code,
              "return_to": "/warehouse/worker/in/new"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    conn = get_db()
    try:
        existing = conn.execute(
            "SELECT id FROM products WHERE name = ?;", (name,)).fetchone()
        assert existing is not None
    finally:
        conn.close()

    typo = quote(name.replace("Pumpa", "Pumppa"))
    items = client.get(
        f"/warehouse/products/quick/suggest?q={typo}&code={quote(code)}"
        f"&return_to=/warehouse/worker/in/new"
    ).get_json()["items"]
    match = next(item for item in items if item["name"] == name)
    assert match["code_exact"] is True
    assert match["use_url"]
    assert "product_id=" in match["use_url"]

    duplicate_name = f"ZZQUICKSUGGEST{suffix} Duplicate"
    response = client.post(
        "/warehouse/products/quick",
        data={"_csrf_token": token, "name": duplicate_name,
              "item_type": "deo", "product_code": code,
              "return_to": "/warehouse/worker/in/new"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert "već postoji" in body
    assert name in body
    conn = get_db()
    try:
        assert conn.execute(
            "SELECT 1 FROM products WHERE name = ?;", (duplicate_name,)
        ).fetchone() is None
    finally:
        conn.close()


def test_worker_stock_is_not_truncated_at_5000_units():
    client = _client()
    warehouse = _warehouse()
    prefix = f"ZZSTOCKBIG{next(_SEQ)}"
    product = _catalog_product(f"{prefix} Serial", "proizvod", "aktivan", "serialized")
    total = 5001
    conn = get_db()
    try:
        conn.executemany(
            "INSERT INTO stock_units (product_id, serial_number, serial_norm, "
            "status, location_kind, location_id) VALUES (?, ?, ?, 'in_stock', "
            "'warehouse', ?);",
            [(product, f"{prefix}-SN-{i}", f"{prefix.lower()}sn{i}", warehouse)
             for i in range(1, total + 1)],
        )
        row = conn.execute(
            "SELECT value FROM global_settings "
            "WHERE key = 'default_items_per_page';").fetchone()
        previous = row["value"] if row else None
        conn.execute(
            "INSERT OR REPLACE INTO global_settings (key, value) "
            "VALUES ('default_items_per_page', '1');")
        conn.commit()
    finally:
        conn.close()
    try:
        page = client.get(
            f"/warehouse/worker/stock?search={prefix}").get_data(as_text=True)
        assert f"Strana 1 od {total}" in page
        page = client.get(
            f"/warehouse/worker/stock?search={prefix}&page=2").get_data(as_text=True)
        assert f"Strana 2 od {total}" in page
        items = client.get(
            f"/warehouse/api/stock/units?product_id={product}"
            f"&q={prefix}-SN-{total}").get_json()["items"]
        assert [item["serial_number"] for item in items] == [
            f"{prefix}-SN-{total}"]
    finally:
        conn = get_db()
        try:
            conn.execute(
                "DELETE FROM stock_units WHERE product_id = ?;", (product,))
            conn.execute("DELETE FROM products WHERE id = ?;", (product,))
            if previous is None:
                conn.execute(
                    "DELETE FROM global_settings "
                    "WHERE key = 'default_items_per_page';")
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO global_settings (key, value) "
                    "VALUES ('default_items_per_page', ?);", (previous,))
            conn.commit()
        finally:
            conn.close()


def test_manager_product_list_pagination_uses_admin_page_size():
    client = _client()
    prefix = f"ZZMGRPAGE{next(_SEQ)}"
    names = [f"{prefix} {i}" for i in range(1, 4)]
    for name in names:
        _catalog_product(name, "proizvod", "aktivan", "serialized")
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT value FROM global_settings "
            "WHERE key = 'default_items_per_page';").fetchone()
        previous = row["value"] if row else None
        conn.execute(
            "INSERT OR REPLACE INTO global_settings (key, value) "
            "VALUES ('default_items_per_page', '1');")
        conn.commit()
    finally:
        conn.close()
    try:
        page = client.get(f"/warehouse/?search={prefix}").get_data(as_text=True)
        assert "Strana 1 od 3" in page
        assert names[0] in page
        assert names[1] not in page
        page = client.get(
            f"/warehouse/?search={prefix}&page=2").get_data(as_text=True)
        assert "Strana 2 od 3" in page
        assert names[1] in page
        assert names[0] not in page
    finally:
        conn = get_db()
        try:
            if previous is None:
                conn.execute(
                    "DELETE FROM global_settings "
                    "WHERE key = 'default_items_per_page';")
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO global_settings (key, value) "
                    "VALUES ('default_items_per_page', ?);", (previous,))
            conn.commit()
        finally:
            conn.close()
