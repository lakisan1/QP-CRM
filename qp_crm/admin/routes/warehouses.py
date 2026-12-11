"""Admin -> Magacini: the warehouse/van pick list.

The device table's "in stock" location is chosen from this closed list (user
request 2026-12-10), so the values cannot drift into free-text ("magacin3" vs
"Magacin 3"). ONLY an admin can add or deactivate a warehouse: this blueprint
is gated with require_role("admin") in admin/app.py and the nav entry lives
under the Admin panel.
"""
import sqlite3

from flask import flash, redirect, render_template, request, url_for

from ..app import bp, get_db


@bp.route("/warehouses")
def list_warehouses():
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM warehouses ORDER BY is_active DESC, name;").fetchall()
    # How many devices currently sit at each warehouse -- shown as a hint
    # before deactivating one. Keyed by warehouse_id (the live link); the
    # name fallback keeps legacy rows visible before the one-time backfill.
    counts = {row["warehouse_id"]: row["n"] for row in conn.execute(
        "SELECT COALESCE(e.warehouse_id, w.id) AS warehouse_id, COUNT(*) AS n "
        "FROM equipment e LEFT JOIN warehouses w ON w.name = e.location "
        "WHERE e.location IS NOT NULL AND TRIM(e.location) <> '' "
        "GROUP BY COALESCE(e.warehouse_id, w.id);")}
    conn.close()
    return render_template("admin/warehouses.html", warehouses=rows,
                           device_counts=counts)


@bp.route("/warehouses/add", methods=["POST"])
def add_warehouse():
    name = " ".join((request.form.get("name") or "").split())
    if not name:
        flash("Naziv magacina je obavezan.", "error")
        return redirect(url_for("admin.list_warehouses"))
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO warehouses (name, is_active, created_at) "
            "VALUES (?, 1, datetime('now'));", (name,))
        conn.commit()
        flash(f"Magacin „{name}“ je dodat.", "success")
    except sqlite3.IntegrityError:
        flash(f"Magacin „{name}“ već postoji.", "error")
    finally:
        conn.close()
    return redirect(url_for("admin.list_warehouses"))


@bp.route("/warehouses/<int:warehouse_id>/rename", methods=["POST"])
def rename_warehouse(warehouse_id):
    """Rename a warehouse and propagate it through the program.

    The id is the identity; `name` is only the label. Current devices are
    updated through equipment.warehouse_id (so the table/counts follow), and
    history views resolve the CURRENT name through stock_movements.warehouse_id
    -- the stored notes stay untouched (no history rewriting).
    """
    name = " ".join((request.form.get("name") or "").split())
    if not name:
        flash("Naziv magacina je obavezan.", "error")
        return redirect(url_for("admin.list_warehouses"))
    if len(name) > 100:
        flash("Naziv magacina može imati najviše 100 karaktera.", "error")
        return redirect(url_for("admin.list_warehouses"))
    conn = get_db()
    row = conn.execute("SELECT id, name FROM warehouses WHERE id = ?;",
                       (warehouse_id,)).fetchone()
    if row is None:
        conn.close()
        flash("Magacin ne postoji.", "error")
        return redirect(url_for("admin.list_warehouses"))
    old_name = row["name"]
    if name == old_name:
        conn.close()
        flash("Naziv je već takav.", "success")
        return redirect(url_for("admin.list_warehouses"))
    duplicate = conn.execute(
        "SELECT id FROM warehouses WHERE name = ? AND id <> ?;",
        (name, warehouse_id)).fetchone()
    if duplicate is not None:
        conn.close()
        flash(f"Magacin „{name}“ već postoji.", "error")
        return redirect(url_for("admin.list_warehouses"))
    conn.execute("UPDATE warehouses SET name = ? WHERE id = ?;", (name, warehouse_id))
    # Current devices: id link first, then the legacy text rows that predate
    # the one-time backfill (same exact old name, so no customer site matches).
    conn.execute("UPDATE equipment SET location = ? WHERE warehouse_id = ?;",
                 (name, warehouse_id))
    conn.execute(
        "UPDATE equipment SET location = ?, warehouse_id = ? "
        "WHERE warehouse_id IS NULL AND location = ?;",
        (name, warehouse_id, old_name))
    conn.commit()
    conn.close()
    flash(f"Magacin „{old_name}“ je preimenovan u „{name}“.", "success")
    return redirect(url_for("admin.list_warehouses"))


@bp.route("/warehouses/<int:warehouse_id>/toggle", methods=["POST"])
def toggle_warehouse(warehouse_id):
    """Deactivate/reactivate instead of deleting: devices keep their location
    snapshot even if the warehouse is retired."""
    conn = get_db()
    row = conn.execute("SELECT id, name, is_active FROM warehouses WHERE id = ?;",
                       (warehouse_id,)).fetchone()
    if row is None:
        conn.close()
        flash("Magacin ne postoji.", "error")
        return redirect(url_for("admin.list_warehouses"))
    new_state = 0 if row["is_active"] else 1
    conn.execute("UPDATE warehouses SET is_active = ? WHERE id = ?;",
                 (new_state, warehouse_id))
    conn.commit()
    conn.close()
    flash(f"Magacin „{row['name']}“ je {'aktiviran' if new_state else 'deaktiviran'}.",
          "success")
    return redirect(url_for("admin.list_warehouses"))
