"""Contact duplicate scanner: aggressive signals + ignore/dismiss."""
import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import contact_service
from qp_crm.shared.db import get_db

PREFIX = "ZZDUP"


@pytest.fixture(autouse=True)
def _clean():
    conn = get_db()
    conn.execute("DELETE FROM offers WHERE offer_number LIKE ?;",
                 (PREFIX + "%",))
    conn.execute("DELETE FROM contact_duplicate_ignores;")
    conn.execute("DELETE FROM contact_locations;")
    conn.execute("DELETE FROM contact_roles;")
    conn.execute("DELETE FROM contacts WHERE display_name LIKE ?;",
                 (PREFIX + "%",))
    conn.commit()
    try:
        yield
    finally:
        conn.execute("DELETE FROM offers WHERE offer_number LIKE ?;",
                     (PREFIX + "%",))
        conn.execute("DELETE FROM contact_duplicate_ignores;")
        conn.execute("DELETE FROM contact_locations;")
        conn.execute("DELETE FROM contact_roles;")
        conn.execute("DELETE FROM contacts WHERE display_name LIKE ?;",
                     (PREFIX + "%",))
        conn.commit()
        conn.close()


def _contact(name, **fields):
    ok, contact_id = contact_service.create_contact(
        name, kind="company", roles=("client",),
        fields=fields)
    assert ok
    return contact_id


def _pairs():
    return {
        frozenset(c["id"] for c in group["contacts"])
        for group in contact_service.find_duplicate_groups()
    }


def test_similar_names_and_legal_form_variants_are_caught():
    short_id = _contact(PREFIX + " TOYOTA CENTAR")
    long_id = _contact(PREFIX + " TOYOTA CENTAR DOO")
    legal_id = _contact(
        PREFIX + " DRUSTVO ZA PRODAJU VOZILA I MOTORNIH DELOVA "
        "TOYOTA CENTAR DOO")

    pairs = _pairs()
    assert frozenset((short_id, long_id)) in pairs
    assert frozenset((short_id, legal_id)) in pairs
    assert frozenset((long_id, legal_id)) in pairs


def test_same_phone_and_email_are_suspicious_even_with_different_names():
    by_phone_a = _contact(PREFIX + " Alpha", phone="060/8696-825")
    by_phone_b = _contact(PREFIX + " Beta", phone="0608696825")
    by_email_a = _contact(PREFIX + " Gamma", email="office@example.test")
    by_email_b = _contact(PREFIX + " Delta", email="OFFICE@example.test")

    groups = contact_service.find_duplicate_groups()
    by_pair = {
        frozenset(c["id"] for c in group["contacts"]): group
        for group in groups
    }
    assert by_pair[frozenset((by_phone_a, by_phone_b))]["kind"] == "phone"
    assert not by_pair[frozenset((by_phone_a, by_phone_b))]["confident"]
    assert by_pair[frozenset((by_email_a, by_email_b))]["kind"] == "email"
    assert not by_pair[frozenset((by_email_a, by_email_b))]["confident"]


def test_common_industry_words_alone_do_not_merge_unrelated_firms():
    a = _contact(PREFIX + " TEHNICKI PREGLED BEOGRAD")
    b = _contact(PREFIX + " TEHNICKI PREGLED NOVI SAD")
    assert frozenset((a, b)) not in _pairs()


def test_ignore_pair_hides_it_and_reset_brings_it_back():
    a = _contact(PREFIX + " One", phone="060/111-222")
    b = _contact(PREFIX + " Two", phone="060111222")
    pair = frozenset((a, b))

    client = login_client(app.test_client(), "admin")
    html = client.get(
        "/contacts/contacts/duplicates", query_string={"partial": "1"}
    ).data.decode()
    assert "Nije duplikat — ignoriši" in html

    resp = client.post(
        "/contacts/contacts/duplicates/ignore",
        data={
            "_csrf_token": csrf_token_for(client),
            "contact_a": str(a),
            "contact_b": str(b),
        },
    )
    assert resp.status_code == 302
    assert pair not in _pairs()
    assert contact_service.count_ignored_duplicate_pairs() == 1

    ignored_html = client.get(
        "/contacts/contacts/duplicates",
        query_string={"view": "ignored", "partial": "1"},
    ).data.decode()
    assert PREFIX + " One" in ignored_html
    assert PREFIX + " Two" in ignored_html
    assert "Poništi ignorisanje" in ignored_html

    resp = client.post(
        "/contacts/contacts/duplicates/ignore/remove",
        data={
            "_csrf_token": csrf_token_for(client),
            "contact_a": str(a),
            "contact_b": str(b),
        },
    )
    assert resp.status_code == 302
    assert pair in _pairs()
    assert contact_service.count_ignored_duplicate_pairs() == 0


def test_ignore_pair_ajax_returns_json_without_page_reload():
    a = _contact(PREFIX + " Ajax One", phone="060/333-444")
    b = _contact(PREFIX + " Ajax Two", phone="060333444")
    client = login_client(app.test_client(), "admin")
    resp = client.post(
        "/contacts/contacts/duplicates/ignore",
        data={
            "_csrf_token": csrf_token_for(client),
            "contact_a": str(a),
            "contact_b": str(b),
        },
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True
    assert frozenset((a, b)) not in _pairs()


def test_duplicates_tab_loads_results_asynchronously():
    _contact(PREFIX + " One", phone="060/111-222")
    _contact(PREFIX + " Two", phone="060111222")
    client = login_client(app.test_client(), "admin")

    shell = client.get("/contacts/contacts/duplicates").data.decode()
    assert 'id="duplicates-loading"' in shell
    assert ".duplicates-loading[hidden]" in shell
    assert "Skeniram duplikate" in shell
    assert 'id="duplicates-results"' in shell
    assert "duplicates?partial=1" in shell
    assert "Ignorisani" in shell
    assert "Skener traži musterije" not in shell
    assert shell.count('<a class="duplicates-filter-tab') == 1
    assert "Nazad na imenik" not in shell
    assert "Poništi ignorisane" not in shell
    # The shell is immediate; the expensive scan is requested by JS.
    assert "Nije duplikat — ignoriši" not in shell
    # Separate tab in the contacts navigation.
    assert ">Duplikati</a>" in shell
    # The old list-page button is gone; the tab lives in the header.
    list_page = client.get("/contacts/contacts").data.decode()
    assert "Skeniraj duplikate" not in list_page



def test_advanced_merge_chooses_fields_and_keeps_address_as_location():
    keep_id = _contact(
        PREFIX + " Keep", pib="111", phone="060/111", city="Grad A",
        billing_address="Adresa A")
    drop_id = _contact(
        PREFIX + " Drop", pib="222", phone="060/222", mb="999",
        city="Grad B", billing_address="Adresa B",
        email="drop@example.test")
    conn = get_db()
    try:
        for suffix, contact_id, client in (
                ("A", keep_id, "Snapshot Keep"),
                ("B", drop_id, "Snapshot Drop")):
            conn.execute(
                "INSERT INTO offers (offer_number, date, client_name, contact_id) "
                "VALUES (?, '2026-12-26', ?, ?);",
                (PREFIX + "-OFFER-" + suffix, client, contact_id),
            )
        conn.commit()
    finally:
        conn.close()
    client = login_client(app.test_client(), "admin")

    page = client.get(
        "/contacts/contacts/duplicates/merge",
        query_string={"keep_id": keep_id, "drop_id": drop_id},
    ).data.decode()
    assert "Konfliktni podaci" in page
    assert 'name="field_display_name"' in page
    assert 'name="field_pib"' in page
    assert "Nazad na duplikate" not in page
    assert page.index("1. Koji kontakt ostaje?") < page.index("Zameni uloge") < page.index("Briše se posle spajanja")
    assert "Adresa B" in page
    assert "dodaj kao dodatnu lokaciju" in page
    assert 'name="main_address"' in page

    resp = client.post(
        "/contacts/contacts/duplicates/merge",
        data={
            "_csrf_token": csrf_token_for(client),
            "keep_id": str(keep_id),
            "drop_id": str(drop_id),
            "field_display_name": "keep",
            "field_pib": "drop",
            "field_phone": "keep",
            "field_email": "keep",
            "main_address": "keep",
            "add_other_address_as_location": "1",
        },
    )
    assert resp.status_code == 302

    keep = contact_service.get_contact(keep_id)
    assert keep["display_name"] == PREFIX + " Keep"
    assert keep["pib"] == "222"          # chosen from the dropped contact
    assert keep["phone"] == "060/111"    # chosen from the kept contact
    assert keep["mb"] == "999"           # empty on keep -> auto-filled
    assert keep["email"] == "drop@example.test"
    assert contact_service.get_contact(drop_id) is None
    # Both offers survive and are re-linked to the surviving contact; their
    # frozen client snapshots stay unchanged.
    conn = get_db()
    try:
        offers = conn.execute(
            "SELECT client_name, contact_id FROM offers "
            "WHERE offer_number LIKE ? ORDER BY offer_number;",
            (PREFIX + "-OFFER-%",),
        ).fetchall()
        assert [(o["client_name"], o["contact_id"]) for o in offers] == [
            ("Snapshot Keep", keep_id),
            ("Snapshot Drop", keep_id),
        ]
    finally:
        conn.close()

    conn = get_db()
    try:
        location = conn.execute(
            "SELECT * FROM contact_locations WHERE contact_id = ?;",
            (keep_id,),
        ).fetchone()
        assert location is not None
        assert location["address"] == "Adresa B"
        assert location["city"] == "Grad B"
    finally:
        conn.close()


def test_merge_keeps_richer_contact_and_extra_address_is_off_by_default():
    less = _contact(
        PREFIX + " AAA Less", phone="060/777-888", city="Grad A",
        billing_address="Adresa A")
    more = _contact(
        PREFIX + " ZZZ More", phone="060777888", pib="321", mb="654",
        email="more@example.test", notes="više podataka",
        city="Grad B", billing_address="Adresa B")
    groups = contact_service.find_duplicate_groups()
    group = next(g for g in groups if frozenset(
        c["id"] for c in g["contacts"]) == frozenset((less, more)))
    assert group["contacts"][0]["id"] == more

    client = login_client(app.test_client(), "admin")
    partial = client.get(
        "/contacts/contacts/duplicates",
        query_string={"partial": "1"},
    ).data.decode()
    assert f"keep_id={more}" in partial
    assert f"drop_id={less}" in partial

    page = client.get(
        "/contacts/contacts/duplicates/merge",
        query_string={"keep_id": more, "drop_id": less},
    ).data.decode()
    assert "Drugu (neizabranu) adresu" in page
    assert 'name="add_other_address_as_location" value="1" checked' not in page


def test_advanced_merge_can_make_other_address_main_and_keep_previous_as_location():
    keep_id = _contact(
        PREFIX + " Keep Address", city="Grad A",
        billing_address="Adresa A")
    drop_id = _contact(
        PREFIX + " Drop Address", city="Grad B",
        billing_address="Adresa B")
    client = login_client(app.test_client(), "admin")

    resp = client.post(
        "/contacts/contacts/duplicates/merge",
        data={
            "_csrf_token": csrf_token_for(client),
            "keep_id": str(keep_id),
            "drop_id": str(drop_id),
            "main_address": "drop",
            "add_other_address_as_location": "1",
        },
    )
    assert resp.status_code == 302

    keep = contact_service.get_contact(keep_id)
    assert keep["billing_address"] == "Adresa B"
    assert keep["city"] == "Grad B"
    conn = get_db()
    try:
        location = conn.execute(
            "SELECT address, city FROM contact_locations WHERE contact_id = ?;",
            (keep_id,),
        ).fetchone()
        assert location["address"] == "Adresa A"
        assert location["city"] == "Grad A"
    finally:
        conn.close()
