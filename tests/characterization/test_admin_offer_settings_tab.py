"""Admin -> General / Offer Settings split + stacked branding layout.

Pins the UI split requested 2026-12-16:

* the main admin tab is labeled "General" (was "Dashboard");
* offer-only settings (VAT, validity, country, duplicate numbers, product
  discount, mandatory fields, email, text presets) live on
  /admin/offers_settings, not on /admin/;
* the Company Branding card stacks footer/favicon BELOW the navbar logo;
* saving the email form no longer silently resets the offer checkboxes
  (they are absent from that form, so only the "offers" section may write
  them).
"""

from conftest import csrf_token_for
from qp_crm.shared.auth import get_db


OFFER_KEYS = (
    "auto_offer_numbering",
    "allow_duplicate_names",
    "enable_product_discount",
    "req_client_email",
    "default_country",
    "email_offer_subject",
)


def _snapshot():
    conn = get_db()
    rows = {}
    for key in OFFER_KEYS:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = ?;", (key,)
        ).fetchone()
        rows[key] = row["value"] if row else None
    conn.close()
    return rows


def _restore(snapshot):
    conn = get_db()
    for key, value in snapshot.items():
        if value is None:
            conn.execute("DELETE FROM global_settings WHERE key = ?;", (key,))
        else:
            conn.execute(
                "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
                (key, value),
            )
    conn.commit()
    conn.close()


def test_offer_settings_page_holds_offer_fields(admin_client):
    page = admin_client.get("/admin/offers_settings")
    assert page.status_code == 200
    html = page.data.decode()
    for label in (
        "Default VAT % (PDV)",
        "Default Offer Validity (Days)",
        "Default Country",
        "Allow Duplicate Offer Numbers",
        "Offer Naming",
        "Enable Automatic Offer Numbering",
        "Enable Discount per Product",
        "Mandatory Fields in",
        "Email Configuration",
        "Text Presets",
    ):
        assert label in html, label
    assert 'name="settings_section" value="offer_naming"' in html
    assert "Important: switching this option" in html
    assert "does NOT reset the yearly counter" in html
    assert "Podrazumevana država" not in html


def test_general_page_keeps_only_general_fields(admin_client):
    html = admin_client.get("/admin/").data.decode()
    assert "Global Settings" in html
    # main tab renamed and offer tab added
    assert ">General</a>" in html
    assert ">Dashboard</a>" not in html
    assert "/admin/offers_settings" in html
    # offer-only panels moved away
    for moved in (
        "Default VAT % (PDV)",
        "Default Offer Validity (Days)",
        "Allow Duplicate Offer Numbers",
        "Enable Discount per Product",
        "Mandatory Fields in",
        "Email Configuration",
        "Text Presets",
    ):
        assert moved not in html, moved
    # branding is stacked: logo, then footer, then favicon
    assert html.index("Navbar & UI Logo") < html.index("PDF Footer Image") < html.index(
        "App Favicon (PNG)"
    )


def test_offer_settings_tab_is_in_shared_nav(admin_client):
    for path in ("/admin/", "/admin/users", "/admin/offers_settings"):
        html = admin_client.get(path).data.decode()
        assert 'href="/admin/offers_settings"' in html, path
        assert ">Offer Settings</a>" in html, path


def test_naming_and_offer_settings_survive_email_save(admin_client):
    snapshot = _snapshot()
    try:
        token = csrf_token_for(admin_client)
        resp = admin_client.post(
            "/admin/update_settings",
            data={
                "_csrf_token": token,
                "settings_section": "offers",
                "redirect_to": "/admin/offers_settings",
                "enable_product_discount": "true",
                "req_client_email": "true",
                "default_vat_percent": "20",
                "default_validity_days": "10",
                "default_country": "Srbija",
                "current_admin_password": "Admin1",
            },
        )
        assert resp.status_code == 302

        token = csrf_token_for(admin_client)
        resp = admin_client.post(
            "/admin/update_settings",
            data={
                "_csrf_token": token,
                "settings_section": "offer_naming",
                "redirect_to": "/admin/offers_settings",
                "allow_duplicate_names": "true",
                "current_admin_password": "Admin1",
            },
        )
        assert resp.status_code == 302

        conn = get_db()
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'allow_duplicate_names';"
        ).fetchone()["value"] == "true"
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'enable_product_discount';"
        ).fetchone()["value"] == "true"
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'req_client_email';"
        ).fetchone()["value"] == "true"
        conn.close()

        # Re-saving the Offer Defaults card (which no longer carries the
        # duplicate-number checkbox) must leave Offer Naming alone.
        token = csrf_token_for(admin_client)
        resp = admin_client.post(
            "/admin/update_settings",
            data={
                "_csrf_token": token,
                "settings_section": "offers",
                "enable_product_discount": "true",
                "req_client_email": "true",
                "current_admin_password": "Admin1",
            },
        )
        assert resp.status_code == 302

        conn = get_db()
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'allow_duplicate_names';"
        ).fetchone()["value"] == "true"
        conn.close()

        # Saving the email form carries no checkboxes -- it must leave the
        # offers and naming sections untouched.
        token = csrf_token_for(admin_client)
        resp = admin_client.post(
            "/admin/update_settings",
            data={
                "_csrf_token": token,
                "settings_section": "email",
                "redirect_to": "/admin/offers_settings",
                "email_offer_subject": "Email subject from test",
                "current_admin_password": "Admin1",
            },
        )
        assert resp.status_code == 302

        conn = get_db()
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'allow_duplicate_names';"
        ).fetchone()["value"] == "true"
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'enable_product_discount';"
        ).fetchone()["value"] == "true"
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'req_client_email';"
        ).fetchone()["value"] == "true"
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'email_offer_subject';"
        ).fetchone()["value"] == "Email subject from test"
        conn.close()

        # Unchecking only the naming box turns off duplicate numbers without
        # touching the product-discount flag.
        token = csrf_token_for(admin_client)
        resp = admin_client.post(
            "/admin/update_settings",
            data={
                "_csrf_token": token,
                "settings_section": "offer_naming",
                "current_admin_password": "Admin1",
            },
        )
        assert resp.status_code == 302
        conn = get_db()
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'allow_duplicate_names';"
        ).fetchone()["value"] == "false"
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'enable_product_discount';"
        ).fetchone()["value"] == "true"
        conn.close()
    finally:
        _restore(snapshot)


def test_automatic_numbering_forces_duplicates_off(admin_client):
    snapshot = _snapshot()
    try:
        token = csrf_token_for(admin_client)
        resp = admin_client.post(
            "/admin/update_settings",
            data={
                "_csrf_token": token,
                "settings_section": "offer_naming",
                "auto_offer_numbering": "true",
                "allow_duplicate_names": "true",
                "current_admin_password": "Admin1",
            },
        )
        assert resp.status_code == 302

        conn = get_db()
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'auto_offer_numbering';"
        ).fetchone()["value"] == "true"
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'allow_duplicate_names';"
        ).fetchone()["value"] == "false"
        conn.close()

        # Turning automatic numbering off allows the duplicate option again.
        token = csrf_token_for(admin_client)
        resp = admin_client.post(
            "/admin/update_settings",
            data={
                "_csrf_token": token,
                "settings_section": "offer_naming",
                "allow_duplicate_names": "true",
                "current_admin_password": "Admin1",
            },
        )
        assert resp.status_code == 302

        conn = get_db()
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'auto_offer_numbering';"
        ).fetchone()["value"] == "false"
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key = 'allow_duplicate_names';"
        ).fetchone()["value"] == "true"
        conn.close()
    finally:
        _restore(snapshot)
