"""Offer form: the editable customer data is a collapsible under step 1
(user request 2026-12-13). The directory picker stays the first thing; the
snapshot fields only open on demand and still submit with the header form
(they live outside it, hence the form= attribute)."""
from conftest import login_client

from qp_crm.main import app


def test_customer_data_is_a_collapsible_under_step_one():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers/new").get_data(as_text=True)

    assert html.count('id="musterija-rest"') == 1
    assert '<details class="musterija-details">' in html
    assert 'class="musterija-summary"' in html
    assert 'id="ms-name"' in html
    # it sits ABOVE the offer info section, right under step 1
    assert html.index('class="musterija-summary"') < html.index("2. Informacije o ponudi")
    # the old inline heading in column 1 is gone
    assert "<h2 style=\"margin-top:20px;\">Musterija</h2>" not in html


def test_moved_customer_fields_still_submit_with_the_header_form():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers/new").get_data(as_text=True)
    assert 'id="offer-header-form"' in html
    for name in ("client_name", "client_address", "client_email",
                 "client_phone", "client_pib", "client_mb"):
        assert f'form="offer-header-form"' in html
        assert f'name="{name}"' in html
    # country + site picker are associated too
    assert 'name="country"' in html and 'name="picked_site_ref"' in html


def test_customer_edit_pill_sits_above_the_customer_information():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers/new").get_data(as_text=True)
    summary = html[html.index('class="musterija-summary"'):]
    summary = summary[:summary.index("</summary>")]
    assert 'class="ms-edit"' in summary and 'class="ms-main"' in summary
    assert summary.index('class="ms-edit"') < summary.index('class="ms-main"')


def test_new_customer_shortcut_is_small_blue_and_asks_for_confirmation():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers/new").get_data(as_text=True)
    assert 'class="btn btn-primary btn-sm" id="btn-new-musterija"' in html
    assert "Da li ste sigurni da želite da dodate novu musteriju?" in html
    # the button sits below the directory picker, aligned left
    assert html.index('id="contact-select"') < html.index('id="btn-new-musterija"')
