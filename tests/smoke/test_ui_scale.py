"""Per-user interface scale (user request 2026-12-10).

Contract:
1. /settings/ has a slider that works like browser Ctrl+ zoom.
2. A logged-in user's value is stored in users.ui_scale (the account), so it
   survives logout and is applied on every page of the stack.
3. Anonymous visitors get a cookie fallback (the login page honors it).
4. 100% injects NOTHING -- the default pages stay byte-identical.
"""
import pytest

from conftest import login_client

from qp_crm.main import app
from qp_crm.shared.db import get_db


def _csrf(client):
    client.get("/settings/")
    with client.session_transaction() as session:
        return session.get("_csrf_token")


def _user_row(username):
    conn = get_db()
    try:
        return conn.execute("SELECT id, ui_scale FROM users WHERE username = ?;",
                            (username,)).fetchone()
    finally:
        conn.close()


def test_default_is_100_percent_and_injects_nothing():
    client = app.test_client()
    html = client.get("/settings/").data.decode()
    assert 'id="ui-scale"' not in html
    assert "100%" in html          # the control shows the current value
    assert "ui-scale-btn" in html  # minus / plus, no slider
    assert 'type="range"' not in html


def test_anonymous_scale_is_kept_in_a_cookie():
    client = app.test_client()
    token = _csrf(client)
    response = client.post("/settings/", data={"_csrf_token": token,
                                               "ui_scale": "150"})
    assert response.status_code == 302
    assert client.get_cookie("ui_scale").value == "1.5"
    html = client.get("/settings/").data.decode()
    assert "html { zoom: 1.5; }" in html


def test_logged_in_scale_is_saved_on_the_account():
    client = login_client(app.test_client(), "pricing")
    token = _csrf(client)
    response = client.post("/settings/", data={"_csrf_token": token,
                                               "ui_scale": "125"})
    assert response.status_code == 302
    row = _user_row("pricing")
    assert abs(float(row["ui_scale"]) - 1.25) < 1e-6
    # applied on a completely different module page
    html = client.get("/pricing/products").data.decode()
    assert "html { zoom: 1.25; }" in html
    # the +/- control shows the saved value and its next step is 150
    settings_html = client.get("/settings/").data.decode()
    assert "125%" in settings_html
    assert 'name="ui_scale" value="150"' in settings_html


def test_reset_back_to_100_percent_removes_the_zoom():
    client = login_client(app.test_client(), "pricing")
    token = _csrf(client)
    client.post("/settings/", data={"_csrf_token": token, "ui_scale": "125"})
    token = _csrf(client)
    response = client.post("/settings/", data={"_csrf_token": token,
                                               "ui_scale": "100"})
    assert response.status_code == 302
    assert float(_user_row("pricing")["ui_scale"]) == 1.0
    html = client.get("/pricing/products").data.decode()
    assert 'id="ui-scale"' not in html


@pytest.mark.parametrize("posted,expected", [
    ("50", 0.75),      # below range -> clamped
    ("999", 2.0),      # above range -> clamped
    ("150", 1.5),      # percentage input
])
def test_scale_is_clamped(posted, expected):
    client = login_client(app.test_client(), "pricing")
    token = _csrf(client)
    client.post("/settings/", data={"_csrf_token": token, "ui_scale": posted})
    assert abs(float(_user_row("pricing")["ui_scale"]) - expected) < 1e-6
    # leave the account at 100% for the rest of the suite
    token = _csrf(client)
    client.post("/settings/", data={"_csrf_token": token, "ui_scale": "100"})
