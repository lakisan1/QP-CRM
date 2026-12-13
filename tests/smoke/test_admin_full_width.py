"""Admin pages use the same full-width content area as the sub-apps
(user request 2026-12-13): no artificial 900-1400px container columns."""
from conftest import login_client

from qp_crm.main import app


def test_admin_pages_are_full_width():
    client = login_client(app.test_client(), "admin")
    for path in ("/admin/", "/admin/users", "/admin/audit"):
        response = client.get(path)
        assert response.status_code == 200, path
        html = response.get_data(as_text=True)
        assert 'class="container" style="max-width' not in html, path
