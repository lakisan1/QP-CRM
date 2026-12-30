"""Core admin routes: login, logout and the admin dashboard."""

from flask import render_template, redirect, url_for
import time

from ..app import bp, get_db, get_country_list, fetch_mandatory_fields
from qp_crm.services import contact_service
from qp_crm.shared.web import get_theme

@bp.route("/login", methods=["GET", "POST"])
def login():
    # Phase 3: ONE unified login on the top-level app (/login); redirect
    # keeps old bookmarks alive.
    return redirect(url_for("auth.login", next=url_for("admin.index")))

@bp.route("/logout")
def logout():
    # Unified logout everywhere (Phase 3 step 3).
    return redirect(url_for("auth.logout"))

def _get_setting(cur, key, default):
    cur.execute("SELECT value FROM global_settings WHERE key = ?;", (key,))
    row = cur.fetchone()
    return row["value"] if row else default


def _presets_by_category(cur):
    cur.execute("SELECT * FROM text_presets ORDER BY name ASC;")
    presets_by_cat = {'delivery': [], 'payment': [], 'note': [], 'extra': []}
    for p in cur.fetchall():
        if p['category'] in presets_by_cat:
            presets_by_cat[p['category']].append(p)
    return presets_by_cat


@bp.route("/")
def index():
    conn = get_db()
    cur = conn.cursor()

    current_date_format = _get_setting(cur, "date_format", "YYYY-MM-DD")

    # Theme is a per-browser cookie (the single store; /settings and the
    # dashboard Theme select write it). The old global_settings 'theme' row
    # is no longer read anywhere -- dashboard renders the cookie exactly
    # like every other screen page.
    current_theme = get_theme()
    current_language = _get_setting(cur, "language", "en")
    default_items_per_page = _get_setting(cur, "default_items_per_page", "25")

    conn.close()

    return render_template(
        "admin/admin_dashboard.html",
        current_date_format=current_date_format,
        current_theme=current_theme,
        current_language=current_language,
        default_items_per_page=default_items_per_page,
        timestamp=int(time.time()),
        theme=current_theme,
    )


@bp.route("/offers_settings")
def offers_settings():
    conn = get_db()
    cur = conn.cursor()

    current_theme = get_theme()
    auto_offer_numbering = _get_setting(cur, "auto_offer_numbering", "false")
    allow_duplicate_names = _get_setting(cur, "allow_duplicate_names", "false")
    enable_product_discount = _get_setting(cur, "enable_product_discount", "true")
    current_language = _get_setting(cur, "language", "en")
    default_vat_percent = _get_setting(cur, "default_vat_percent", "20")
    default_validity_days = _get_setting(cur, "default_validity_days", "10")
    default_country = _get_setting(cur, "default_country", "Srbija")
    email_offer_subject = _get_setting(cur, "email_offer_subject", "Ponuda br. {offer_number}")
    email_offer_body = _get_setting(
        cur,
        "email_offer_body",
        "Postovani,\n\nU prilogu vam saljemo ponudu br. {offer_number}.\n\nSrdacan pozdrav,\nVas Tim",
    )
    presets_by_cat = _presets_by_category(cur)
    mandatory_fields = fetch_mandatory_fields(cur)
    offer_responsible_required = _get_setting(
        cur, "offer_responsible_required", "true")
    offers_without_responsible = cur.execute(
        "SELECT id, offer_number, date, client_name FROM offers "
        "WHERE is_template = 0 AND responsible_contact_id IS NULL "
        "ORDER BY date DESC, id DESC;"
    ).fetchall()

    conn.close()

    return render_template(
        "admin/offers_settings.html",
        auto_offer_numbering=auto_offer_numbering,
        allow_duplicate_names=allow_duplicate_names,
        enable_product_discount=enable_product_discount,
        current_language=current_language,
        default_vat_percent=default_vat_percent,
        default_validity_days=default_validity_days,
        default_country=default_country,
        countries=get_country_list(),
        presets_by_cat=presets_by_cat,
        mandatory_fields=mandatory_fields,
        offer_responsible_required=offer_responsible_required,
        offers_without_responsible=offers_without_responsible,
        responsible_choices=contact_service.offer_responsible_choices(
            recent_first=True),
        email_offer_subject=email_offer_subject,
        email_offer_body=email_offer_body,
        timestamp=int(time.time()),
        theme=current_theme,
    )
