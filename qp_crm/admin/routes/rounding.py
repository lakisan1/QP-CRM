"""Price rounding rule management routes."""

from flask import render_template, request, redirect, url_for, flash

from qp_crm.services import price_settings_service

from ..app import bp, get_db


def _render_price_settings():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM price_rounding_rules ORDER BY target ASC, limit_val ASC;")
    rules = cur.fetchall()

    rules_by_target = {'price': [], 'discount': []}
    for r in rules:
        if r['target'] in rules_by_target:
            rules_by_target[r['target']].append(r)
    stale_settings = price_settings_service.get_settings(conn)
    conn.close()
    return render_template(
        "admin/rounding_rules.html",
        rules_by_target=rules_by_target,
        stale_price_enabled=stale_settings["enabled"],
        stale_price_days=stale_settings["days"],
        stale_price_min=price_settings_service.MIN_STALE_DAYS,
        stale_price_max=price_settings_service.MAX_STALE_DAYS,
    )


@bp.route("/price_settings")
def price_settings_page():
    return _render_price_settings()


@bp.route("/rounding_rules")
def list_rounding_rules():
    # Old URL kept as an alias for bookmarks/existing links.
    return _render_price_settings()


@bp.route("/price_settings/stale", methods=["POST"])
def save_stale_price_settings():
    enabled = request.form.get("stale_price_enabled") == "1"
    raw_days = request.form.get("stale_price_days")
    days = price_settings_service.parse_days(raw_days)
    if days is None:
        if not enabled and not (raw_days or "").strip():
            days = price_settings_service.DEFAULT_STALE_DAYS
        else:
            flash("Broj dana mora biti ceo broj između 1 i 999.", "error")
            return redirect(url_for("admin.price_settings_page"))

    conn = get_db()
    cur = conn.cursor()
    price_settings_service.save_settings(cur, enabled, days)
    conn.commit()
    conn.close()
    flash("Price settings saved.", "success")
    return redirect(url_for("admin.price_settings_page"))

@bp.route("/add_rounding_rule", methods=["POST"])
def add_rounding_rule():
    target = request.form.get("target")
    limit_val = float(request.form.get("limit_val") or 0)
    step_val = float(request.form.get("step_val") or 0)
    method = request.form.get("method", "UP")
    
    if not target or limit_val <= 0 or step_val <= 0:
        flash("Invalid rule data.", "error")
        return redirect(url_for("admin.price_settings_page"))
        
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO price_rounding_rules (target, limit_val, step_val, method)
        VALUES (?, ?, ?, ?);
    """, (target, limit_val, step_val, method))
    conn.commit()
    conn.close()
    
    flash("Rounding rule added.", "success")
    return redirect(url_for("admin.price_settings_page"))

@bp.route("/delete_rounding_rule", methods=["POST"])
def delete_rounding_rule():
    rule_id = request.form.get("rule_id")
    if not rule_id:
        return redirect(url_for("admin.price_settings_page"))
        
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM price_rounding_rules WHERE id = ?;", (rule_id,))
    conn.commit()
    conn.close()
    
    flash("Rounding rule deleted.", "success")
    return redirect(url_for("admin.price_settings_page"))
