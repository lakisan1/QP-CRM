"""Admin -> Website Sync: runtime parameters for the product_sync pull.

The values used to be hard-coded / env-only. They now live in
global_settings (with the config/env values as fallback) and are editable
here or through PUT /api/v1/sync/settings.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from flask import flash, redirect, render_template, request, url_for

from ..app import bp, get_db
from qp_crm.shared.site_sync_settings import (
    SITE_SYNC_DEFAULTS,
    SITE_SYNC_SETTING_KEYS,
    WEEKDAY_CHOICES,
    clear_woocommerce_credentials as clear_woo_credentials,
    clear_wordpress_credentials as clear_wp_credentials,
    get_push_schedule,
    get_site_sync_settings,
    get_woocommerce_credentials,
    get_woocommerce_public_info,
    get_wordpress_credentials,
    get_wordpress_public_info,
    normalize_push_schedule,
    reset_site_sync_settings,
    save_push_schedule,
    save_site_sync_settings,
    save_woocommerce_credentials as save_woo_credentials,
    save_wordpress_credentials as save_wp_credentials,
    validate_site_sync_updates,
)
from qp_crm.services.site_price_sync_service import (
    get_price_sync_state,
    next_scheduled_slot,
    push_prices_now as run_price_push_now,
)


@bp.route("/website_sync")
def website_sync():
    conn = get_db()
    try:
        settings = get_site_sync_settings(conn)
        woo_public = get_woocommerce_public_info(conn)
        woo_error = get_woocommerce_credentials(conn).get("error")
        wp_public = get_wordpress_public_info(conn)
        wp_error = get_wordpress_credentials(conn).get("error")
        sync_state = get_price_sync_state(conn)
        push_schedule = get_push_schedule(conn)
        sync_errors = conn.execute(
            """
            SELECT s.product_id, COALESCE(p.name, '[deleted product]') AS name,
                   s.last_error, s.last_attempt_at
            FROM site_price_sync s
            LEFT JOIN products p ON p.id = s.product_id
            WHERE s.last_error IS NOT NULL
            ORDER BY s.last_attempt_at DESC
            LIMIT 20;
            """
        ).fetchall()
    finally:
        conn.close()
    next_run = None
    if push_schedule.get("enabled"):
        next_run = next_scheduled_slot(
            push_schedule, datetime.now(timezone.utc))
    next_run_text = None
    if next_run is not None:
        next_run_text = next_run.astimezone(
            ZoneInfo("Europe/Belgrade")).strftime("%d.%m.%Y. %H:%M")
    weekday_name = dict(WEEKDAY_CHOICES).get(
        int(push_schedule.get("weekday", 0)), "")
    return render_template(
        "admin/website_sync.html",
        settings=settings,
        defaults=SITE_SYNC_DEFAULTS,
        woo_public=woo_public,
        woo_error=woo_error,
        wp_public=wp_public,
        wp_error=wp_error,
        sync_state=sync_state,
        sync_errors=sync_errors,
        push_schedule=push_schedule,
        weekday_choices=WEEKDAY_CHOICES,
        push_weekday_name=weekday_name,
        next_run_text=next_run_text,
    )


@bp.route("/website_sync/save", methods=["POST"])
def save_website_sync_settings():
    form = {
        name: (request.form.get(name) or "").strip()
        for name in SITE_SYNC_SETTING_KEYS
    }
    if any(not value for value in form.values()):
        flash(
            "Sva polja su obavezna. Za podrazumevane vrednosti koristi "
            "„Resetuj na podrazumevano“.",
            "error",
        )
        return redirect(url_for("admin.website_sync"))

    updates, errors = validate_site_sync_updates(form)
    if errors:
        for message in errors.values():
            flash(message, "error")
        return redirect(url_for("admin.website_sync"))

    conn = get_db()
    try:
        cur = conn.cursor()
        save_site_sync_settings(cur, updates)
        conn.commit()
    finally:
        conn.close()
    flash("Website Sync podešavanja su sačuvana.", "success")
    return redirect(url_for("admin.website_sync"))


@bp.route("/website_sync/reset", methods=["POST"])
def reset_website_sync_settings():
    conn = get_db()
    try:
        cur = conn.cursor()
        reset_site_sync_settings(cur)
        conn.commit()
    finally:
        conn.close()
    flash(
        "Website Sync podešavanja su vraćena na podrazumevane vrednosti.",
        "success",
    )
    return redirect(url_for("admin.website_sync"))


@bp.route("/website_sync/woocommerce/save", methods=["POST"])
def save_woocommerce_credentials():
    key = (request.form.get("woo_consumer_key") or "").strip()
    secret = (request.form.get("woo_consumer_secret") or "").strip()
    if not key:
        flash("Consumer key is required.", "error")
        return redirect(url_for("admin.website_sync"))
    existing = get_woocommerce_credentials()
    if not secret:
        if not existing.get("consumer_secret"):
            flash("Consumer secret is required.", "error")
            return redirect(url_for("admin.website_sync"))
        if existing.get("consumer_key") != key:
            flash(
                "Enter the Consumer secret for the new Consumer key.",
                "error",
            )
            return redirect(url_for("admin.website_sync"))
        secret = existing["consumer_secret"]

    conn = get_db()
    try:
        cur = conn.cursor()
        save_woo_credentials(cur, key, secret)
        conn.commit()
    finally:
        conn.close()
    flash("WooCommerce credentials saved.", "success")
    return redirect(url_for("admin.website_sync"))


@bp.route("/website_sync/woocommerce/clear", methods=["POST"])
def clear_woocommerce_credentials():
    conn = get_db()
    try:
        cur = conn.cursor()
        clear_woo_credentials(cur)
        conn.commit()
    finally:
        conn.close()
    flash("WooCommerce credentials removed.", "success")
    return redirect(url_for("admin.website_sync"))


@bp.route("/website_sync/wordpress/save", methods=["POST"])
def save_wordpress_credentials():
    username = (request.form.get("wp_username") or "").strip()
    app_password = (request.form.get("wp_app_password") or "").strip()
    if not username:
        flash("WordPress username is required.", "error")
        return redirect(url_for("admin.website_sync"))
    existing = get_wordpress_credentials()
    if not app_password:
        if not existing.get("app_password"):
            flash("WordPress Application Password is required.", "error")
            return redirect(url_for("admin.website_sync"))
        if existing.get("username") != username:
            flash(
                "Enter the WordPress Application Password for the new username.",
                "error",
            )
            return redirect(url_for("admin.website_sync"))
        app_password = existing["app_password"]

    conn = get_db()
    try:
        cur = conn.cursor()
        save_wp_credentials(cur, username, app_password)
        conn.commit()
    finally:
        conn.close()
    flash("WordPress media upload credentials saved.", "success")
    return redirect(url_for("admin.website_sync"))


@bp.route("/website_sync/wordpress/clear", methods=["POST"])
def clear_wordpress_credentials():
    conn = get_db()
    try:
        cur = conn.cursor()
        clear_wp_credentials(cur)
        conn.commit()
    finally:
        conn.close()
    flash("WordPress media upload credentials removed.", "success")
    return redirect(url_for("admin.website_sync"))


@bp.route("/website_sync/push_prices", methods=["POST"])
def push_prices_now():
    result = run_price_push_now(force=True)
    if not result.get("ok"):
        flash(result.get("error") or "Price push failed.", "error")
    else:
        message = (
            f"Pushed {result['pushed']} product(s); "
            f"unchanged {result['unchanged']}; "
            f"skipped {result['skipped']} (no CRM price)."
        )
        errors = result.get("errors") or []
        if errors:
            first = errors[0]
            message += (
                f" {len(errors)} failed - "
                f"{first.get('name') or first.get('product_id')}: "
                f"{first.get('error')}"
            )
            flash(message, "error")
        else:
            flash(message, "success")
    return redirect(url_for("admin.website_sync"))


@bp.route("/website_sync/schedule/save", methods=["POST"])
def save_push_schedule_settings():
    conn = get_db()
    try:
        existing = get_push_schedule(conn)
    finally:
        conn.close()

    raw = {
        "enabled": request.form.get("push_enabled") or "0",
        "frequency": request.form.get("push_frequency") or existing["frequency"],
        "weekday": request.form.get("push_weekday") or existing["weekday"],
        "anchor_date": (
            request.form.get("push_anchor_date") or existing["anchor_date"]),
        "times": [
            request.form.get("push_time_1") or "",
            request.form.get("push_time_2") or "",
        ],
    }
    schedule, errors = normalize_push_schedule(raw, existing)
    if errors:
        for message in errors.values():
            flash(message, "error")
        return redirect(url_for("admin.website_sync"))

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = get_db()
    try:
        save_push_schedule(conn.cursor(), schedule, effective_from=now_iso)
        conn.commit()
    finally:
        conn.close()
    flash("Automatic price push schedule saved.", "success")
    return redirect(url_for("admin.website_sync"))
