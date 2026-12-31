"""P5-pre shared directory (contacts) HTTP-level tests: gating, pages, UI.

Extends the Phase-4 deals smoke discipline to /contacts:

* anonymous visitors redirect to the unified login on every contacts page;
* staff WITHOUT the 'contacts' grant get 403 (landing card hidden too);
* granted staff and admins reach every page;
* a company (dobavljač) and a person (spoljni saradnik / fizičko lice)
  round-trip through the real routes with CSRF;
* the rent contract picker picks up directory clients (c<id> refs).
"""

import re
import secrets

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.shared.auth import (
    get_db,
    get_user_modules,
    set_user_modules,
)

CONTACTS_PAGES = (
    "/contacts/",
    "/contacts/contacts",
    "/contacts/contacts/new",
)


@pytest.fixture(scope="module", autouse=True)
def _initialized_db(temp_db):
    yield


@pytest.fixture(autouse=True)
def _restore_grants():
    """Leave the seeded staff grants exactly as found."""
    conn = get_db()
    uid = conn.execute("SELECT id FROM users WHERE username='offer'").fetchone()["id"]
    conn.close()
    snapshot = get_user_modules(uid)
    yield
    set_user_modules(uid, snapshot)


@pytest.fixture(autouse=True)
def _clean_contacts():
    """Isolate each test: wipe the directory tables."""
    conn = get_db()
    conn.execute("DELETE FROM contact_locations;")
    conn.execute("DELETE FROM contact_roles;")
    conn.execute("DELETE FROM contacts;")
    conn.commit()
    conn.close()


def _post(client, path, data):
    data = dict(data)
    data["_csrf_token"] = csrf_token_for(client)
    return client.post(path, data=data)


def test_anonymous_redirects_to_login():
    client = app.test_client()
    for path in CONTACTS_PAGES:
        resp = client.get(path)
        assert resp.status_code == 302, path
        assert resp.headers["Location"].startswith("/login"), path


def test_ungranted_staff_gets_403():
    conn = get_db()
    uid = conn.execute("SELECT id FROM users WHERE username='offer'").fetchone()["id"]
    conn.close()
    set_user_modules(uid, ["offer"])  # trim contacts off the offer account
    fresh = login_client(app.test_client(), "offer")
    resp = fresh.get("/contacts/contacts")
    assert resp.status_code == 403
    assert b"contacts" in resp.data.lower()  # message names the missing app
    # landing card hidden for the ungranted staff user
    landing = fresh.get("/")
    assert b'href="/contacts/"' not in landing.data


def test_granted_staff_reaches_all_pages():
    client = login_client(app.test_client(), "offer")
    for path in CONTACTS_PAGES:
        resp = client.get(path)
        # /contacts/ is a convenience redirect to the directory list
        if path == "/contacts/":
            assert resp.status_code == 302
            assert resp.headers["Location"].endswith("/contacts/contacts")
        else:
            assert resp.status_code == 200, path


def test_create_company_supplier_and_person_collaborator():
    client = login_client(app.test_client(), "offer")
    resp = _post(client, "/contacts/contacts/new", {
        "display_name": "Test Dobavljač d.o.o.",
        "kind": "company",
        "roles": ["supplier"],
        "pib": "123456789",
        "city": "Novi Sad",
    })
    assert resp.status_code == 302
    company_url = resp.headers["Location"]

    resp = _post(client, "/contacts/contacts/new", {
        "display_name": "Marko Marković",
        "kind": "person",
        "roles": ["external_collaborator"],
        "first_name": "Marko",
        "last_name": "Marković",
        "jmbg": "0101990123456",
    })
    assert resp.status_code == 302
    person_url = resp.headers["Location"]

    # listing shows both, with role + kind badges
    listing = client.get("/contacts/contacts")
    assert b"Test Dobavlja" in listing.data
    assert b"Marko Markovi" in listing.data

    # role filter isolates the supplier
    only_suppliers = client.get("/contacts/contacts?role=supplier")
    assert b"Test Dobavlja" in only_suppliers.data
    assert b"Marko Markovi" not in only_suppliers.data

    # detail pages render
    assert client.get(company_url).status_code == 200
    assert client.get(person_url).status_code == 200


def test_edit_contact_without_kind_preserves_the_person_type():
    client = login_client(app.test_client(), "offer")
    resp = _post(client, "/contacts/contacts/new", {
        "display_name": "Ana Osoba",
        "kind": "person",
        "roles": ["client"],
        "first_name": "Ana",
        "last_name": "Osoba",
    })
    assert resp.status_code == 302
    contact_id = int(resp.headers["Location"].rstrip("/").split("/")[-1])

    resp = _post(client, f"/contacts/contacts/{contact_id}/edit", {
        "display_name": "Ana Osoba",
        "roles": ["client"],
        "first_name": "Ana",
        "last_name": "Osoba",
    })
    assert resp.status_code == 302
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT kind FROM contacts WHERE id = ?;", (contact_id,)
        ).fetchone()
    finally:
        conn.close()
    assert row["kind"] == "person"


def test_archive_hides_from_default_listing():
    client = login_client(app.test_client(), "offer")
    resp = _post(client, "/contacts/contacts/new", {
        "display_name": "Arhiva Firma",
        "kind": "company",
        "roles": ["supplier"],
    })
    contact_url = resp.headers["Location"]
    contact_id = contact_url.rstrip("/").rsplit("/", 1)[-1]
    resp = _post(client, f"/contacts/contacts/{contact_id}/archive",
                 {"archive": "1"})
    listing = client.get("/contacts/contacts")
    assert b"Arhiva Firma" not in listing.data
    archived = client.get("/contacts/contacts?archived=1")
    assert b"Arhiva Firma" in archived.data


def test_rent_picker_includes_directory_clients():
    client = login_client(app.test_client(), "offer")
    resp = _post(client, "/contacts/contacts/new", {
        "display_name": "Imenik Zakupac d.o.o.",
        "kind": "company",
        "roles": ["client"],
        "pib": "987654321",
    })
    contact_url = resp.headers["Location"]
    contact_id = contact_url.rstrip("/").rsplit("/", 1)[-1]

    # autofill feed answers for c<id>
    resp = client.get(f"/rent/api/client/c{contact_id}")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["name"] == "Imenik Zakupac d.o.o."
    assert data["pib"] == "987654321"

    # contract form lists the directory client
    form = client.get("/rent/contracts/new")
    assert b"Imenik Zakupac d.o.o." in form.data


def test_header_has_no_new_contact_tab():
    """The header only carries Imenik; new contact is the page button."""
    client = login_client(app.test_client(), "offer")
    html = client.get("/contacts/contacts").data.decode()

    nav_start = html.index('<div class="nav-links">')
    nav_end = html.index("</div>", nav_start)
    nav_html = html[nav_start:nav_end]
    assert "Imenik" in nav_html
    assert "Novi kontakt" not in nav_html

    # The in-page "+ Novi kontakt" button stays.
    assert "+ Novi kontakt" in html


def test_new_contact_form_requires_kind_first_and_roles_dropdown():
    client = login_client(app.test_client(), "offer")
    html = client.get("/contacts/contacts/new").data.decode()

    # No default kind: the placeholder is selected until the user chooses.
    assert 'name="kind"' in html
    assert re.search(r'<option value=""[^>]*\bselected\b', html)
    assert not re.search(r'<option value="company"[^>]*\bselected\b', html)
    assert not re.search(r'<option value="person"[^>]*\bselected\b', html)

    # Three-column form stays hidden until kind is picked; both person and
    # company halves are present and JS shows only the matching one.
    assert 'id="contact-fields" style="display: none;"' in html
    assert '<div class="grid-3-col">' in html
    assert 'id="person-fields"' in html
    assert 'id="company-fields"' in html
    assert "<h2>Osnovni podaci</h2>" in html
    assert "<h2>Kontakt podaci</h2>" in html

    # The required title stays a plain label title; field-titles.js adds the
    # single red pill at runtime (no literal star / duplicate pill in HTML).
    assert "<label>Vrsta *:<br>" in html
    assert '<label id="display-name-label">Naziv / Ime i prezime:<br>' in html
    assert '<span id="display-name-label">' not in html

    # One role per contact: a single-select dropdown (Client preselected).
    assert re.search(r'<select name="roles"', html)
    assert not re.search(r'<select name="roles"[^>]*\bmultiple\b', html)
    assert re.search(r'<option value="client"[^>]*\bselected\b', html)
    assert 'type="checkbox" name="roles"' not in html


def test_new_contact_without_kind_is_rejected():
    client = login_client(app.test_client(), "offer")
    resp = _post(client, "/contacts/contacts/new", {
        "display_name": "Bez Vrste d.o.o.",
        "roles": ["client"],
    })
    assert resp.status_code == 200
    assert "Vrsta kontakta je obavezna." in resp.data.decode()

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id FROM contacts WHERE display_name = ?;",
            ("Bez Vrste d.o.o.",),
        ).fetchone()
    finally:
        conn.close()
    assert row is None


def test_edit_contact_form_shows_saved_kind_and_roles():
    client = login_client(app.test_client(), "offer")
    resp = _post(client, "/contacts/contacts/new", {
        "display_name": "Osoba Edit",
        "kind": "person",
        "roles": ["supplier"],
    })
    contact_id = resp.headers["Location"].rstrip("/").rsplit("/", 1)[-1]

    html = client.get(f"/contacts/contacts/{contact_id}/edit").data.decode()
    assert re.search(r'<option value="person"[^>]*\bselected\b', html)
    assert re.search(r'<option value="supplier"[^>]*\bselected\b', html)
    assert not re.search(r'<option value="client"[^>]*\bselected\b', html)


def test_contact_detail_keeps_locations_and_add_location_in_same_card():
    client = login_client(app.test_client(), "offer")
    resp = _post(client, "/contacts/contacts/new", {
        "display_name": "Lokacije Firma",
        "kind": "company",
        "roles": ["client"],
    })
    contact_url = resp.headers["Location"]
    html = client.get(contact_url).data.decode()

    # The locations table and "Dodaj lokaciju" share one card because they
    # are the same function.
    loc_card = html.index("Lokacije (objekti, sajtovi)")
    table_end = html.index("</table>", loc_card)
    add_pos = html.index("Dodaj lokaciju")
    assert table_end < add_pos
    assert '<div class="card">' not in html[table_end:add_pos]
    assert "border-top" in html[table_end:add_pos]


def test_contacts_list_is_wired_for_live_search():
    client = login_client(app.test_client(), "admin")
    html = client.get("/contacts/contacts").data.decode()

    assert 'data-live-search="1"' in html
    assert 'data-live-results="#live-results"' in html
    assert 'data-live-count="#contact-total-count"' in html
    assert 'id="contact-total-count"' in html
    assert 'id="live-results"' in html
    assert "/static/js/live_search.js" in html


def test_contacts_partial_returns_only_the_result_fragment():
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO contacts (display_name, kind, archived) "
            "VALUES ('ZZLIVE Contact', 'company', 0);")
        conn.commit()
    finally:
        conn.close()

    client = login_client(app.test_client(), "admin")
    resp = client.get(
        "/contacts/contacts",
        query_string={"search": "ZZLIVE", "partial": "1"},
    )
    html = resp.data.decode()
    assert resp.status_code == 200
    assert "<html" not in html.lower()
    assert 'id="live-results"' in html
    assert 'data-total-count="1"' in html
    assert "ZZLIVE Contact" in html
    assert "Pretraži" not in html


def test_contact_typo_fallback_is_paginated():
    conn = get_db()
    try:
        for name in ("Zyxwvu Typo Alpha", "Zyxwvu Typo Beta"):
            conn.execute(
                "INSERT INTO contacts (kind, display_name, archived) "
                "VALUES ('company', ?, 0);", (name,))
        row = conn.execute(
            "SELECT value FROM global_settings "
            "WHERE key = 'default_items_per_page';").fetchone()
        previous = row["value"] if row else None
        conn.execute(
            "INSERT OR REPLACE INTO global_settings (key, value) "
            "VALUES ('default_items_per_page', '1');")
        conn.commit()
    finally:
        conn.close()
    try:
        client = login_client(app.test_client(), "offer")
        page = client.get(
            "/contacts/contacts?search=Zyxwvx").get_data(as_text=True)
        assert "Strana 1 od 2" in page
        assert "Zyxwvu Typo Alpha" in page
        assert "Zyxwvu Typo Beta" not in page
        page = client.get(
            "/contacts/contacts?search=Zyxwvx&page=2").get_data(as_text=True)
        assert "Strana 2 od 2" in page
        assert "Zyxwvu Typo Beta" in page
        assert "Zyxwvu Typo Alpha" not in page
    finally:
        conn = get_db()
        try:
            if previous is None:
                conn.execute(
                    "DELETE FROM global_settings "
                    "WHERE key = 'default_items_per_page';")
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO global_settings (key, value) "
                    "VALUES ('default_items_per_page', ?);", (previous,))
            conn.commit()
        finally:
            conn.close()
