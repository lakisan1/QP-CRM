# pyrefly: ignore [missing-import]
from flask import Blueprint
import os
import io
import tempfile
import zipfile

# Directory of the qp_crm package (this file is qp_crm/admin/app.py). Used
# only to seed the System Default PDF template from the filesystem templates
# that moved into the package with the offer module.
PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from qp_crm.shared.config import STATIC_DIR, DATABASE, APP_ASSETS_DIR, IMAGE_DIR
from qp_crm.shared.db import (
    get_db, validate_sqlite_database, wal_safe_snapshot,
)
# set_password is NOT imported: the legacy /admin/update_passwords route is
# gone — password changes live in Admin -> Users (admin_reset_user_password).
from qp_crm.shared.countries import get_country_list
from qp_crm.shared.web import (
    require_role,
    fetch_mandatory_fields,
    fetch_rent_defaults,
    sort_rent_templates,
    MANDATORY_FIELD_KEYS,
    RENT_DEFAULT_KEYS,
    DEFAULT_RENT_EMAIL,
)

# ---------------------------------------------------------------------------
# Phase 2 stage 1: admin is a Blueprint on the single QP-CRM app -- the last
# classic sub-app, whose port removes DispatcherMiddleware entirely.
#
# The Flask(...) instance, secret key and SESSION_COOKIE_NAME moved to
# main.py (one session/secret/cookie; ADMIN_SECRET_KEY and the admin_session
# cookie are no longer read). The admin_authenticated session flag keeps its
# pre-consolidation name -- it was already module-scoped. Routes keep the
# same URLs via the blueprint's /admin prefix in main.py; endpoints are
# namespaced (admin.index, ...) and templates live under
# admin/templates/admin/.
# ---------------------------------------------------------------------------

bp = Blueprint("admin", __name__, template_folder="templates")

def init_presets_table():
    """DDL lives in shared/schema.py (single source)."""
    from qp_crm.shared.schema import create_admin_tables

    conn = get_db()
    cur = conn.cursor()
    create_admin_tables(cur)
    conn.commit()
    conn.close()

def init_pdf_templates_table():
    """DDL lives in shared/schema.py (single source); the System Default
    row is seeded/refreshed from the filesystem templates as before."""
    from qp_crm.shared.schema import create_admin_tables

    conn = get_db()
    cur = conn.cursor()
    create_admin_tables(cur)
    
    # Try to read current filesystem templates
    # (Phase 2: offer templates are namespaced under offer/templates/offer/;
    # they live inside the qp_crm package since the qp_crm/ package move,
    # while pdf.css stays at the repo root's static/ tree -> STATIC_DIR.)
    templates_dir = os.path.join(PACKAGE_DIR, "offer", "templates", "offer")
    css_path = os.path.join(STATIC_DIR, "css", "pdf.css")
    
    header_html, body_html, footer_html, pdf_css = "", "", "", ""
    try:
        with open(os.path.join(templates_dir, "offer_header_inner.html"), "r") as f:
            header_html = f.read()
        with open(os.path.join(templates_dir, "offer_body_inner.html"), "r") as f:
            body_html = f.read()
        with open(os.path.join(templates_dir, "offer_footer_inner.html"), "r") as f:
            footer_html = f.read()
        with open(css_path, "r") as f:
            pdf_css = f.read()
    except Exception as e:
        print(f"Warning: Could not read templates from filesystem: {e}")

    # Initialize or Update 'System Default' (Read-only)
    cur.execute("SELECT id FROM pdf_templates WHERE name = 'System Default';")
    row = cur.fetchone()
    if not row:
        cur.execute("""
            INSERT INTO pdf_templates (name, header_html, body_html, footer_html, css, is_readonly)
            VALUES (?, ?, ?, ?, ?, 1);
        """, ("System Default", header_html, body_html, footer_html, pdf_css))
    else:
        cur.execute("""
            UPDATE pdf_templates 
            SET header_html=?, body_html=?, footer_html=?, css=?
            WHERE name='System Default';
        """, (header_html, body_html, footer_html, pdf_css))

    # Ensure active_pdf_template_id exists
    cur.execute("SELECT key FROM global_settings WHERE key = 'active_pdf_template_id';")
    if not cur.fetchone():
        cur.execute("INSERT INTO global_settings (key, value) VALUES ('active_pdf_template_id', '0');")
        
    conn.commit()
    conn.close()

def init_rounding_rules_table():
    """DDL lives in shared/schema.py (single source); default rules seeded
    as before."""
    from qp_crm.shared.schema import create_admin_tables

    conn = get_db()
    cur = conn.cursor()
    create_admin_tables(cur)
    
    # Seed if empty
    cur.execute("SELECT COUNT(*) as count FROM price_rounding_rules;")
    if cur.fetchone()["count"] == 0:
        # Default price rules from hardcoded logic
        defaults = [
            ('price', 1000, 50, 'UP'),
            ('price', 10000, 100, 'UP'),
            ('price', 30000, 500, 'UP'),
            ('price', 999999999, 1000, 'UP'),
            # Default discount rules (same as price for now)
            ('discount', 1000, 50, 'UP'),
            ('discount', 10000, 100, 'UP'),
            ('discount', 30000, 500, 'UP'),
            ('discount', 999999999, 1000, 'UP')
        ]
        cur.executemany("""
            INSERT INTO price_rounding_rules (target, limit_val, step_val, method)
            VALUES (?, ?, ?, ?);
        """, defaults)
        
    conn.commit()
    conn.close()

def init_users_table():
    """Phase 3: the single users table + legacy password migration.

    DDL lives in shared/schema.py (single source); the seeding of the four
    legacy accounts lives in shared/auth.py. Must run AFTER pricing's
    global_settings exist (admin.init_db is called after pricing_init_db in
    the boot sequence), because the legacy '{app}_password' rows are read
    from there.
    """
    from qp_crm.shared.schema import create_users_table, migrate_users
    from qp_crm.shared.auth import (
        scrub_legacy_password_keys,
        seed_default_user_modules,
        seed_users_from_legacy,
    )

    conn = get_db()
    cur = conn.cursor()
    create_users_table(cur)
    migrate_users(cur)
    seed_users_from_legacy(cur)
    # Per-user app access: materialize the all-modules default exactly once
    # per user (users.modules_set marker), so the admin's later trims are
    # never undone by a reboot.
    seed_default_user_modules(cur)
    # End state 'no plaintext passwords at rest': the legacy '{app}_password'
    # rows are removed on EVERY boot, not only when seeding new accounts, so
    # they cannot survive a restore of a pre-Phase-3 backup either.
    scrub_legacy_password_keys(cur)
    conn.commit()
    conn.close()


def init_db():
    init_presets_table()
    init_pdf_templates_table()
    init_rounding_rules_table()
    init_users_table()

# Role gate (Phase 3 step 4): admin-only. This covers every admin route
# including the sandboxed PDF-template editor (audit C4 surface).
bp.before_request(require_role("admin"))

def generate_full_backup_zip():
    # Create in-memory zip
    memory_file = io.BytesIO()
    with zipfile.ZipFile(memory_file, 'w', zipfile.ZIP_DEFLATED) as zf:
        # 1. Add Database. Copy through the SQLite backup API into a temp
        # file so committed WAL frames are included; zf.write(DATABASE)
        # alone can silently omit the newest transactions.
        if os.path.exists(DATABASE):
            fd, snapshot_path = tempfile.mkstemp(
                prefix="qp-crm-full-", suffix=".db")
            os.close(fd)
            try:
                wal_safe_snapshot(DATABASE, snapshot_path)
                ok, error = validate_sqlite_database(
                    snapshot_path, required_table="products")
                if not ok:
                    raise RuntimeError(
                        f"Database snapshot failed validation: {error}")
                zf.write(snapshot_path, arcname="pricing.db")
            finally:
                try:
                    os.unlink(snapshot_path)
                except OSError:
                    pass
            
        # 2. Add Product Images
        # Walk through IMAGE_DIR and add all files
        if os.path.exists(IMAGE_DIR):
            for root, dirs, files in os.walk(IMAGE_DIR):
                for file in files:
                    abs_path = os.path.join(root, file)
                    # rel_path determines the path inside the zip
                    # We want 'product_images/filename.jpg'
                    rel_path = os.path.relpath(abs_path, os.path.dirname(IMAGE_DIR))
                    zf.write(abs_path, arcname=rel_path)

        # 3. Add App Assets (Logos etc)
        if os.path.exists(APP_ASSETS_DIR):
             for root, dirs, files in os.walk(APP_ASSETS_DIR):
                for file in files:
                    abs_path = os.path.join(root, file)
                    # We want 'app_assets/filename.jpg'
                    rel_path = os.path.relpath(abs_path, os.path.dirname(APP_ASSETS_DIR))
                    zf.write(abs_path, arcname=rel_path)
                    
    memory_file.seek(0)
    return memory_file

# Phase 2 stage 5: route groups live in admin/routes/; importing them
# registers their @bp.route functions on the blueprint defined above.
from . import routes  # noqa: E402,F401
