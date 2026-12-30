"""Offer form: the editable customer data is a collapsible under step 1
(user request 2026-12-13). The directory picker stays the first thing; the
snapshot fields only open on demand and still submit with the header form
(they live outside it, hence the form= attribute)."""
from conftest import login_client

from qp_crm.main import app
from qp_crm.services import contact_service


def test_customer_data_is_a_collapsible_under_step_one():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers/new").get_data(as_text=True)

    assert html.count('id="musterija-rest"') == 1
    assert '<details class="musterija-details">' in html
    assert 'class="musterija-summary"' in html
    assert 'id="ms-name"' in html
    # it sits ABOVE the owner + offer info sections, right under step 1
    assert html.index('class="musterija-summary"') < html.index("2. Zaduženi za ponudu")
    assert html.index("2. Zaduženi za ponudu") < html.index("3. Informacije o ponudi")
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


def test_location_picker_is_outside_the_edit_collapsible_and_loads_initially():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers/new").get_data(as_text=True)

    assert html.count('id="site-picker"') == 1
    assert html.count('id="site-select"') == 1
    assert 'name="picked_site_ref"' in html
    # The location selector sits under the customer picker, NOT inside the
    # collapsed "Izmeni" details where it was easy to miss.
    assert html.index('id="site-picker"') < html.index('class="musterija-details"')
    # Existing/preselected customers also get their locations loaded on open.
    assert "loadSitePickerForContact(cid, readHeaderField('client_address'))" in html
    assert "fillSitePicker(d, d.address)" in html


def test_offer_contact_api_returns_all_locations():
    client = login_client(app.test_client(), "admin")
    ok, contact_id = contact_service.create_contact(
        "Offer Locations Firma", kind="company", roles=("client",))
    assert ok
    ok, _ = contact_service.update_contact(
        contact_id, "Offer Locations Firma", kind="company",
        fields={"billing_address": "Glavna 1", "city": "Beograd"})
    assert ok
    ok, location_id = contact_service.create_contact_location(
        contact_id, "Magacin", address="Magacinska 5", city="Zemun")
    assert ok

    data = client.get(f"/offer/api/contact/{contact_id}").get_json()
    assert len(data["sites"]) == 2
    assert data["sites"][0]["label"] == "Glavna adresa"
    assert data["sites"][0]["address"] == "Glavna 1"
    assert data["sites"][1]["id"] == location_id
    assert data["sites"][1]["label"] == "Magacin"
