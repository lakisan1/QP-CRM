"""Admin settings routes: branding uploads and global settings.

The legacy /admin/update_passwords route (per-app password form on the
dashboard) was REMOVED: it duplicated Admin -> Users (password changes
live exclusively in the user save form's optional 'New password' field,
backed by admin_reset_user_password) and predated the unified users
table.
"""

from flask import request, redirect, url_for, flash, session
import os
import math

from qp_crm.shared.config import STATIC_DIR, APP_ASSETS_DIR
from qp_crm.shared.auth import confirm_current_password
from qp_crm.shared.web import MANDATORY_FIELD_KEYS, RENT_DEFAULT_KEYS

from ..app import bp, get_db


@bp.route("/upload_logo", methods=["POST"])
def upload_logo():
    current_admin_pass = request.form.get("current_admin_password")
    
    if not confirm_current_password(session.get("user_id"), current_admin_pass):
        flash("Invalid current Admin password.", "error")
        return redirect(url_for("admin.index"))
        
    f = request.files.get("logo_file")
    if f and f.filename:
        # Save to static/img/logo_company.jpg (OVERWRITE)
        # Verify extension
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in ['.jpg', '.jpeg', '.png']:
            flash("Logo must be JPG or PNG.", "error")
            return redirect(url_for("admin.index"))
            
        target_dir = os.path.join(STATIC_DIR, "img")
        os.makedirs(target_dir, exist_ok=True)
        target_path = os.path.join(target_dir, "logo_company.jpg")
        
        try:
            # If PNG, convert to JPG to match the .jpg filename (G34)
            if ext == '.png':
                from PIL import Image
                img = Image.open(f.stream).convert("RGB")
                img.save(target_path, "JPEG")
            else:
                # Save to static/img/logo_company.jpg
                f.save(target_path)
            
            # ALSO Save to app_assets/logo_company.jpg (which PDF template uses)
            asset_path = os.path.join(APP_ASSETS_DIR, "logo_company.jpg")
            import shutil
            shutil.copy2(target_path, asset_path)
            
            flash("Logo updated successfully.", "success")
        except Exception as e:
            flash(f"Error saving logo: {e}", "error")
    else:
        flash("No file selected.", "error")

    return redirect(url_for("admin.index"))

@bp.route("/upload_footer", methods=["POST"])
def upload_footer():
    current_admin_pass = request.form.get("current_admin_password")
    
    if not confirm_current_password(session.get("user_id"), current_admin_pass):
        flash("Invalid current Admin password.", "error")
        return redirect(url_for("admin.index"))
        
    f = request.files.get("footer_file")
    if f and f.filename:
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in ['.jpg', '.jpeg', '.png']:
            flash("Footer image must be JPG or PNG.", "error")
            return redirect(url_for("admin.index"))
            
        target_path = os.path.join(APP_ASSETS_DIR, "pdf_footer_image.png")
        
        try:
            f.save(target_path)
            flash("Footer image updated successfully.", "success")
        except Exception as e:
            flash(f"Error saving footer image: {e}", "error")
    else:
        flash("No file selected.", "error")

    return redirect(url_for("admin.index"))

@bp.route("/upload_favicon", methods=["POST"])
def upload_favicon():
    current_admin_pass = request.form.get("current_admin_password")
    
    if not confirm_current_password(session.get("user_id"), current_admin_pass):
        flash("Invalid current Admin password.", "error")
        return redirect(url_for("admin.index"))
        
    f = request.files.get("favicon_file")
    if f and f.filename:
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in ['.png']:
            flash("Favicon must be PNG.", "error")
            return redirect(url_for("admin.index"))
            
        target_path = os.path.join(APP_ASSETS_DIR, "favicon.png")
        
        try:
            f.save(target_path)
            flash("Favicon updated successfully.", "success")
        except Exception as e:
            flash(f"Error saving favicon: {e}", "error")
    else:
        flash("No file selected.", "error")

    return redirect(url_for("admin.index"))

@bp.route("/update_settings", methods=["POST"])
def update_settings():
    current_admin_pass = request.form.get("current_admin_password")
    
    if not confirm_current_password(session.get("user_id"), current_admin_pass):
        flash("Invalid current Admin password.", "error")
        return redirect(url_for("admin.index"))
        
    date_fmt = request.form.get("date_format")
    theme = request.form.get("theme")
    section = request.form.get("settings_section")
    
    conn = get_db()
    cur = conn.cursor()
    
    if date_fmt:
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('date_format', ?);", (date_fmt,))
    
    # Theme is NOT stored in global_settings anymore: it is a per-browser
    # cookie (single store -- shared/web.get_theme). The dashboard Theme
    # select below sets the same cookie /settings sets.
        
    # Offer checkboxes live on the Offer Settings page. Each card posts its
    # own section marker; saving one form (or email/rent settings) must not
    # silently turn these flags off just because their checkboxes were not
    # submitted.
    if section == "offers":
        enable_prod_disc = request.form.get("enable_product_discount")
        enable_prod_disc_val = "true" if enable_prod_disc == "true" else "false"
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('enable_product_discount', ?);", (enable_prod_disc_val,))

        # Mandatory fields
        for field in MANDATORY_FIELD_KEYS:
            val = "true" if request.form.get(field) == "true" else "false"
            cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);", (field, val))
    elif section == "offer_naming":
        auto_val = "true" if request.form.get("auto_offer_numbering") == "true" else "false"
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('auto_offer_numbering', ?);", (auto_val,))

        # Duplicate numbers are mutually exclusive with automatic numbering.
        if auto_val == "true":
            allow_dup_val = "false"
        else:
            allow_dup = request.form.get("allow_duplicate_names")
            allow_dup_val = "true" if allow_dup == "true" else "false"
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('allow_duplicate_names', ?);", (allow_dup_val,))

    lang = request.form.get("language")
    if lang:
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('language', ?);", (lang,))

    vat = request.form.get("default_vat_percent")
    if vat:
        try:
            vat_number = float(vat)
        except ValueError:
            vat_number = None
        if vat_number is None or not math.isfinite(vat_number) or not 0 <= vat_number <= 100:
            flash("Default VAT must be between 0 and 100.", "error")
        else:
            cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('default_vat_percent', ?);", (vat,))

    validity = request.form.get("default_validity_days")
    if validity:
        try:
            validity_number = int(validity)
        except ValueError:
            validity_number = None
        if validity_number is None or not 1 <= validity_number <= 999:
            flash("Default offer validity must be an integer between 1 and 999.", "error")
        else:
            cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('default_validity_days', ?);", (validity,))
        
    country = request.form.get("default_country")
    if country:
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('default_country', ?);", (country,))
        
    email_subject = request.form.get("email_offer_subject")
    if email_subject:
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('email_offer_subject', ?);", (email_subject,))

    email_body = request.form.get("email_offer_body")
    # Body can be empty, but let's save it anyway if present in form (even if empty string)
    if email_body is not None:
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('email_offer_body', ?);", (email_body,))

    items_per_page = request.form.get("default_items_per_page")
    if items_per_page:
        try:
            page_size = int(items_per_page)
        except ValueError:
            page_size = None
        if page_size is None or not 1 <= page_size <= 500:
            flash("Default items per page must be an integer between 1 and 500.", "error")
        else:
            cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('default_items_per_page', ?);", (str(page_size),))

    # Rent module defaults
    rent_num_keys = list(RENT_DEFAULT_KEYS)
    for key in rent_num_keys:
        val = request.form.get(key)
        if val is not None and val.strip() != '':
            cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);", (key, val.strip()))

    # Rent email preset
    rent_email_preset_val = request.form.get("rent_email_preset")
    if rent_email_preset_val is not None:
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('rent_email_preset', ?);", (rent_email_preset_val,))

    # Rent email subject
    rent_email_subject_val = request.form.get("rent_email_subject")
    if rent_email_subject_val is not None:
        cur.execute("INSERT OR REPLACE INTO global_settings (key, value) VALUES ('rent_email_subject', ?);", (rent_email_subject_val,))

    conn.commit()
    conn.close()
    
    flash("Settings updated.", "success")
    redirect_to = request.form.get("redirect_to")
    resp = redirect(redirect_to) if redirect_to else redirect(url_for("admin.index"))
    if theme:
        # Same cookie contract as /settings (settings/app.py): 1-year,
        # path=/, httponly, Lax. secure mirrors SETTINGS_SECURE_COOKIES.
        resp.set_cookie(
            "theme", theme,
            max_age=60 * 60 * 24 * 365, path="/",
            httponly=True, samesite="Lax",
            secure=os.environ.get("SETTINGS_SECURE_COOKIES", "0") == "1",
        )
    return resp

# ─────────────────────────────────────────────────────────────────────────────
# API Key Management
# ─────────────────────────────────────────────────────────────────────────────
# The legacy global-key routes (/admin/api_key/generate, /admin/api_key/revoke)
# were REMOVED 2026-09-16 together with the key itself: /api/v1 authenticates
# ONLY by per-user keys issued on /admin/api_keys. global_settings no longer
# keeps an 'api_key' row.
