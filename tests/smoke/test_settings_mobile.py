"""Shared mobile setup (user reports 2026-12-13).

Every app page now gets the SAME viewport meta (injected once per HTML
response) and uses main.css + the system font stack. The settings page used
to carry its own viewport and Inter webfont, which made it render bigger on a
phone and the shared header behave differently; it also had a narrow 600px
column. These tests pin the shared setup.
"""
from conftest import login_client

from qp_crm.main import app


def test_settings_uses_the_shared_css_and_viewport():
    client = app.test_client()
    response = client.get("/settings/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "css/main.css" in html
    assert 'name="viewport"' in html
    assert "fonts.googleapis.com" not in html
    assert "max-width: 600px" not in html


def test_logout_asks_for_confirmation():
    """An accidental click must not log the user out (request 2026-12-13)."""
    client = app.test_client()
    html = client.get("/settings/").get_data(as_text=True)
    assert "Da li ste sigurni da se želite odjaviti?" in html
    assert "onclick=\"return confirm(" in html


def test_viewport_is_injected_exactly_once_on_app_pages():
    client = login_client(app.test_client(), "admin")
    for path in ("/sale/pricelist", "/settings/", "/warehouse/worker/in/new",
                 "/pricing/products"):
        html = client.get(path).get_data(as_text=True)
        assert html.count('name="viewport"') == 1, path


def test_login_viewport_is_not_duplicated():
    html = app.test_client().get("/login").get_data(as_text=True)
    assert html.count('name="viewport"') == 1


def test_sticky_header_script_is_injected_app_wide():
    client = login_client(app.test_client(), "admin")
    for path in ("/pricing/products", "/settings/", "/warehouse/worker/in/new"):
        html = client.get(path).get_data(as_text=True)
        assert "sticky-header.js" in html, path
