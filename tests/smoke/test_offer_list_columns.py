"""Offers list column budget (user request 2026-12-13, desktop).

The number/name and country columns were taking too much room while the
customer name was squeezed. Number/name and country are now narrow, the
customer name takes the rest, and the country header lost its "(Country)".
"""
from conftest import login_client

from qp_crm.main import app


def test_offers_list_narrow_number_and_country_columns():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers?view=offers").get_data(as_text=True)
    assert "Država (Country)" not in html
    assert 'style="width: 150px;">Broj / ime ponude' in html
    assert 'style="width: 90px;">Država' in html
    # customer name column has no width -> it absorbs the remaining space
    assert '<th scope="col">Naziv musterije</th>' in html
    # PDF download buttons show the same preparation spinner as the form
    assert 'id="pdf-loading"' in html
