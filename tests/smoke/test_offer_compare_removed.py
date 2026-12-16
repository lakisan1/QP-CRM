"""The Offer -> "Uporedi ponude" tool was removed on user request
(2026-12-16): it was pure client-side JS with no DB state, so the route,
template, nav link and translation are gone."""
from conftest import login_client

from qp_crm.main import app


def test_compare_offers_route_and_nav_are_gone():
    client = login_client(app.test_client(), "admin")
    assert client.get("/offer/compare").status_code == 404

    html = client.get("/offer/offers").get_data(as_text=True)
    assert "Compare Offers" not in html
    assert "Uporedi ponude" not in html
    assert "/offer/compare" not in html
