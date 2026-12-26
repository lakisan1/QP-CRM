"""Offer product pickers search by name / alias / numeric id / product code.

The picker option label shows the product's code (user request 2026-12-20)
instead of the internal id; the server still answers a remote search with
matching ids only. Codes never flow into offer item snapshots or PDFs.
"""

import pytest

from conftest import login_client
from qp_crm.main import app
from qp_crm.shared.db import get_db


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


def _insert_product(name, code, status="aktivan"):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type, "
            "product_code, status) "
            "VALUES (?, 'ZZSEARCHBRAND', 'ZZSEARCHCAT', 'proizvod', ?, ?);",
            (name, code, status),
        )
        product_id = cur.lastrowid
        conn.commit()
        return product_id
    finally:
        conn.close()


def _insert_offer(product_id):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO offers (offer_number, date, client_name, country, "
            "currency, exchange_rate, vat_percent) "
            "VALUES (?, '2026-12-16', 'ZZSEARCH Kupac', 'Srbija', "
            "'EUR', 1.0, 20.0);",
            (f"ZZSEARCH-OFFER-{product_id}",),
        )
        offer_id = cur.lastrowid
        conn.commit()
        return offer_id
    finally:
        conn.close()


def _cleanup(product_ids, offer_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM offer_items WHERE offer_id = ?;", (offer_id,))
        conn.execute("DELETE FROM offers WHERE id = ?;", (offer_id,))
        for product_id in product_ids:
            conn.execute("DELETE FROM products WHERE id = ?;", (product_id,))
        conn.commit()
    finally:
        conn.close()


def test_offer_search_api_finds_code_and_id_without_returning_the_code():
    active_id = _insert_product(
        "ZZSEARCH Offer Product", "ZZSEARCH-OFFER-CODE")
    inactive_id = _insert_product(
        "ZZSEARCH Offer Inactive", "ZZSEARCH-OFFER-INACTIVE",
        status="neaktivan")
    offer_id = _insert_offer(active_id)
    client = login_client(app.test_client(), "admin")
    try:
        for query in ("ZZSEARCH-OFFER-CODE", str(active_id)):
            response = client.get(
                "/offer/api/products", query_string={"q": query})
            assert response.status_code == 200
            payload = response.get_json()
            assert active_id in payload["ids"], query
            assert "ZZSEARCH-OFFER-CODE" not in response.get_data(as_text=True)

        # The offer form picker only lists active products.
        active_only = client.get(
            "/offer/api/products",
            query_string={"q": "ZZSEARCH-OFFER-INACTIVE"},
        ).get_json()
        assert inactive_id not in active_only["ids"]

        # The offer-list «Artikal» filter also includes inactive products.
        with_inactive = client.get(
            "/offer/api/products",
            query_string={"q": "ZZSEARCH-OFFER-INACTIVE",
                          "include_inactive": "1"},
        ).get_json()
        assert inactive_id in with_inactive["ids"]
    finally:
        _cleanup([active_id, inactive_id], offer_id)


def test_offer_pages_wire_remote_search_and_show_codes_in_pickers():
    product_id = _insert_product(
        "ZZSEARCH Offer Product", "ZZSEARCH-OFFER-CODE")
    offer_id = _insert_offer(product_id)
    client = login_client(app.test_client(), "admin")
    try:
        html = client.get(f"/offer/offers/{offer_id}/edit").data.decode()
        assert "ZZSEARCH Offer Product" in html
        assert "ZZSEARCH-OFFER-CODE" in html
        assert f"· #{product_id}" not in html
        assert 'data-remote-search="/offer/api/products"' in html
        assert "search_match" in html
        assert "el.dataset.remoteSearch" in html

        # The offer edit route's server-side filter is the shared catalogue
        # search, so it finds the product by code (still without rendering it).
        filtered = client.get(
            f"/offer/offers/{offer_id}/edit",
            query_string={"search": "ZZSEARCH-OFFER-CODE"},
        ).data.decode()
        assert "ZZSEARCH Offer Product" in filtered
        assert "ZZSEARCH-OFFER-CODE" in filtered

        offer_list = client.get("/offer/offers").data.decode()
        assert "ZZSEARCH Offer Product" in offer_list
        assert "ZZSEARCH-OFFER-CODE" in offer_list
        assert 'data-remote-search="/offer/api/products"' in offer_list
        assert 'data-include-inactive="1"' in offer_list
    finally:
        _cleanup([product_id], offer_id)


def test_punctuation_only_search_does_not_return_the_whole_catalogue():
    client = login_client(app.test_client(), "admin")
    for query in ("-", "%", "."):
        response = client.get(
            "/offer/api/products", query_string={"q": query})
        assert response.status_code == 200
        assert response.get_json()["ids"] == []


def test_picker_search_ignores_case_and_punctuation():
    name = "EE-E25 ZZSEARCHFLEX"
    code = "ZZFLEX-CODE25"
    product_id = _insert_product(name, code)
    offer_id = _insert_offer(product_id)
    client = login_client(app.test_client(), "admin")
    try:
        for query in (
            "ee25 zzsearchflex",
            "EE-25 ZZSEARCHFLEX",
            "eee25 zzsearchflex",
            "EE E25 ZZSEARCHFLEX",
            "ee 25 zzsearchflex",
            "ee25",
            "ZZFLEX-CODE25",
            "zzflexcode25",
            "ZZFLEX CODE25",
        ):
            payload = client.get(
                "/offer/api/products", query_string={"q": query},
            ).get_json()
            assert product_id in payload["ids"], query

        for query in (
            "EE-25 ZZSEARCHFLEX",
            "ee25 zzsearchflex",
            "EE E25 ZZSEARCHFLEX",
        ):
            html = client.get(
                "/pricing/products", query_string={"search": query},
            ).data.decode()
            assert name in html, query
            html = client.get(
                "/sale/pricelist", query_string={"search": query},
            ).data.decode()
            assert name in html, query
    finally:
        _cleanup([product_id], offer_id)


def test_product_search_is_diacritic_insensitive():
    with_diacritic = _insert_product("Žabica ZZDIAC1", "ZZDIAC-1")
    plain = _insert_product("Zabica ZZDIAC2", "ZZDIAC-2")
    offer_id = _insert_offer(with_diacritic)
    client = login_client(app.test_client(), "admin")
    try:
        for query, expected_id, expected_name in (
            ("zabica zzdiac1", with_diacritic, "Žabica ZZDIAC1"),
            ("žabica zzdiac1", with_diacritic, "Žabica ZZDIAC1"),
            ("zabica zzdiac2", plain, "Zabica ZZDIAC2"),
            ("žabica zzdiac2", plain, "Zabica ZZDIAC2"),
        ):
            payload = client.get(
                "/offer/api/products", query_string={"q": query},
            ).get_json()
            assert expected_id in payload["ids"], query
            html = client.get(
                "/pricing/products", query_string={"search": query},
            ).data.decode()
            assert expected_name in html, query
    finally:
        _cleanup([with_diacritic, plain], offer_id)
