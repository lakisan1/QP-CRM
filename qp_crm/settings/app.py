import os
import secrets
from flask import (Blueprint, Flask, make_response, redirect, render_template,
                   request, session, url_for)

from qp_crm.shared.config import STATIC_DIR
from qp_crm.shared.utils import _, get_current_language
from qp_crm.shared.web import get_theme

# ---------------------------------------------------------------------------
# Phase 2 stage 1 (pilot): settings is a Blueprint on the single QP-CRM app
# instead of its own Flask instance.
#
# What moved where:
#   * Flask(...) instance, secret key, SESSION_COOKIE_* config -> the single
#     app in main.py (one session/secret/cookie for the whole stack; the
#     per-app SETTINGS_SECRET_KEY env var is no longer read).
#   * app.context_processor -> bp.context_processor (fires for /settings
#     requests only, exactly like the old per-app processor).
#   * @app.route -> @bp.route with the blueprint registered at the same
#     /settings prefix in main.py -- URLs are unchanged.
#   * template "settings.html" is namespaced as "settings/settings.html"
#     because the unified Jinja environment would otherwise resolve the
#     name collision (pricing/ and offer/ ship dead settings.html copies)
#     by blueprint registration order.
# ---------------------------------------------------------------------------

bp = Blueprint("settings", __name__, template_folder="templates")

def _csrf_token():
    """Return (and create if needed) a per-session CSRF token."""
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(16)
    return session["_csrf_token"]

@bp.context_processor
def inject_helpers():
    lang = get_current_language()
    return dict(theme=get_theme(), _=lambda text: _(text, lang), current_lang=lang, csrf_token=_csrf_token())

@bp.route("/", methods=["GET", "POST"])
def settings_index():
    if request.method == "POST":
        # CSRF protection
        if request.form.get("_csrf_token") != session.get("_csrf_token"):
            return "CSRF token mismatch", 400

        # Interface scale (user request 2026-12-10): like browser Ctrl+ but
        # saved per ACCOUNT when the visitor is logged in, with a cookie
        # fallback so the login page honors it too. The form posts a
        # percentage (75..200); clamp_ui_scale normalizes it to 0.75..2.0.
        if "ui_scale" in request.form:
            from qp_crm.shared.auth import clamp_ui_scale, set_ui_scale
            scale = clamp_ui_scale(request.form.get("ui_scale"))
            user_id = session.get("user_id")
            if user_id:
                set_ui_scale(user_id, scale)
            resp = make_response(redirect(url_for("settings.settings_index")))
            resp.set_cookie(
                "ui_scale", f"{scale:g}",
                max_age=60 * 60 * 24 * 365, path="/",
                httponly=True, samesite="Lax",
                secure=os.environ.get("SETTINGS_SECURE_COOKIES", "0") == "1",
            )
            return resp

        # Theme is the one per-browser preference left here. date_format is
        # NOT saved from this page anymore (audit M4): a per-browser cookie
        # split the source of truth with the admin dashboard's
        # global_settings row, so formatting differed per machine. The admin
        # dashboard (Admin -> Default Settings) is the single place to
        # change the company-wide date format.
        theme = request.form.get("theme", "dark")

        # Redirect back to the central landing page (/)
        resp = make_response(redirect("/"))

        # Set theme cookie for 1 year
        max_age_seconds = 60 * 60 * 24 * 365
        resp.set_cookie(
            'theme', theme,
            max_age=max_age_seconds, path='/',
            httponly=True, samesite='Lax',
            secure=os.environ.get("SETTINGS_SECURE_COOKIES", "0") == "1"
        )

        return resp

    current_theme = request.cookies.get('theme', 'dark')

    # The scale shown by the slider: the account value when logged in (the
    # source of truth), otherwise the cookie fallback.
    from qp_crm.shared.auth import UI_SCALE_STEPS, clamp_ui_scale, get_ui_scale
    user_id = session.get("user_id")
    if user_id:
        current_scale = get_ui_scale(user_id)
    else:
        current_scale = clamp_ui_scale(request.cookies.get("ui_scale"))

    current_percent = round(current_scale * 100)
    steps = [round(step * 100) for step in UI_SCALE_STEPS]
    prev_percent = max((step for step in steps if step < current_percent),
                       default=None)
    next_percent = min((step for step in steps if step > current_percent),
                       default=None)

    return render_template(
        "settings/settings.html",
        current_theme=current_theme,
        current_scale=current_scale,
        current_scale_percent=current_percent,
        prev_percent=prev_percent,
        next_percent=next_percent,
    )

if __name__ == "__main__":
    # Standalone dev run (python -m qp_crm.settings.app) -- previously this
    # module's
    # own Flask instance; now the blueprint mounted on a throwaway app with
    # the same URL prefix and port.
    standalone = Flask(__name__, static_folder=STATIC_DIR, static_url_path="/static")
    standalone.register_blueprint(bp, url_prefix="/settings")
    standalone.secret_key = os.environ.get("SETTINGS_SECRET_KEY", secrets.token_hex(32))
    standalone.run(port=5006, debug=True)
