"""Automatic offer numbering: PO-YYMMNNNN, yearly sequence reset.

Contract (user request 2026-12-16):
* YYMM comes from the offer date at assignment; the number is frozen
  afterwards (editing the date later never renames the offer);
* the four-digit sequence resets every calendar year;
* automatic numbering and Allow Duplicate Offer Numbers are mutually
  exclusive (enforced in the admin settings handler);
* duplicating an offer under automatic numbering assigns today's next
  number instead of leaving the copy unnamed.
"""

import re
from datetime import date as real_date

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db

CUSTOMER = "AUTO-TEST Kupac"

BASE_FORM = {
    "action": "update_header",
    "offer_number": "IGNORED",
    "date": "2031-01-15",
    "client_name": CUSTOMER,
    "client_address": "Ulica 1",
    "client_email": "kupac@example.com",
    "client_phone": "060/111-222",
    "client_pib": "100000001",
    "client_mb": "20000001",
    "country": "Srbija",
    "currency": "EUR",
    "exchange_rate": "117.2",
    "discount_percent": "0",
    "special_discount_percent": "0",
    "third_discount_percent": "0",
    "vat_percent": "20",
    "payment_terms": "",
    "delivery_terms": "",
    "validity_days": "10",
    "notes": "",
    "napomena": "",
    "is_template": "",
}


@pytest.fixture()
def auto_on():
    conn = get_db()
    previous = {}
    for key in ("auto_offer_numbering", "allow_duplicate_names"):
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = ?;", (key,)
        ).fetchone()
        previous[key] = row["value"] if row else None

    conn.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) "
        "VALUES ('auto_offer_numbering', 'true');")
    conn.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) "
        "VALUES ('allow_duplicate_names', 'false');")
    conn.commit()
    conn.close()
    try:
        yield
    finally:
        conn = get_db()
        conn.execute(
            "DELETE FROM offer_items WHERE offer_id IN "
            "(SELECT id FROM offers WHERE client_name = ?);", (CUSTOMER,))
        conn.execute("DELETE FROM offers WHERE client_name = ?;", (CUSTOMER,))
        conn.execute(
            "DELETE FROM offer_number_counters WHERE year IN (2031, 2032);")
        for key, value in previous.items():
            if value is None:
                conn.execute("DELETE FROM global_settings WHERE key = ?;", (key,))
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
                    (key, value),
                )
        conn.commit()
        conn.close()


def _post(client, path, data):
    data = dict(data)
    data["_csrf_token"] = csrf_token_for(client)
    return client.post(path, data=data)


def _create(client, date_str, offer_number="IGNORED"):
    response = _post(
        client, "/offer/offers/new",
        dict(BASE_FORM, date=date_str, offer_number=offer_number),
    )
    assert response.status_code == 302, response.data[:300]
    return int(response.headers["Location"].split("/offers/")[1].split("/")[0])


def _offer(offer_id):
    conn = get_db()
    row = conn.execute(
        "SELECT offer_number, date FROM offers WHERE id = ?;", (offer_id,)
    ).fetchone()
    conn.close()
    return row


def test_sequence_uses_offer_date_and_resets_each_year(auto_on):
    client = login_client(app.test_client(), "offer")

    first = _create(client, "2031-01-15", "SHOULD-BE-IGNORED")
    second = _create(client, "2031-02-20")
    third = _create(client, "2032-01-05")

    assert _offer(first)["offer_number"] == "PO-31010001"
    assert _offer(second)["offer_number"] == "PO-31020002"
    assert _offer(third)["offer_number"] == "PO-32010001"


def test_date_edit_does_not_change_the_frozen_number(auto_on):
    client = login_client(app.test_client(), "offer")
    offer_id = _create(client, "2031-01-15")

    response = _post(
        client, f"/offer/offers/{offer_id}/edit",
        dict(BASE_FORM, date="2031-03-01", offer_number="HACKED"),
    )
    assert response.status_code == 302

    row = _offer(offer_id)
    assert row["offer_number"] == "PO-31010001"
    assert row["date"] == "2031-03-01"


def test_duplicate_assigns_todays_next_number(auto_on, monkeypatch):
    import qp_crm.offer.routes.offers as offers_routes

    class _FakeDate(real_date):
        @classmethod
        def today(cls):
            return cls(2031, 5, 4)

    monkeypatch.setattr(offers_routes, "date", _FakeDate)

    client = login_client(app.test_client(), "offer")
    source_id = _create(client, "2031-01-15")

    response = _post(client, f"/offer/offers/{source_id}/duplicate", {})
    assert response.status_code == 302
    new_id = int(response.headers["Location"].split("/offers/")[1].split("/")[0])

    assert _offer(new_id)["offer_number"] == "PO-31050002"


def test_auto_mode_renders_a_system_number_not_an_input(auto_on):
    client = login_client(app.test_client(), "offer")

    new_page = client.get("/offer/offers/new").data.decode()
    assert not re.search(
        r'<input[^>]*type="text"[^>]*name="offer_number"', new_page)
    assert re.search(
        r'<input[^>]*type="hidden"[^>]*name="offer_number"', new_page)
    assert 'class="auto-offer-number"' in new_page
    assert "Automatski (PO-YYMMNNNN)" in new_page
    assert ">AUTO<" in new_page

    offer_id = _create(client, "2031-01-15")
    edit_page = client.get(f"/offer/offers/{offer_id}/edit").data.decode()
    hidden = re.search(
        r'<input[^>]*type="hidden"[^>]*name="offer_number"[^>]*value="([^"]*)"',
        edit_page, re.S)
    assert hidden and hidden.group(1) == "PO-31010001"
    assert 'class="auto-offer-number"' in edit_page
