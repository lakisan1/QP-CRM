"""Warehouse v2 core service tests (2026-12-30).

These pin the model split: physical stock (serial unit / per-location qty),
customer obligation (product-level, payment), supply tour (partial receipt),
service and permanent-return movements, normalized serial uniqueness.
"""
import itertools

import pytest

from qp_crm.services import product_alias_service as aliases
from qp_crm.services import stock_service as stock
from qp_crm.shared.db import get_db

_SEQ = itertools.count(1)


def _product(regime):
    conn = get_db()
    try:
        cur = conn.cursor()
        name = f"TEST STOCK {next(_SEQ)}"
        cur.execute(
            "INSERT INTO products (name, item_type, brand, category, "
            "tracking_regime, status) VALUES (?, ?, 'TestBrand', 'TestCat', ?, 'aktivan');",
            (name, "proizvod" if regime == "serialized" else "deo", regime),
        )
        product_id = cur.lastrowid
        conn.commit()
        return product_id
    finally:
        conn.close()


def _contact(name, role=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO contacts (kind, display_name, billing_address, city) "
            "VALUES ('company', ?, 'Test adresa 1', 'Beograd');",
            (name,),
        )
        contact_id = cur.lastrowid
        if role:
            cur.execute(
                "INSERT INTO contact_roles (contact_id, role) VALUES (?, ?);",
                (contact_id, role),
            )
        conn.commit()
        return contact_id
    finally:
        conn.close()


def _warehouse():
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id FROM warehouses WHERE is_active = 1 ORDER BY id LIMIT 1;"
        ).fetchone()
        return row["id"]
    finally:
        conn.close()


def _unit(product_id, serial, location_kind="warehouse", location_id=None):
    ok, result = stock.create_unit(
        product_id, serial, location_kind, location_id or _warehouse())
    assert ok, result
    return result


def test_normalize_serial_ignores_separators_but_not_digits():
    assert stock.normalize_serial("UHSD52-252-2552-5") == \
        stock.normalize_serial(" uhsd 5225 2255 25 ")
    assert stock.normalize_serial("UHSD52-252-2552-5") != \
        stock.normalize_serial("UHSD52-252-2552-6")


def test_create_unit_normalized_duplicate_and_initial_history():
    product = _product("serialized")
    warehouse = _warehouse()
    unit_id = _unit(product, "UHSD52-252-2552-5", location_id=warehouse)

    unit = stock.find_unit_by_serial("uhsd 5225 2255 25")
    assert unit["id"] == unit_id
    assert unit["status"] == "in_stock"
    assert unit["arrived_at"]

    ok, message = stock.create_unit(product, "UHSD5225225525", "warehouse", warehouse)
    assert not ok
    assert "postoji" in message

    history = stock.unit_history(unit_id)
    assert history and history[-1]["reason"] == "initial"
    assert stock.product_summary(product)["stock"] == 1


def test_employee_and_external_locations_are_listed():
    employee = _contact("TEST EMP", "employee")
    external = _contact("TEST EXT", "external_collaborator")
    client = _contact("TEST CLIENT", "client")
    locations = stock.list_internal_locations()
    ids = {(row["kind"], row["id"]) for row in locations}
    assert ("employee", employee) in ids
    assert ("employee", external) in ids
    assert ("employee", client) not in ids


def test_internal_transfer_unit_and_quantity():
    employee = _contact("TEST TRANSFER EMP", "employee")
    product = _product("serialized")
    warehouse = _warehouse()
    unit_id = _unit(product, "TRANSFER-1", location_id=warehouse)
    ok, result = stock.transfer_unit(unit_id, "employee", employee)
    assert ok, result
    unit = stock.find_unit_by_serial("TRANSFER-1")
    assert unit["location_kind"] == "employee"
    assert unit["location_id"] == employee

    qty_product = _product("qty")
    assert stock.add_quantity_stock(qty_product, 10, "warehouse", warehouse)[0]
    assert stock.transfer_quantity(qty_product, 3, "warehouse", warehouse,
                                   "employee", employee)[0]
    assert stock.quantity_balance(qty_product, "warehouse", warehouse) == 7
    assert stock.quantity_balance(qty_product, "employee", employee) == 3
    assert stock.product_summary(qty_product)["stock"] == 10


def test_obligations_orders_and_counts_are_product_level():
    customer = _contact("TEST OBLIGATION CUSTOMER", "client")
    product = _product("serialized")
    warehouse = _warehouse()
    _unit(product, "COUNT-1", location_id=warehouse)

    ok, obligation = stock.create_obligation(product, 2, customer, payment_status="unpaid")
    assert ok, obligation
    ok, order1 = stock.create_order(product, 5, expected_at="2027-01-15")
    assert ok, order1
    ok, order2 = stock.create_order(product, 3, expected_at="2027-02-01")
    assert ok, order2

    summary = stock.product_summary(product)
    assert summary["stock"] == 1
    assert summary["obligations"] == 2
    assert summary["incoming"] == 8
    assert summary["shortage"] == 0
    assert len(stock.list_orders(product_id=product, open_only=True)) == 2


def test_partial_order_receipt_creates_serial_units():
    product = _product("serialized")
    warehouse = _warehouse()
    ok, order = stock.create_order(product, 3, expected_at="2027-01-01")
    assert ok, order
    ok, result = stock.receive_order(order, 1, "warehouse", warehouse, serials=["RECEIVE-1"])
    assert ok, result
    orders = stock.list_orders(product_id=product, open_only=True)
    assert orders[0]["received_qty"] == 1
    assert stock.product_summary(product)["incoming"] == 2

    ok, result = stock.receive_order(order, 2, "warehouse", warehouse,
                                      serials=["RECEIVE-2", "RECEIVE-3"])
    assert ok, result
    assert stock.product_summary(product)["incoming"] == 0
    assert stock.product_summary(product)["stock"] == 3

    ok, message = stock.receive_order(order, 1, "warehouse", warehouse, serials=["RECEIVE-4"])
    assert not ok
    assert "prelazi" in message


def test_deliver_unit_links_obligation_and_permanent_return():
    customer = _contact("TEST DELIVERY CUSTOMER", "client")
    product = _product("serialized")
    warehouse = _warehouse()
    unit_id = _unit(product, "DELIVER-1", location_id=warehouse)
    ok, obligation = stock.create_obligation(product, 2, customer, payment_status="unpaid")
    assert ok, obligation
    ok, result = stock.deliver_unit(unit_id, customer, 0, obligation_id=obligation)
    assert ok, result

    unit = stock.find_unit_by_serial("DELIVER-1")
    assert unit["status"] == "delivered"
    assert unit["owner_contact_id"] == customer
    assert unit["obligation_id"] == obligation
    assert stock.product_summary(product)["obligations"] == 1

    ok, result = stock.permanent_return_unit(unit_id, "warehouse", warehouse)
    assert ok, result
    unit = stock.find_unit_by_serial("DELIVER-1")
    assert unit["status"] == "in_stock"
    assert unit["owner_contact_id"] is None
    assert unit["obligation_id"] is None
    conn = get_db()
    try:
        obligation_row = conn.execute(
            "SELECT delivered_qty, returned_qty FROM stock_obligations WHERE id = ?;",
            (obligation,),
        ).fetchone()
    finally:
        conn.close()
    assert obligation_row["delivered_qty"] == 0
    assert obligation_row["returned_qty"] == 1
    assert stock.product_summary(product)["stock"] == 1


def test_permanent_return_quantity_splits_across_oldest_obligations():
    customer = _contact("TEST MULTI RETURN CUSTOMER", "client")
    product = _product("qty")
    warehouse = _warehouse()
    assert stock.add_quantity_stock(product, 10, "warehouse", warehouse)[0]
    ok, first = stock.create_obligation(product, 3, customer, payment_status="deposit")
    assert ok, first
    ok, second = stock.create_obligation(product, 3, customer, payment_status="deposit")
    assert ok, second
    ok, result = stock.deliver_quantity(
        product, 3, "warehouse", warehouse, customer, 0, obligation_id=first)
    assert ok, result
    ok, result = stock.deliver_quantity(
        product, 3, "warehouse", warehouse, customer, 0, obligation_id=second)
    assert ok, result
    assert stock.quantity_balance(product, "warehouse", warehouse) == 4

    ok, result = stock.permanent_return_quantity(
        product, 4, customer, "warehouse", warehouse)
    assert ok, result
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, delivered_qty, returned_qty FROM stock_obligations "
            "WHERE id IN (?, ?) ORDER BY id;", (first, second),
        ).fetchall()
        linked = conn.execute(
            "SELECT obligation_id, qty FROM stock_ledger "
            "WHERE product_id = ? AND reason = 'permanent_return' "
            "ORDER BY obligation_id;", (product,),
        ).fetchall()
    finally:
        conn.close()
    assert rows[0]["delivered_qty"] == 0
    assert rows[0]["returned_qty"] == 3
    assert rows[1]["delivered_qty"] == 2
    assert rows[1]["returned_qty"] == 1
    assert [(row["obligation_id"], row["qty"]) for row in linked] == [
        (first, 3), (second, 1)]
    assert stock.quantity_balance(product, "warehouse", warehouse) == 8


def test_deliver_quantity_partial_and_permanent_return():
    customer = _contact("TEST QTY CUSTOMER", "client")
    product = _product("qty")
    warehouse = _warehouse()
    assert stock.add_quantity_stock(product, 10, "warehouse", warehouse)[0]
    ok, obligation = stock.create_obligation(product, 4, customer, payment_status="deposit")
    assert ok, obligation
    ok, result = stock.deliver_quantity(product, 3, "warehouse", warehouse, customer,
                                        0, obligation_id=obligation)
    assert ok, result
    assert stock.quantity_balance(product, "warehouse", warehouse) == 7
    assert stock.product_summary(product)["obligations"] == 1

    ok, result = stock.permanent_return_quantity(product, 1, customer, "warehouse",
                                                 warehouse, obligation_id=obligation)
    assert ok, result
    assert stock.quantity_balance(product, "warehouse", warehouse) == 8
    assert stock.product_summary(product)["obligations"] == 1
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT delivered_qty, returned_qty FROM stock_obligations WHERE id = ?;",
            (obligation,),
        ).fetchone()
    finally:
        conn.close()
    assert row["delivered_qty"] == 2
    assert row["returned_qty"] == 1


def test_service_flow_keeps_customer_owner():
    customer = _contact("TEST SERVICE CUSTOMER", "client")
    product = _product("serialized")
    warehouse = _warehouse()
    unit_id = _unit(product, "SERVICE-1", location_id=warehouse)
    ok, result = stock.deliver_unit(unit_id, customer, 0, payment_status="paid")
    assert ok, result
    ok, result = stock.return_unit_to_service(unit_id, "warehouse", warehouse)
    assert ok, result
    unit = stock.find_unit_by_serial("SERVICE-1")
    assert unit["status"] == "in_service"
    assert unit["owner_contact_id"] == customer
    assert unit["location_kind"] == "warehouse"
    assert stock.product_summary(product)["stock"] == 0

    ok, result = stock.return_service_unit_to_customer(unit_id, 0)
    assert ok, result
    unit = stock.find_unit_by_serial("SERVICE-1")
    assert unit["status"] == "delivered"
    assert unit["location_kind"] == "customer"


def test_no_negative_stock_and_no_delivery_from_wrong_state():
    customer = _contact("TEST NEG CUSTOMER", "client")
    product = _product("qty")
    warehouse = _warehouse()
    assert stock.add_quantity_stock(product, 2, "warehouse", warehouse)[0]
    ok, message = stock.deliver_quantity(product, 3, "warehouse", warehouse, customer)
    assert not ok
    assert "dovoljno" in message
    assert stock.quantity_balance(product, "warehouse", warehouse) == 2

    serial_product = _product("serialized")
    unit_id = _unit(serial_product, "NEG-1", location_id=warehouse)
    assert stock.deliver_unit(unit_id, customer, 0, payment_status="paid")[0]
    ok, message = stock.deliver_unit(unit_id, customer, 0, payment_status="paid")
    assert not ok
    assert "na stanju" in message


def test_loan_and_scrap_units():
    customer = _contact("TEST LOAN CUSTOMER", "client")
    product = _product("serialized")
    warehouse = _warehouse()
    unit_id = _unit(product, "LOAN-1", location_id=warehouse)
    ok, result = stock.issue_unit_to_customer(unit_id, customer, status="loaned")
    assert ok, result
    unit = stock.find_unit_by_serial("LOAN-1")
    assert unit["status"] == "loaned"
    assert unit["owner_contact_id"] is None
    ok, result = stock.permanent_return_unit(unit_id, "warehouse", warehouse)
    assert ok, result
    assert stock.find_unit_by_serial("LOAN-1")["status"] == "in_stock"

    ok, result = stock.scrap_unit(unit_id)
    assert ok, result
    unit = stock.find_unit_by_serial("LOAN-1")
    assert unit["status"] == "scrapped"
    assert unit["location_kind"] is None
    assert stock.product_summary(product)["stock"] == 0


def test_customer_site_is_required_for_delivery():
    customer = _contact("TEST NO SITE CUSTOMER", "client")
    conn = get_db()
    try:
        conn.execute("UPDATE contacts SET billing_address = '' WHERE id = ?;", (customer,))
        conn.commit()
    finally:
        conn.close()
    product = _product("serialized")
    unit_id = _unit(product, "SITE-1")
    ok, message = stock.deliver_unit(unit_id, customer, 0, payment_status="paid")
    assert not ok
    assert "Lokacija kupca" in message


def test_import_existing_unit_is_customer_owned_paid_history():
    customer = _contact("TEST LEGACY UNIT CUSTOMER", "client")
    product = _product("serialized")
    ok, unit_id = stock.import_existing_unit(
        product, "LEGACY-IMPORT-1", customer, 0,
        imported_at="2026-12-30", note="Postojeće stanje",
    )
    assert ok, unit_id
    unit = stock.find_unit_by_serial("LEGACY-IMPORT-1")
    assert unit["status"] == "delivered"
    assert unit["owner_contact_id"] == customer
    assert unit["location_kind"] == "customer"
    obligation = stock.get_obligation(unit["obligation_id"])
    assert obligation["payment_status"] == "paid"
    assert obligation["delivered_qty"] == 1
    assert stock.product_summary(product)["stock"] == 0
    history = stock.unit_history(unit_id)
    assert any(row["reason"] == "initial" for row in history)


def test_product_merge_moves_v2_stock_references_and_combines_balance():
    source = _product("qty")
    target = _product("qty")
    customer = _contact("TEST MERGE STOCK CUSTOMER", "client")
    warehouse = _warehouse()
    conn = get_db()
    try:
        conn.execute("UPDATE products SET status = 'privremen' WHERE id = ?;",
                     (source,))
        conn.commit()
    finally:
        conn.close()
    ok, message = stock.add_quantity_stock(source, 3, "warehouse", warehouse)
    assert ok, message
    ok, message = stock.add_quantity_stock(target, 2, "warehouse", warehouse)
    assert ok, message
    ok, message = stock.create_obligation(source, 1, customer)
    assert ok, message
    ok, message = stock.create_order(source, 1)
    assert ok, message

    ok, summary = aliases.merge_products(source, target)
    assert ok, summary
    assert summary["stock_repointed"]["stock_balances.product_id"] == 1
    conn = get_db()
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM stock_balances WHERE product_id = ?;",
            (source,)).fetchone()[0] == 0
        assert conn.execute(
            "SELECT qty FROM stock_balances WHERE product_id = ? "
            "AND location_kind = 'warehouse' AND location_id = ?;",
            (target, warehouse)).fetchone()["qty"] == 5
        for table in ("stock_obligations", "stock_orders", "stock_ledger"):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE product_id = ?;",
                (source,)).fetchone()[0] == 0
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE product_id = ?;",
                (target,)).fetchone()[0] > 0
    finally:
        conn.close()


def test_mark_obligation_ordered_requires_full_coverage():
    customer = _contact("TEST ORDER COVERAGE CUSTOMER", "client")
    product = _product("serialized")
    ok, obligation_id = stock.create_obligation(product, 4, customer)
    assert ok, obligation_id

    ok, message = stock.mark_obligation_ordered(obligation_id)
    assert not ok
    assert "Nedostaje još" in message
    assert stock.get_obligation(obligation_id)["state"] == "open"

    ok, message = stock.create_order(product, 3)
    assert ok, message
    ok, message = stock.mark_obligation_ordered(obligation_id)
    assert not ok
    assert "Nedostaje još 1" in message

    ok, message = stock.create_order(product, 1)
    assert ok, message
    ok, message = stock.mark_obligation_ordered(obligation_id)
    assert ok, message
    assert stock.get_obligation(obligation_id)["state"] == "ordered"


def test_obligation_edit_only_decreases_and_cancel_removes_demand():
    customer = _contact("TEST EDIT OBLIGATION CUSTOMER", "client")
    product = _product("serialized")
    ok, obligation_id = stock.create_obligation(product, 5, customer)
    assert ok, obligation_id

    ok, message = stock.update_obligation(obligation_id, 2, note="smanjeno")
    assert ok, message
    assert stock.get_obligation(obligation_id)["qty"] == 2
    assert stock.get_obligation(obligation_id)["note"] == "smanjeno"

    ok, message = stock.update_obligation(obligation_id, 3)
    assert not ok
    assert "novo zaduženje" in message
    assert stock.get_obligation(obligation_id)["qty"] == 2

    ok, message = stock.cancel_obligation(obligation_id)
    assert ok, message
    assert stock.get_obligation(obligation_id)["cancelled_at"] is not None
    assert stock.product_summary(product)["obligations"] == 0
    assert stock.list_obligations(open_only=True, product_id=product) == []
    all_rows = stock.list_obligations(product_id=product)
    assert len(all_rows) == 1
    assert all_rows[0]["remaining"] == 0


def test_obligation_edit_below_delivered_cannot_cancel_delivered():
    customer = _contact("TEST EDIT DELIVERED CUSTOMER", "client")
    product = _product("qty")
    warehouse = _warehouse()
    ok, message = stock.add_quantity_stock(product, 3, "warehouse", warehouse)
    assert ok, message
    ok, obligation_id = stock.create_obligation(product, 5, customer)
    assert ok, obligation_id
    ok, message = stock.deliver_quantity(
        product, 2, "warehouse", warehouse, customer, 0,
        obligation_id=obligation_id)
    assert ok, message

    ok, message = stock.update_obligation(obligation_id, 1)
    assert not ok
    assert "isporučene" in message
    ok, message = stock.cancel_obligation(obligation_id)
    assert not ok
    assert "isporučenu" in message
    ok, message = stock.update_obligation(obligation_id, 2)
    assert ok, message
    assert stock.list_obligations(open_only=True, product_id=product) == []


def test_order_edit_and_cancel_respect_received_quantity():
    product = _product("qty")
    warehouse = _warehouse()
    ok, order_id = stock.create_order(product, 5, expected_at="2027-01-10",
                                      note="prva")
    assert ok, order_id
    ok, message = stock.update_order(order_id, 3, expected_at="2027-01-20",
                                     note="ispravljeno")
    assert ok, message
    order = stock.get_order(order_id)
    assert order["qty"] == 3
    assert order["expected_at"] == "2027-01-20"
    assert order["note"] == "ispravljeno"

    ok, message = stock.receive_order(order_id, 2, "warehouse", warehouse)
    assert ok, message
    ok, message = stock.update_order(order_id, 1)
    assert not ok
    assert "primljene" in message
    ok, message = stock.cancel_order(order_id)
    assert ok, message
    assert stock.get_order(order_id)["cancelled_at"] is not None
    assert stock.list_orders(open_only=True, product_id=product) == []
    assert stock.product_summary(product)["incoming"] == 0
    ok, message = stock.receive_order(order_id, 1, "warehouse", warehouse)
    assert not ok
    assert "otkazana" in message.lower()


def test_cancelled_or_reduced_order_reopens_ordered_obligations():
    customer = _contact("TEST REOPEN ORDER CUSTOMER", "client")
    product = _product("serialized")
    ok, obligation_id = stock.create_obligation(product, 4, customer)
    assert ok, obligation_id
    ok, order_id = stock.create_order(product, 4)
    assert ok, order_id
    ok, message = stock.mark_obligation_ordered(obligation_id)
    assert ok, message
    assert stock.get_obligation(obligation_id)["state"] == "ordered"
    ok, message = stock.cancel_order(order_id)
    assert ok, message
    assert stock.get_obligation(obligation_id)["state"] == "open"

    product2 = _product("serialized")
    ok, obligation2 = stock.create_obligation(product2, 4, customer)
    assert ok, obligation2
    ok, order2 = stock.create_order(product2, 4)
    assert ok, order2
    ok, message = stock.mark_obligation_ordered(obligation2)
    assert ok, message
    ok, message = stock.update_order(order2, 2)
    assert ok, message
    assert stock.get_obligation(obligation2)["state"] == "open"
