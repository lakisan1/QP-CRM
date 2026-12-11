"""Admin -> Magacini (user answer 2026-12-10): the warehouse pick list is
admin-only; adding is explicit and duplicates are rejected."""
from conftest import csrf_token_for, login_client

from qp_crm.main import app
from qp_crm.shared.auth import DEFAULT_PASSWORDS
from qp_crm.shared.db import get_db


def _count(name):
    conn = get_db()
    try:
        return conn.execute("SELECT COUNT(*) FROM warehouses WHERE name = ?;",
                            (name,)).fetchone()[0]
    finally:
        conn.close()


def _cleanup(name):
    conn = get_db()
    try:
        conn.execute("DELETE FROM warehouses WHERE name = ?;", (name,))
        conn.commit()
    finally:
        conn.close()


def test_warehouses_page_is_admin_only():
    client = login_client(app.test_client(), "pricing")  # staff account
    assert client.get("/admin/warehouses").status_code == 403
    token = csrf_token_for(client)
    assert client.post("/admin/warehouses/add",
                       data={"_csrf_token": token,
                             "name": "Nije Admin"}).status_code == 403


def test_admin_adds_and_toggles_a_warehouse():
    client = login_client(app.test_client(), "admin", DEFAULT_PASSWORDS["admin"])
    token = csrf_token_for(client)
    name = "Test Magacin Admin"
    _cleanup(name)
    try:
        response = client.post("/admin/warehouses/add",
                               data={"_csrf_token": token, "name": name})
        assert response.status_code == 302
        assert _count(name) == 1

        # duplicate rejected, still exactly one row
        client.post("/admin/warehouses/add",
                    data={"_csrf_token": token, "name": name})
        assert _count(name) == 1

        # the page lists it and the toggle flips is_active
        html = client.get("/admin/warehouses").data.decode()
        assert name in html
        conn = get_db()
        try:
            row = conn.execute("SELECT id, is_active FROM warehouses WHERE name = ?;",
                               (name,)).fetchone()
        finally:
            conn.close()
        assert row["is_active"] == 1
        client.post(f"/admin/warehouses/{row['id']}/toggle",
                    data={"_csrf_token": token})
        conn = get_db()
        try:
            assert conn.execute("SELECT is_active FROM warehouses WHERE id = ?;",
                                (row["id"],)).fetchone()["is_active"] == 0
        finally:
            conn.close()
    finally:
        _cleanup(name)


def _warehouse_id(name):
    conn = get_db()
    try:
        row = conn.execute("SELECT id FROM warehouses WHERE name = ?;",
                           (name,)).fetchone()
        return row["id"] if row else None
    finally:
        conn.close()


def _drop_warehouse_test_data(names):
    conn = get_db()
    try:
        placeholders = ",".join("?" for _ in names)
        ids = [r["id"] for r in conn.execute(
            f"SELECT id FROM warehouses WHERE name IN ({placeholders});", names)]
        if ids:
            marks = ",".join("?" for _ in ids)
            conn.execute(f"DELETE FROM stock_movements WHERE warehouse_id IN ({marks});", ids)
            conn.execute(f"DELETE FROM equipment WHERE warehouse_id IN ({marks});", ids)
        conn.execute(f"DELETE FROM warehouses WHERE name IN ({placeholders});", names)
        conn.execute("DELETE FROM products WHERE name = 'Rename Test Product';")
        conn.commit()
    finally:
        conn.close()


def test_rename_warehouse_propagates_to_devices_and_history():
    """Rename = one master-row edit: current devices follow through
    equipment.warehouse_id, and old movement notes render the CURRENT name
    without rewriting the stored snapshot."""
    from qp_crm.services import device_service

    old, new = "Test Rename Stari", "Test Rename Novi"
    _drop_warehouse_test_data([old, new])
    client = login_client(app.test_client(), "admin", DEFAULT_PASSWORDS["admin"])
    token = csrf_token_for(client)
    try:
        assert client.post("/admin/warehouses/add",
                           data={"_csrf_token": token, "name": old}).status_code == 302
        wid = _warehouse_id(old)

        conn = get_db()
        try:
            cur = conn.cursor()
            cur.execute("INSERT INTO products (name) VALUES ('Rename Test Product');")
            pid = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
        ok, eid = device_service.create_device(
            product_id=pid, status="in_stock", warehouse_id=wid,
            initial_movement=True, notes="rename test")
        assert ok, eid

        assert client.post(f"/admin/warehouses/{wid}/rename",
                           data={"_csrf_token": token, "name": new}).status_code == 302

        conn = get_db()
        try:
            assert conn.execute("SELECT name FROM warehouses WHERE id = ?;",
                                (wid,)).fetchone()["name"] == new
            device = conn.execute(
                "SELECT location, warehouse_id FROM equipment WHERE id = ?;",
                (eid,)).fetchone()
            assert device["location"] == new
            assert device["warehouse_id"] == wid
            assert conn.execute("SELECT COUNT(*) FROM equipment WHERE location = ?;",
                                (old,)).fetchone()[0] == 0
        finally:
            conn.close()

        history = device_service.device_history(eid)
        notes = " | ".join((m["note"] or "") for m in history)
        assert new in notes
        assert old not in notes
        html = client.get("/admin/warehouses").data.decode()
        assert new in html

        # duplicate name is rejected: the second warehouse keeps its name
        other = "Test Rename Drugi"
        assert client.post("/admin/warehouses/add",
                           data={"_csrf_token": token, "name": other}).status_code == 302
        other_id = _warehouse_id(other)
        client.post(f"/admin/warehouses/{other_id}/rename",
                    data={"_csrf_token": token, "name": new})
        assert _warehouse_id(other) == other_id
    finally:
        _drop_warehouse_test_data([old, new, "Test Rename Drugi"])
