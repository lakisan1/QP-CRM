"""Offer PDF summary hides the global discount row when it is 0%."""
from flask import render_template

from qp_crm.main import app
from qp_crm.shared.utils import format_amount, get_current_language, translate


def _render(offer, items):
    with app.test_request_context("/"):
        return render_template(
            "offer/offer_body_inner.html",
            offer=offer,
            items=items,
            pdf_mode=True,
            current_date_format="%d.%m.%Y",
            current_language="sr",
            format_amount=format_amount,
        )


def _offer(**overrides):
    offer = {
        "offer_number": "PDF-1",
        "date": "2026-12-26",
        "client_name": "Test Kupac",
        "currency": "EUR",
        "vat_percent": 0.2,
        "discount_percent": 0.0,
        "total_net": 1000.0,
        "total_discount": 0.0,
        "total_net_after_discount": 1000.0,
        "total_vat": 200.0,
        "total_gross": 1200.0,
    }
    offer.update(overrides)
    return offer


def _items(discount=0.0):
    return [{
        "item_name": "Usluga",
        "item_description": "",
        "quantity": 1.0,
        "unit_price": 1000.0,
        "discount_percent": discount,
        "line_net": 1000.0 * (1 - discount),
        "item_photo_path": None,
        "item_photo_uri": None,
    }]


def test_offer_pdf_summary_hides_zero_discount_row():
    lang = get_current_language()
    discount_label = translate("DISCOUNT", lang)

    html = _render(_offer(), _items())
    assert "summary-box" in html
    assert discount_label not in html
    assert "total-row" in html

    html = _render(
        _offer(discount_percent=0.1, total_discount=100.0,
               total_net_after_discount=900.0, total_vat=180.0,
               total_gross=1080.0),
        _items(discount=0.0),
    )
    assert discount_label in html
