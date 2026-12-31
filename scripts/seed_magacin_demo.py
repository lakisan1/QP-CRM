#!/usr/bin/env python3
"""Seed a large, dev-only Magacin v2 demo dataset.

All rows use the display prefix ``DEMO MAGACIN``. Re-running the script
replaces that demo data (and only that data) so the UI can be exercised
repeatedly. Do not run in production.

Run from the project root:
    venv/bin/python scripts/seed_magacin_demo.py
"""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from qp_crm.services import contact_service
from qp_crm.services import stock_service as stock
from qp_crm.shared.db import get_db

PREFIX = "DEMO MAGACIN"
STATUSES = ("unpaid", "deposit", "paid")
CUSTOMERS = []
SITE_CUSTOMERS = []
EMPLOYEES = []
WAREHOUSES = []
VEHICLES = []
SERIALS = []
PRODUCTS = []
ORDERS = []
OBLIGATIONS = []
ADMIN_ID = None


def _admin_id(conn):
    row = conn.execute(
        "SELECT id FROM users WHERE role = 'admin' ORDER BY id LIMIT 1;"
    ).fetchone()
    return row["id"] if row else None


def _placeholders(values):
    return ",".join("?" for _ in values)


def _delete_demo(conn):
    cur = conn.cursor()
    product_ids = [r["id"] for r in cur.execute(
        "SELECT id FROM products WHERE name LIKE ?;", (PREFIX + "%",)
    )]
    contact_ids = [r["id"] for r in cur.execute(
        "SELECT id FROM contacts WHERE display_name LIKE ?;", (PREFIX + "%",)
    )]

    if product_ids:
        marks = _placeholders(product_ids)
        for table in ("stock_ledger", "stock_units", "stock_balances",
                      "stock_obligations", "stock_orders"):
            cur.execute(f"DELETE FROM {table} WHERE product_id IN ({marks});",
                        product_ids)
        cur.execute(f"DELETE FROM product_aliases WHERE product_id IN ({marks});",
                    product_ids)
        cur.execute(f"DELETE FROM prices WHERE product_id IN ({marks});",
                    product_ids)
        cur.execute(
            f"DELETE FROM product_suggestion_dismissals "
            f"WHERE product_id IN ({marks}) OR candidate_id IN ({marks});",
            product_ids + product_ids,
        )
        cur.execute(f"DELETE FROM products WHERE id IN ({marks});", product_ids)

    if contact_ids:
        marks = _placeholders(contact_ids)
        cur.execute(
            f"DELETE FROM stock_ledger WHERE "
            f"(from_kind IN ('customer','employee') AND from_id IN ({marks})) "
            f"OR (to_kind IN ('customer','employee') AND to_id IN ({marks}));",
            contact_ids + contact_ids,
        )
        cur.execute(
            f"DELETE FROM stock_units WHERE owner_contact_id IN ({marks}) "
            f"OR (location_kind IN ('customer','employee') AND location_id IN ({marks}));",
            contact_ids + contact_ids,
        )
        cur.execute(
            f"DELETE FROM stock_balances WHERE location_kind = 'employee' "
            f"AND location_id IN ({marks});", contact_ids
        )
        cur.execute(
            f"DELETE FROM stock_obligations WHERE customer_contact_id IN ({marks});",
            contact_ids,
        )
        cur.execute(
            f"DELETE FROM contact_roles WHERE contact_id IN ({marks});", contact_ids)
        cur.execute(
            f"DELETE FROM contact_locations WHERE contact_id IN ({marks});",
            contact_ids,
        )
        cur.execute(f"DELETE FROM contacts WHERE id IN ({marks});", contact_ids)
    conn.commit()


def _create_contact(name, role, kind="company", fields=None):
    ok, result = contact_service.create_contact(
        name, kind=kind, roles=(role,), fields=fields or {})
    if not ok:
        raise RuntimeError(f"Contact {name}: {result}")
    return result


def _create_product(name, brand, category, item_type, status="aktivan"):
    tracking = {
        "proizvod": "serialized",
        "deo": "qty",
        "dodatna_oprema": "qty",
    }[item_type]
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, description, brand, category, "
            "product_code, item_type, tracking_regime, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            (name, "Demo podaci za Magacin v2", brand, category,
             f"DM-{len(PRODUCTS) + 1:03d}", item_type, tracking, status),
        )
        product_id = cur.lastrowid
        conn.commit()
        PRODUCTS.append(product_id)
        return product_id
    finally:
        conn.close()


def _must(result, context):
    ok, value = result
    if not ok:
        raise RuntimeError(f"{context}: {value}")
    return value


def _unit(product_id, serial, location_kind, location_id, note="demo"):
    unit_id = _must(
        stock.create_unit(product_id, serial, location_kind, location_id,
                          note=note, moved_by=ADMIN_ID),
        f"create unit {serial}",
    )
    SERIALS.append(serial)
    return unit_id


def _stock_qty(product_id, qty, location_kind, location_id):
    _must(stock.add_quantity_stock(
        product_id, qty, location_kind, location_id, moved_by=ADMIN_ID,
        note="demo početno stanje"), f"qty stock {product_id}")


def _order(product_id, qty, days=20):
    order_id = _must(stock.create_order(
        product_id, qty,
        expected_at=(date.today() + timedelta(days=days)).isoformat(),
        note="demo porudžbina", created_by=ADMIN_ID),
        f"order {product_id}",
    )
    ORDERS.append(order_id)
    return order_id


def _obligation(product_id, qty, customer, index):
    obligation_id = _must(stock.create_obligation(
        product_id, qty, customer,
        payment_status=STATUSES[index % len(STATUSES)],
        note="demo zaduženje", created_by=ADMIN_ID),
        f"obligation {product_id}",
    )
    OBLIGATIONS.append(obligation_id)
    return obligation_id


def _deliver_unit(product_id, customer, serial_suffix, payment_index):
    unit_id = _unit(product_id, f"DEMO-DEL-{product_id:03d}-{serial_suffix}",
                    "warehouse", WAREHOUSES[0])
    obligation_id = _obligation(
        product_id, 1, customer, payment_index)
    _must(stock.deliver_unit(unit_id, customer, 0,
                             obligation_id=obligation_id,
                             note="demo isporuka", moved_by=ADMIN_ID),
          f"deliver unit {unit_id}")


def _seed_contacts():
    specs = (
        ("Kupac A", "Bulevar oslobođenja 10", "Novi Sad"),
        ("Kupac B", "Bulevar kralja Aleksandra 20", "Beograd"),
        ("Kupac C", "Obrenovićeva 30", "Niš"),
    )
    for suffix, address, city in specs:
        CUSTOMERS.append(_create_contact(
            f"{PREFIX} {suffix}", "client", "company",
            {"billing_address": address, "city": city,
             "phone": "060/000-000", "email": "demo@example.local"},
        ))
    CUSTOMERS.append(_create_contact(
        f"{PREFIX} Kupac Bez Adrese", "client", "company", {}))
    for i, name in enumerate(("Marko Marković", "Ana Anić")):
        EMPLOYEES.append(_create_contact(
            f"{PREFIX} Zaposleni {name}", "employee", "person",
            {"first_name": name.split()[0], "last_name": name.split()[1],
             "billing_address": "Radna 1", "city": "Beograd"},
        ))
    EMPLOYEES.append(_create_contact(
        f"{PREFIX} Spoljni Saradnik", "external_collaborator", "company",
        {"billing_address": "Servisna 5", "city": "Novi Sad"},
    ))
    SITE_CUSTOMERS.extend(CUSTOMERS[:3])
    for name, address, city in (
        ("Kupac A — Sajt 2", "Rumenačka 2", "Novi Sad"),
        ("Kupac B — Magacin", "Viline vode 4", "Beograd"),
    ):
        ok, result = contact_service.create_contact_location(
            CUSTOMERS[0 if "A" in name else 1], name, address, city)
        if not ok:
            raise RuntimeError(f"Customer site {name}: {result}")


def _seed_serialized(specs):
    for i, (name, brand, category) in enumerate(specs):
        product = _create_product(name, brand, category, "proizvod")
        # Base stock on two warehouses and occasionally on a van/person.
        for n in range(2):
            _unit(product, f"DEMO-S-{i:02d}-W1-{n + 1}", "warehouse",
                  WAREHOUSES[0])
        if len(WAREHOUSES) > 1 and i % 3 == 0:
            _unit(product, f"DEMO-S-{i:02d}-W2-1", "warehouse", WAREHOUSES[1])
        if VEHICLES and i % 4 == 0:
            _unit(product, f"DEMO-S-{i:02d}-VAN-1", "warehouse", VEHICLES[0])
        if i % 5 == 0:
            _unit(product, f"DEMO-S-{i:02d}-EMP-1", "employee", EMPLOYEES[0])

        customer = CUSTOMERS[i % len(CUSTOMERS)]
        if i % 2 == 0:
            qty = 2 + (i % 4)
            obligation = _obligation(product, qty, customer, i)
            if i % 4 == 0:
                order = _order(product, qty, days=10 + i)
                # Marking can be refused; demo should exercise both states.
                stock.mark_obligation_ordered(obligation)
            # i % 4 == 2 deliberately leaves a shortage for the manager.
        if i % 3 == 0:
            _deliver_unit(product, SITE_CUSTOMERS[(i + 1) % len(SITE_CUSTOMERS)],
                          "D1", i)
        if i % 5 == 0:
            unit = _unit(product, f"DEMO-S-{i:02d}-LOAN-1", "warehouse",
                         WAREHOUSES[0])
            status = "loaned" if i % 10 == 0 else "test_demo"
            _must(stock.issue_unit_to_customer(
                unit, SITE_CUSTOMERS[(i + 2) % len(SITE_CUSTOMERS)], status=status,
                note="demo pozajmica/test", moved_by=ADMIN_ID),
                "loan/test unit")
        if i % 6 == 0:
            unit = _unit(product, f"DEMO-S-{i:02d}-SERVICE-1", "warehouse",
                         WAREHOUSES[0])
            service_customer = SITE_CUSTOMERS[i % len(SITE_CUSTOMERS)]
            obligation = _obligation(product, 1, service_customer, 2)
            _must(stock.deliver_unit(
                unit, service_customer, 0, obligation_id=obligation,
                note="demo servis isporuka", moved_by=ADMIN_ID),
                "deliver service unit")
            _must(stock.return_unit_to_service(
                unit, "warehouse", WAREHOUSES[0],
                note="demo servis", moved_by=ADMIN_ID), "return to service")
        if i % 7 == 0:
            obligation = _obligation(
                product, 2, CUSTOMERS[(i + 1) % len(CUSTOMERS)], i)
            _must(stock.cancel_obligation(obligation), "cancel obligation")
        if i % 8 == 0:
            order = _order(product, 2, days=30 + i)
            _must(stock.cancel_order(order), "cancel order")
        if i % 9 == 0:
            order = _order(product, 2, days=40 + i)
            _must(stock.receive_order(
                order, 1, "warehouse", WAREHOUSES[0],
                serials=[f"DEMO-PART-{i:02d}-1"],
                note="demo delimičan prijem", moved_by=ADMIN_ID),
                "partial receive")
        if i % 7 == 1:
            _order(product, 3, days=50 + i)


def _seed_qty(specs):
    for i, (name, brand, category, item_type) in enumerate(specs):
        product = _create_product(name, brand, category, item_type)
        _stock_qty(product, 5 + i, "warehouse", WAREHOUSES[0])
        if len(WAREHOUSES) > 1 and i % 2 == 0:
            _stock_qty(product, 2, "warehouse", WAREHOUSES[1])
        if VEHICLES and i % 3 == 0:
            _stock_qty(product, 1, "warehouse", VEHICLES[0])
        if i % 4 == 0:
            _stock_qty(product, 2, "employee", EMPLOYEES[0])

        customer = CUSTOMERS[i % len(CUSTOMERS)]
        if i % 2 == 0:
            obligation = _obligation(product, 3 + (i % 3), customer, i)
            if i % 4 == 0:
                _order(product, 2, days=12 + i)
                stock.mark_obligation_ordered(obligation)
        if i % 3 == 1:
            delivery_customer = SITE_CUSTOMERS[(i + 1) % len(SITE_CUSTOMERS)]
            obligation = _obligation(product, 2, delivery_customer, i + 1)
            _must(stock.deliver_quantity(
                product, 1, "warehouse", WAREHOUSES[0], delivery_customer, 0,
                obligation_id=obligation, note="demo količinska isporuka",
                moved_by=ADMIN_ID), "deliver quantity")
        if i % 5 == 2:
            order = _order(product, 2, days=22 + i)
            _must(stock.cancel_order(order), "cancel qty order")
        if i % 6 == 3:
            order = _order(product, 5, days=32 + i)
            _must(stock.receive_order(
                order, 2, "warehouse", WAREHOUSES[0],
                note="demo delimičan prijem količine", moved_by=ADMIN_ID),
                "partial qty receive")
        if i % 7 == 4:
            obligation = _obligation(product, 2, customer, i + 2)
            _must(stock.cancel_obligation(obligation), "cancel qty obligation")
        if i % 8 == 5:
            _order(product, 4, days=45 + i)


def _seed_temp():
    products = (
        (f"{PREFIX} Privremeni deo X-01", "DEMO Brend A", "Filteri", "deo"),
        (f"{PREFIX} Privremeni uređaj X-02", "DEMO Brend B", "Pumpe", "proizvod"),
        (f"{PREFIX} Privremeni filter X-03", "DEMO Brend C", "Filteri", "deo"),
    )
    for i, (name, brand, category, item_type) in enumerate(products):
        product = _create_product(name, brand, category, item_type,
                                  status="privremen")
        if i == 0:
            _stock_qty(product, 2, "warehouse", WAREHOUSES[0])
            _obligation(product, 1, CUSTOMERS[0], 1)
        elif i == 1:
            _unit(product, f"DEMO-TMP-02-1", "warehouse", WAREHOUSES[0])
        else:
            _order(product, 2, days=60)


def main():
    global ADMIN_ID, WAREHOUSES, VEHICLES
    conn = get_db()
    try:
        ADMIN_ID = _admin_id(conn)
        WAREHOUSES = [r["id"] for r in conn.execute(
            "SELECT id FROM warehouses WHERE is_active = 1 "
            "AND kind = 'warehouse' ORDER BY id;")]
        VEHICLES = [r["id"] for r in conn.execute(
            "SELECT id FROM warehouses WHERE is_active = 1 "
            "AND kind = 'vehicle' ORDER BY id;")]
        _delete_demo(conn)
    finally:
        conn.close()

    _seed_contacts()
    serialized_specs = (
        (f"{PREFIX} Pumpa P-201", "DEMO Brend A", "Pumpe"),
        (f"{PREFIX} Pumpa P-202", "DEMO Brend A", "Pumpe"),
        (f"{PREFIX} Pumpa P-203", "DEMO Brend B", "Pumpe"),
        (f"{PREFIX} Pumpa P-204", "DEMO Brend B", "Pumpe"),
        (f"{PREFIX} Motor M-301", "DEMO Brend B", "Motori"),
        (f"{PREFIX} Motor M-302", "DEMO Brend B", "Motori"),
        (f"{PREFIX} Motor M-303", "DEMO Brend C", "Motori"),
        (f"{PREFIX} Motor M-304", "DEMO Brend A", "Motori"),
        (f"{PREFIX} Kompresor K-401", "DEMO Brend A", "Kompresori"),
        (f"{PREFIX} Kompresor K-402", "DEMO Brend A", "Kompresori"),
        (f"{PREFIX} Kompresor K-403", "DEMO Brend B", "Kompresori"),
        (f"{PREFIX} Kompresor K-404", "DEMO Brend C", "Kompresori"),
        (f"{PREFIX} Dizalica D-501", "DEMO Brend C", "Dizalice"),
        (f"{PREFIX} Dizalica D-502", "DEMO Brend C", "Dizalice"),
        (f"{PREFIX} Dizalica D-503", "DEMO Brend A", "Dizalice"),
    )
    qty_specs = (
        (f"{PREFIX} Filter ulja F-01", "DEMO Brend A", "Filteri", "deo"),
        (f"{PREFIX} Filter vazduha F-02", "DEMO Brend B", "Filteri", "deo"),
        (f"{PREFIX} Filter goriva F-03", "DEMO Brend A", "Filteri", "deo"),
        (f"{PREFIX} Ulje 15W40 U-01", "DEMO Brend C", "Ulja", "deo"),
        (f"{PREFIX} Ulje hidraulično U-02", "DEMO Brend C", "Ulja", "deo"),
        (f"{PREFIX} Ležaj L-01", "DEMO Brend B", "Ležajevi", "deo"),
        (f"{PREFIX} Ležaj L-02", "DEMO Brend A", "Ležajevi", "deo"),
        (f"{PREFIX} Zaptivka Z-01", "DEMO Brend B", "Zaptivke", "deo"),
        (f"{PREFIX} Crevo visokog pritiska C-01", "DEMO Brend A", "Pumpe", "deo"),
        (f"{PREFIX} Ventil V-01", "DEMO Brend B", "Pumpe", "deo"),
        (f"{PREFIX} Manometar M-01", "DEMO Brend C", "Pumpe", "dodatna_oprema"),
        (f"{PREFIX} Rezervoar R-01", "DEMO Brend A", "Pumpe", "dodatna_oprema"),
        (f"{PREFIX} Alat set A-01", "DEMO Brend B", "Alati", "dodatna_oprema"),
        (f"{PREFIX} Elektroda E-01", "DEMO Brend C", "Alati", "dodatna_oprema"),
        (f"{PREFIX} Kuka H-01", "DEMO Brend C", "Dizalice", "dodatna_oprema"),
    )
    _seed_serialized(serialized_specs)
    _seed_qty(qty_specs)
    _seed_temp()

    conn = get_db()
    try:
        counts = {
            "products": conn.execute(
                "SELECT COUNT(*) FROM products WHERE name LIKE ?;",
                (PREFIX + "%",)).fetchone()[0],
            "stock_units": conn.execute(
                "SELECT COUNT(*) FROM stock_units;").fetchone()[0],
            "stock_balances": conn.execute(
                "SELECT COUNT(*) FROM stock_balances;").fetchone()[0],
            "stock_orders": conn.execute(
                "SELECT COUNT(*) FROM stock_orders;").fetchone()[0],
            "stock_obligations": conn.execute(
                "SELECT COUNT(*) FROM stock_obligations;").fetchone()[0],
        }
    finally:
        conn.close()
    print("Demo Magacin seed complete:")
    for key, value in counts.items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
