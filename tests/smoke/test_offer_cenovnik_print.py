"""Offer print WITHOUT totals (user request 2026-12-13).

A third print option next to Print and Print & Send: the SAME standard offer
PDF, with ONLY the right-hand SUMA/POPUST/PDV/ZA UPLATU summary box removed.
Header, customer block, items table with photos, payment/delivery/validity
terms, the note and the validity statement all stay exactly as before.
"""
def _offer_with_item(name="Test Mašina"):
    from qp_crm.shared.db import get_db
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("""INSERT INTO offers (offer_number, date, client_name,
                       currency, exchange_rate, vat_percent,
                       payment_terms, delivery_terms, validity_days)
                       VALUES ('PL-TEST', '2026-12-13', 'Test Kupac', 'EUR',
                               1.0, 20.0, 'Avans 50%', '5 dana', 7)""")
        offer_id = cur.lastrowid
        cur.execute("""INSERT INTO offer_items (offer_id, item_name,
                       item_description, quantity, unit_price, line_net, line_order)
                       VALUES (?, ?, 'Opis **markdown**', 1.0, 1000.0, 1000.0, 1)""",
                    (offer_id, name))
        conn.commit()
        return offer_id
    finally:
        conn.close()


def test_cenovnik_template_keeps_everything_but_the_bottom_block():
    from flask import render_template

    from qp_crm.main import app
    from qp_crm.shared.utils import format_amount

    offer = {"id": 1, "offer_number": "PL-1", "date": "2026-12-13",
             "client_name": "Test Kupac", "currency": "EUR",
             "payment_terms": "Avans 50%", "delivery_terms": "5 dana",
             "validity_days": 7, "notes": "Napomena za kupca.",
             "napomena": "Važna napomena za cenovnik.",
             "vat_percent": 0.2, "discount_percent": 0.0,
             "special_discount_percent": 0.0, "third_discount_percent": 0.0}
    items = [{"item_name": "Mašina X", "item_description": "Opis **markdown**",
              "quantity": 1.0, "unit_price": 1000.0, "line_net": 1000.0,
              "item_photo_path": None, "item_photo_uri": None}]
    with app.test_request_context("/"):
        html = render_template(
            "offer/pdf_offer_cenovnik.html",
            offer=offer, items=items, pdf_mode=True, logo_uri=None,
            rig_uri=None, current_language="sr",
            current_date_format="%d.%m.%Y", format_amount=format_amount)

    # the document is titled CENOVNIK (not PONUDA) in this print
    assert "CENOVNIK br. PL-1" in html
    assert "OFFER No." not in html
    # the Napomena content is printed ABOVE the CENOVNIK title, with its label
    assert "Napomena:" in html
    assert "Važna napomena za cenovnik." in html
    assert html.index("Napomena:") < html.index("Važna napomena za cenovnik.")
    assert html.index("Važna napomena za cenovnik.") < html.index("CENOVNIK br.")
    # the customer block is gone (user request 2026-12-13)
    assert "info-table" not in html
    assert "Test Kupac" not in html
    assert "client" not in html
    # the items table stays ...
    assert "Mašina X" in html
    assert "items-table" in html
    # ... and the whole bottom block is gone (user request 2026-12-13):
    # summary box, prices/terms, notes, footer date and validity statement.
    assert "summary-box" not in html
    assert "totals-table" not in html
    assert "SUBTOTAL" not in html and "AMOUNT DUE" not in html
    assert "PAYMENT TERMS" not in html
    assert "Avans 50%" not in html
    assert "5 dana" not in html
    assert "Napomena za kupca." not in html
    assert "no-break-block" not in html
    assert "THE OFFER IS VALID WITHOUT STAMP AND SIGNATURE" not in html


def test_cenovnik_pdf_route_and_button(temp_db):
    from conftest import login_client

    from qp_crm.main import app

    client = login_client(app.test_client(), "admin")
    offer_id = _offer_with_item()
    pdf = client.get(f"/offer/offers/{offer_id}/pdf-cenovnik")
    assert pdf.status_code == 200
    assert pdf.mimetype == "application/pdf"
    assert pdf.data[:5] == b"%PDF-"
    assert "cenovnik" in pdf.headers["Content-Disposition"]

    edit = client.get(f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
    assert "Napomena (vidljivo i u cenovniku):" in edit
    assert "Print Cenovnik" in edit
    # printing offers to save first now (OK = save, not ignore)
    assert "Sačuvati ih pre štampe?" in edit
    assert "izmene neće biti vidljive" not in edit
    assert f"/offer/offers/{offer_id}/pdf-cenovnik" in edit
