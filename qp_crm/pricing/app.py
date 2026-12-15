from flask import Blueprint, Flask, render_template, request, redirect, url_for, send_from_directory, send_file, session, jsonify
import requests
import sqlite3
import os
import re
import csv
import io
import zipfile
from PIL import Image
from datetime import date

import markdown

from qp_crm.shared.config import BASE_DIR, APP_DATA_DIR, DATABASE, IMAGE_DIR, STATIC_DIR
from qp_crm.shared.db import get_db
from qp_crm.shared.auth import check_password
from qp_crm.shared.web import (
    get_date_format,
    get_theme,
    require_module,
    register_product_image,
    save_product_image,
    download_image_from_url,
)

from qp_crm.shared.utils import format_amount, format_date, get_nbs_rate
from qp_crm.shared.auth import get_api_key, revoke_api_key
from qp_crm.services.pricing_service import apply_rounding

# ---------------------------------------------------------------------------
# Phase 2 stage 1: pricing is a Blueprint on the single QP-CRM app.
#
# The Flask(...) instance, secret key and SESSION_COOKIE_NAME moved to
# main.py (one session/secret/cookie for the whole stack; PRICING_SECRET_KEY
# and the pricing_session cookie are no longer read). Routes keep the same
# URLs via the blueprint's /pricing prefix in main.py; endpoints are
# namespaced (pricing.list_products, ...) in Python and templates, and
# templates live under pricing/templates/pricing/.
#
# Session flag renamed with the consolidation: the shared cookie would
# otherwise let a pricing login unlock other modules that still read the
# plain 'authenticated' flag (offer). rent/admin already used their own
# flags before the merge.
# ---------------------------------------------------------------------------

bp = Blueprint("pricing", __name__, template_folder="templates")

# Per-user app access gate (post-Phase-3 request): staff reach pricing
# only if the admin granted the 'pricing' module (Admin -> Users); admins
# open every app.
bp.before_request(require_module("pricing"))


def init_db():
    """Thin wrapper -- the DDL lives in shared/schema.py (single source)."""
    from qp_crm.shared.schema import create_pricing_tables

    conn = get_db()
    cur = conn.cursor()
    create_pricing_tables(cur)
    conn.commit()
    conn.close()


def migrate_schema():
    """Thin wrapper -- the idempotent ALTERs live in shared/schema.py."""
    from qp_crm.shared.schema import migrate_pricing

    conn = get_db()
    cur = conn.cursor()
    migrate_pricing(cur)
    conn.commit()
    conn.close()


import requests

# /product-image route: shared implementation (also on offer and sale)
register_product_image(bp)



@bp.context_processor
def inject_helpers():
    # Catalog item types (proizvod/usluga/softver/deo/dodatna_oprema) drive
    # the product form select, the list filter and the badge labels.
    from qp_crm.shared.schema import (
        ITEM_TYPES, ITEM_TYPE_LABELS,
        PRODUCT_STATUS_LABELS, PRODUCT_STATUSES,
        PRODUCT_STATUS_TEMP, PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_INACTIVE,
    )
    from qp_crm.services import product_catalog_service as catalog
    return dict(
        format_amount=format_amount,
        theme=get_theme(),
        item_types=ITEM_TYPES,
        item_type_labels=ITEM_TYPE_LABELS,
        product_statuses=PRODUCT_STATUSES,
        product_status_labels=PRODUCT_STATUS_LABELS,
        product_status_temp=PRODUCT_STATUS_TEMP,
        product_status_active=PRODUCT_STATUS_ACTIVE,
        product_status_inactive=PRODUCT_STATUS_INACTIVE,
        status_allowed=catalog.allowed_next_statuses,
        status_successors=catalog.successor_choices,
    )

# ---------- END ----------

# Phase 2 stage 5: route groups live in pricing/routes/; importing them
# registers their @bp.route functions on the blueprint defined above.
from . import routes  # noqa: E402,F401

# Standalone dev runs now need the full package form:
# `python -m qp_crm.pricing.app`.
if __name__ == "__main__":
    init_db()
    migrate_schema()

    # API auth is per-user keys only (the legacy global key was retired).
    # A leftover global_settings 'api_key' row no longer authenticates;
    # delete it so the dead secret does not linger.
    leftover = get_api_key()
    if leftover:
        revoke_api_key()
        print("  🔑 Removed retired global api_key row from global_settings "
              "(per-user keys on /admin/api_keys are the only API auth now).\n")

    app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="/static")
    app.register_blueprint(bp, url_prefix="/pricing")
    app.secret_key = os.environ.get("PRICING_SECRET_KEY", "crm_pricing_secret_key_change_me")
    app.config['SESSION_COOKIE_NAME'] = 'pricing_session'
    app.run(host="0.0.0.0", port=5000, debug=True)
