"""Offer form phase A (user request 2026-12-13): section checklist, customer
card, sticky save bar, saved tick, no explanatory hints."""
from conftest import login_client

from qp_crm.main import app
from qp_crm.shared.db import get_db


def _make_offer(name="FAZA A Kupac DOO"):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("""INSERT INTO offers (offer_number, date, client_name,
                       client_pib, client_mb, client_address, client_email,
                       country, currency, exchange_rate, payment_terms,
                       delivery_terms, validity_days, vat_percent)
                       VALUES ('FAZA-A', '2026-12-13', ?, '100892360',
                               '06369588', 'Ulica 1', 'a@b.rs', 'Srbija',
                               'EUR', 1.0, 'Avans', '5 dana', 10, 20.0)""",
                    (name,))
        offer_id = cur.lastrowid
        cur.execute("""INSERT INTO offer_items (offer_id, item_name,
                       item_description, quantity, unit_price, line_net, line_order)
                       VALUES (?, 'Stavka', 'Opis', 1.0, 100.0, 100.0, 1)""",
                    (offer_id,))
        conn.commit()
        return offer_id
    finally:
        conn.close()


def test_new_offer_page_has_checklist_card_and_save_bar():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers/new").get_data(as_text=True)
    assert 'class="musterija-summary"' in html
    assert 'id="ms-name"' in html
    # creation happens in the "2. Informacije o ponudi" card now
    assert "Kreiraj ponudu" in html
    assert 'id="btn-create-offer"' in html
    assert "Sačuvaj ponudu" not in html
    assert "Sacuvaj podatke" not in html
    # no explanatory hint paragraphs any more
    assert "musterija-hint" not in html
    assert "site-hint" not in html


def test_edit_page_card_steps_and_saved_tick():
    client = login_client(app.test_client(), "admin")
    offer_id = _make_offer()
    html = client.get(f"/offer/offers/{offer_id}/edit?saved=1").get_data(as_text=True)
    assert "FAZA A Kupac DOO" in html          # customer card prefilled
    assert 'data-saved="1"' in html            # saved tick armed
    # all actions live in the footer: Print Cenovnik, Print PDF (+ caret)
    # and the "Print and send" sub-option inside the PDF menu
    assert 'id="btn-print-no-totals"' in html
    assert 'id="btn-print-more"' in html
    pdf_idx = html.index('id="btn-print-pdf"')
    menu_idx = html.index('id="print-menu-items"')
    send_idx = html.index('id="btn-print-send"')
    assert pdf_idx < menu_idx < send_idx


def test_offer_info_is_its_own_card_like_step_one():
    client = login_client(app.test_client(), "admin")
    html = client.get("/offer/offers/new").get_data(as_text=True)
    assert '<div class="card" id="section-info">' in html
    # the fields still submit with the header form (they live outside it)
    assert 'name="offer_number"' in html
    assert 'form="offer-header-form"' in html
    # and the card sits between step 1 and the main form card
    assert html.index('id="musterija-card"') < html.index('id="section-info"')
    assert html.index('id="section-info"') < html.index('id="offer-main-card"')
    # the form grid now holds only the payment/delivery columns
    assert 'class="offer-two-col" id="offer-grid"' in html
    assert 'class="grid-3-col" id="offer-grid"' not in html


def test_template_toggle_lives_in_the_footer_on_existing_offers():
    """Sačuvaj kao šablon moved out of the info card: it now sits in the
    sticky print footer of an existing offer (and still posts with the
    header form). A brand-new offer has no footer yet."""
    import re

    client = login_client(app.test_client(), "admin")
    new_html = client.get("/offer/offers/new").get_data(as_text=True)
    assert not re.search(r'<input[^>]*name="is_template"', new_html)

    offer_id = _make_offer()
    edit_html = client.get(f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
    assert edit_html.index('class="offer-save-bar"') < edit_html.index(
        'name="is_template"')
    checkbox = re.search(
        r'<input[^>]*name="is_template"[^>]*>', edit_html, re.S).group(0)
    assert 'form="offer-header-form"' in checkbox


def test_rare_discounts_are_visible_but_secondary():
    import re
    client = login_client(app.test_client(), "admin")
    new_html = client.get("/offer/offers/new").get_data(as_text=True)
    assert 'class="extra-discounts"' in new_html
    assert "Dodatni popusti" in new_html
    assert 'name="special_discount_percent"' in new_html
    assert 'name="third_discount_percent"' in new_html
    # collapsed by default on a new offer
    assert not re.search(r'class="extra-discounts"\s+open', new_html)

    offer_id = _make_offer()
    conn = get_db()
    try:
        conn.execute("""UPDATE offers SET special_discount_percent = 0.05,
                        third_discount_percent = 0.02 WHERE id = ?""", (offer_id,))
        conn.commit()
    finally:
        conn.close()
    html = client.get(f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
    # open (and summarised) when a rare discount is actually applied
    assert re.search(r'class="extra-discounts"\s+open', html)
    assert "Specijalni 5.0%" in html or "Specijalni 5%" in html
    assert "Treći 2.0%" in html or "Treći 2%" in html


def test_progressive_unlock_hooks_are_present():
    client = login_client(app.test_client(), "admin")
    new_html = client.get("/offer/offers/new").get_data(as_text=True)
    # new offer: the gate can lock step 2 and disable the create button
    assert 'data-existing-offer="0"' in new_html
    assert 'id="btn-create-offer"' in new_html
    assert 'id="section-info"' in new_html

    offer_id = _make_offer()
    edit_html = client.get(f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
    # existing offer: everything is unlocked from the start and there is no
    # create button (auto-save takes over); the footer bar holds the prints
    assert 'data-existing-offer="1"' in edit_html
    assert "Kreiraj ponudu" not in edit_html
    assert 'class="offer-save-bar"' in edit_html


def test_totals_card_endpoint_for_live_refresh():
    client = login_client(app.test_client(), "admin")
    offer_id = _make_offer()
    resp = client.get(f"/offer/offers/{offer_id}/totals-card")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "ZA UPLATU" in body
    assert "data-total-gross" in body
    page = client.get(f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
    assert f'data-totals-url="/offer/offers/{offer_id}/totals-card"' in page


def test_pdf_loading_overlay_is_present():
    client = login_client(app.test_client(), "admin")
    offer_id = _make_offer()
    html = client.get(f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
    assert 'id="pdf-loading"' in html
    assert "Priprema PDF-a" in html
