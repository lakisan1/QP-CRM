"""Structured product description (user request 2026-12-15).

The free-text description is split into subtitle, intro, technical
specifications (parameter + specification rows) and scope of delivery.  The
structured values are the source of truth; ``products.description`` stays a
generated Markdown cache for offers, search, API and the website.

Legacy descriptions remain untouched until the user explicitly converts them
from the edit form.  Direct ``description`` writes (API / old-style posts)
remain the legacy path.
"""

import json

import pytest

from conftest import csrf_token_for, login_client

from qp_crm.main import app
from qp_crm.shared.db import get_db
from qp_crm.shared.web import render_markdown
from qp_crm.services import product_description_service as description_service


@pytest.fixture(scope="module", autouse=True)
def _initialized_db(temp_db):
    yield


def _row_for(name):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM products WHERE name = ? COLLATE NOCASE;",
            (name,),
        ).fetchone()
    finally:
        conn.close()


def _structured_data(client, name, **overrides):
    data = {
        "_csrf_token": csrf_token_for(client),
        "name": name,
        "category": "Alati",
        "brand": "TestBrand",
        "item_type": "proizvod",
        "description_mode": "structured",
        "description_subtitle": "Kratak opis",
        "description": "Uvodni tekst proizvoda.",
        "spec_name": ["Nosivost", "Napajanje"],
        "spec_description": ["5.000 kg", "230 V"],
        "scope_item": ["Mašina", "Pribor"],
        "extra_url_1": "https://media.example.com/snimak-1",
        "extra_url_2": "https://media.example.com/snimak-2",
    }
    data.update(overrides)
    return data


def _create_structured(client, name, **overrides):
    return client.post(
        "/pricing/products/add",
        data=_structured_data(client, name, **overrides),
        follow_redirects=True,
    )


def _create_legacy(client, name, description):
    return client.post(
        "/pricing/products/add",
        data={
            "_csrf_token": csrf_token_for(client),
            "name": name,
            "category": "Alati",
            "brand": "TestBrand",
            "description": description,
            "item_type": "proizvod",
        },
        follow_redirects=True,
    )


def _required_edit_data(client, name):
    return {
        "_csrf_token": csrf_token_for(client),
        "name": name,
        "category": "Alati",
        "brand": "TestBrand",
        "item_type": "proizvod",
    }


# ---------- Markdown composition ----------

def test_build_description_uses_agreed_format():
    markdown = description_service.build_description(
        "Mašina X",
        {
            "subtitle": "Brzi opis",
            "intro": "Prvi pasus.\n\nDrugi pasus.",
            "specs": [
                {"name": "Nosivost", "description": "5.000 kg"},
                {"name": "Napajanje", "description": "230 V"},
            ],
            "scope": ["Mašina", "Pribor"],
        },
    )
    assert markdown == (
        "**Mašina X**\n\n"
        "Prvi pasus.\n\nDrugi pasus.\n\n"
        "**TEHNIČKE SPECIFIKACIJE:**\n"
        "\n"
        "| Parametar | Specifikacija |\n"
        "|---|---|\n"
        "| Nosivost | 5.000 kg |\n"
        "| Napajanje | 230 V |\n\n"
        "**OBIM ISPORUKE:**\n\n"
        "* Mašina\n"
        "* Pribor"
    )
    assert "PROIZVO" not in markdown
    assert "Brzi opis" not in markdown


def test_build_description_omits_empty_sections():
    assert description_service.build_description(
        "Samo uvod", {"intro": "Tekst"}
    ) == "**Samo uvod**\n\nTekst"
    assert description_service.build_description("Prazno", {}) == ""


def test_build_description_escapes_table_pipes():
    markdown = description_service.build_description(
        "X",
        {"specs": [{"name": "A|B", "description": "C | D"}]},
    )
    assert "| A\\|B | C \\| D |" in markdown


def test_strip_duplicate_title_for_print_only():
    assert description_service.strip_duplicate_title(
        "**Mašina X**\n\nUvodni tekst.", "Mašina X") == "Uvodni tekst."
    assert description_service.strip_duplicate_title(
        "**Mašina X — stari podnaslov**\n\nUvodni tekst.", "Mašina X"
    ) == "Uvodni tekst."
    assert description_service.strip_duplicate_title(
        "Uvodni tekst koji počinje imenom Mašina X.", "Mašina X"
    ) == "Uvodni tekst koji počinje imenom Mašina X."
    assert description_service.strip_duplicate_title(
        "**Druga mašina**\n\nUvodni tekst.", "Mašina X"
    ) == "**Druga mašina**\n\nUvodni tekst."


def test_generated_description_renders_as_a_markdown_table_and_list():
    markdown = description_service.build_description(
        "X",
        {
            "intro": "Uvod.",
            "specs": [{"name": "Nosivost", "description": "5 t"}],
            "scope": ["Mašina"],
        },
    )
    rendered = render_markdown(markdown)
    assert "<table>" in rendered
    assert "<th>Parametar</th>" in rendered
    assert "<th>Specifikacija</th>" in rendered
    assert "<td>Nosivost</td>" in rendered
    assert "<li>Mašina</li>" in rendered


def test_render_markdown_escapes_raw_html_but_keeps_markdown():
    rendered = render_markdown(
        "**Naglasak**\n\n<script>alert('x')</script>")
    assert "<strong>Naglasak</strong>" in rendered
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered


# ---------- Legacy conversion helper ----------

def test_parse_legacy_description_maps_features_table_and_scope():
    legacy = (
        "**Mašina X**\n"
        "PROIZVODJAC: TestBrand, Srbija\n\n"
        "Uvodni pasus stare forme.\n\n"
        "* **NOSIVOST** – pet tona.\n"
        "* **NAPAJANJE** – 230 V.\n\n"
        "**TEHNIČKE SPECIFIKACIJE:**\n"
        "\n"
        "| Parametar | Specifikacija |\n"
        "|---|---|\n"
        "| Težina | 250 kg |\n\n"
        "**OBIM ISPORUKE:**\n\n"
        "* Mašina\n"
        "* Pribor\n"
    )
    parsed = description_service.parse_legacy_description(
        legacy, "Mašina X")
    assert parsed["intro"] == "Uvodni pasus stare forme."
    assert parsed["specs"] == [
        {"name": "NOSIVOST", "description": "pet tona."},
        {"name": "NAPAJANJE", "description": "230 V."},
        {"name": "Težina", "description": "250 kg"},
    ]
    assert parsed["scope"] == ["Mašina", "Pribor"]


def test_parse_legacy_description_keeps_plain_text_as_intro():
    parsed = description_service.parse_legacy_description(
        "Ovo je običan opis bez sekcija.", "Naziv")
    assert parsed["intro"] == "Ovo je običan opis bez sekcija."
    assert parsed["specs"] == []
    assert parsed["scope"] == []


# ---------- Form rendering ----------

def test_add_form_renders_structured_description_fields():
    client = login_client(app.test_client(), "pricing")
    html = client.get("/pricing/products/add").data.decode()
    for field in (
        'name="description_mode" value="structured"',
        'name="description_subtitle"',
        'id="description_subtitle"',
        'id="subtitle-visible-counter"',
        'name="description"',
        'name="spec_name"',
        'name="spec_description"',
        'name="scope_item"',
        'name="extra_url_1"',
        'name="extra_url_2"',
        'name="extra_url_3"',
        'id="spec-row-template"',
        'id="scope-row-template"',
        'id="specs-block"',
        'id="scope-block"',
        'id="specs-row-counter"',
        'id="scope-row-counter"',
        ">Tehničke specifikacije</h3>",
        ">Obim isporuke</h3>",
        "SUBTITLE_RECOMMENDED = 60",
        "SUBTITLE_MAX = 90",
        "js/description_rows.js",
    ):
        assert field in html
    assert "Legacy opis" not in html
    assert 'id="site-source-panel"' not in html
    assert "Prva kolona je naziv karakteristike" not in html
    assert "Prazni redovi se ne čuvaju" not in html
    assert "Brojači računaju vidljiv tekst" not in html
    assert 'class="image-field-panel"' in html
    assert 'id="photo_file"' in html
    assert 'id="photo_url"' in html
    assert html.index('class="image-field-panel"') < html.index(
        "ILI unesite URL slike:")
    assert "margin-top: 15px; padding: 15px; border: 1px solid" not in html
    assert html.index('id="specs-block"') < html.index(">Tehničke specifikacije</h3>")
    assert html.index(">Tehničke specifikacije</h3>") < html.index('id="specs-table"')
    assert html.index('id="scope-block"') < html.index(">Obim isporuke</h3>")
    assert html.index(">Obim isporuke</h3>") < html.index('id="scope-table"')


def test_add_structured_description_generates_and_stores_data():
    client = login_client(app.test_client(), "pricing")
    name = "Structured Description Product"
    assert _create_structured(client, name).status_code == 200

    row = _row_for(name)
    assert row is not None
    data = json.loads(row["description_data"])
    assert data["subtitle"] == "Kratak opis"
    assert data["intro"] == "Uvodni tekst proizvoda."
    assert data["specs"] == [
        {"name": "Nosivost", "description": "5.000 kg"},
        {"name": "Napajanje", "description": "230 V"},
    ]
    assert data["scope"] == ["Mašina", "Pribor"]
    assert row["description"].startswith(
        "**Structured Description Product**")
    assert "Kratak opis" not in row["description"]
    assert "**TEHNIČKE SPECIFIKACIJE:**" in row["description"]
    assert "| Nosivost | 5.000 kg |" in row["description"]
    assert "**OBIM ISPORUKE:**" in row["description"]
    assert "* Pribor" in row["description"]
    assert "PROIZVO" not in row["description"]
    assert "media.example.com" not in row["description"]
    assert row["extra_url_1"] == "https://media.example.com/snimak-1"
    assert row["extra_url_2"] == "https://media.example.com/snimak-2"
    assert row["extra_url_3"] is None

    edit_html = client.get(
        f"/pricing/products/{row['id']}/edit").data.decode()
    assert 'value="Kratak opis"' in edit_html
    assert 'value="Nosivost"' in edit_html
    assert 'value="230 V"' in edit_html
    assert 'value="Pribor"' in edit_html
    assert 'value="https://media.example.com/snimak-1"' in edit_html


def test_edit_structured_description_rebuilds_text():
    client = login_client(app.test_client(), "pricing")
    name = "Editable Structured Description"
    _create_structured(client, name)
    row = _row_for(name)
    data = _required_edit_data(client, name)
    data.update({
        "description_mode": "structured",
        "description_subtitle": "Novi podnaslov",
        "description": "Novi uvod.",
        "spec_name": ["Nova karakteristika"],
        "spec_description": ["Nova vrednost"],
        "scope_item": ["Novi obim"],
    })
    resp = client.post(
        f"/pricing/products/{row['id']}/edit", data=data,
        follow_redirects=True)
    assert resp.status_code == 200
    row = _row_for(name)
    assert row["description"] == (
        "**Editable Structured Description**\n\n"
        "Novi uvod.\n\n"
        "**TEHNIČKE SPECIFIKACIJE:**\n"
        "\n"
        "| Parametar | Specifikacija |\n"
        "|---|---|\n"
        "| Nova karakteristika | Nova vrednost |\n\n"
        "**OBIM ISPORUKE:**\n\n"
        "* Novi obim"
    )


def test_limits_warn_but_do_not_block_saving():
    client = login_client(app.test_client(), "pricing")
    name = "Over Limit Structured Product"
    specs = [f"Parametar {index}" for index in range(13)]
    values = [f"Vrednost {index}" for index in range(13)]
    scope = [f"Stavka {index}" for index in range(9)]
    resp = _create_structured(
        client, name,
        spec_name=specs,
        spec_description=values,
        scope_item=scope,
    )
    assert resp.status_code == 200
    row = _row_for(name)
    data = json.loads(row["description_data"])
    assert len(data["specs"]) == 13
    assert len(data["scope"]) == 9
    assert "Parametar 12" in row["description"]
    assert "* Stavka 8" in row["description"]


def test_blank_next_row_is_always_rendered_below_existing_rows():
    client = login_client(app.test_client(), "pricing")
    name = "Next Blank Row Product"
    _create_structured(client, name)
    row = _row_for(name)
    html = client.get(f"/pricing/products/{row['id']}/edit").data.decode()

    specs_start = html.index('id="specs-rows"')
    specs_end = html.index("</tbody>", specs_start)
    specs_body = html[specs_start:specs_end]
    # two saved rows + the permanent blank next row
    assert specs_body.count('name="spec_name"') == 3
    assert 'class="description-row is-placeholder"' in specs_body

    scope_start = html.index('id="scope-rows"')
    scope_end = html.index("</tbody>", scope_start)
    scope_body = html[scope_start:scope_end]
    assert scope_body.count('name="scope_item"') == 3
    assert 'class="description-row is-placeholder"' in scope_body


def test_empty_spec_and_scope_rows_are_not_persisted():
    client = login_client(app.test_client(), "pricing")
    name = "Structured Empty Rows Product"
    _create_structured(
        client, name,
        spec_name=["Nosivost", ""],
        spec_description=["5.000 kg", ""],
        scope_item=["Mašina", ""],
    )
    row = _row_for(name)
    data = json.loads(row["description_data"])
    assert data["specs"] == [
        {"name": "Nosivost", "description": "5.000 kg"},
    ]
    assert data["scope"] == ["Mašina"]


# ---------- Legacy mode + conversion ----------

def test_legacy_description_stays_preview_and_survives_normal_edit():
    client = login_client(app.test_client(), "pricing")
    name = "Legacy Description Product"
    legacy = "Ovo je stari opis koji se cuva 1:1."
    _create_legacy(client, name, legacy)
    row = _row_for(name)
    assert row["description_data"] is None
    assert row["description"] == legacy

    html = client.get(f"/pricing/products/{row['id']}/edit").data.decode()
    assert "Legacy opis" in html
    assert 'name="description_mode" value="legacy"' in html
    assert "Konvertuj u strukturirani opis" in html
    assert legacy in html
    assert 'name="description_subtitle"' not in html

    data = _required_edit_data(client, name)
    data.update({
        "description_mode": "legacy",
        "manufacturer_url": "https://maker.example.com/legacy",
        "extra_url_1": "https://media.example.com/legacy",
    })
    resp = client.post(
        f"/pricing/products/{row['id']}/edit", data=data,
        follow_redirects=True)
    assert resp.status_code == 200
    row = _row_for(name)
    assert row["description"] == legacy
    assert row["description_data"] is None
    assert row["manufacturer_url"] == "https://maker.example.com/legacy"
    assert row["extra_url_1"] == "https://media.example.com/legacy"


def test_legacy_conversion_parses_for_review_then_saves_structured():
    client = login_client(app.test_client(), "pricing")
    name = "Legacy Conversion Product"
    legacy = (
        "**Legacy Conversion Product**\n"
        "PROIZVODJAC: TestBrand, Srbija\n\n"
        "Stari uvodni opis.\n\n"
        "* **NOSIVOST** – pet tona.\n\n"
        "**TEHNIČKE SPECIFIKACIJE:**\n"
        "| Parametar | Specifikacija |\n"
        "|---|---|\n"
        "| Napajanje | 230 V |\n\n"
        "**OBIM ISPORUKE:**\n"
        "* Mašina\n"
    )
    _create_legacy(client, name, legacy)
    row = _row_for(name)

    html = client.get(
        f"/pricing/products/{row['id']}/edit?convert_description=1"
    ).data.decode()
    assert "Konverzija je spremna za pregled." in html
    assert 'name="description_mode" value="structured"' in html
    assert "description-edit-layout is-comparing" in html
    assert "Stari (legacy) opis" in html
    assert 'name="conversion_source"' in html
    assert "Šablon nije prepoznat" not in html
    assert "Stari uvodni opis." in html
    assert 'value="NOSIVOST"' in html
    assert 'value="pet tona."' in html
    assert 'value="Napajanje"' in html
    assert 'value="230 V"' in html
    assert 'value="Mašina"' in html

    # Opening the preview must not write anything.
    row = _row_for(name)
    assert row["description"] == legacy
    assert row["description_data"] is None

    data = _required_edit_data(client, name)
    data.update({
        "description_mode": "structured",
        "description_subtitle": "",
        "description": "Stari uvodni opis.",
        "spec_name": ["NOSIVOST", "Napajanje"],
        "spec_description": ["pet tona.", "230 V"],
        "scope_item": ["Mašina"],
    })
    resp = client.post(
        f"/pricing/products/{row['id']}/edit", data=data,
        follow_redirects=True)
    assert resp.status_code == 200
    row = _row_for(name)
    assert json.loads(row["description_data"])["specs"] == [
        {"name": "NOSIVOST", "description": "pet tona."},
        {"name": "Napajanje", "description": "230 V"},
    ]
    assert row["description"].startswith("**Legacy Conversion Product**")
    assert "| NOSIVOST | pet tona. |" in row["description"]


def test_unrecognized_legacy_template_keeps_text_in_intro_and_warns():
    client = login_client(app.test_client(), "pricing")
    name = "Legacy Unrecognized Template Product"
    legacy = "Ovo je samo slobodan tekst bez naslova, tabela i liste."
    _create_legacy(client, name, legacy)
    row = _row_for(name)

    html = client.get(
        f"/pricing/products/{row['id']}/edit?convert_description=1"
    ).data.decode()
    assert "Stari (legacy) opis" in html
    assert "Šablon nije prepoznat" in html
    assert "ceo stari tekst prebačen u uvodni opis" in html
    assert legacy in html
    assert 'name="conversion_unrecognized" value="1"' in html

    data = _required_edit_data(client, name)
    data.update({
        "description_mode": "structured",
        "description_subtitle": "",
        "description": legacy,
    })
    resp = client.post(
        f"/pricing/products/{row['id']}/edit", data=data,
        follow_redirects=True)
    assert resp.status_code == 200
    row = _row_for(name)
    assert row["description"] == (
        f"**{name}**\n\n{legacy}")
    assert json.loads(row["description_data"])["intro"] == legacy


def test_conversion_comparison_source_survives_validation_error():
    client = login_client(app.test_client(), "pricing")
    name = "Legacy Conversion Error Product"
    legacy = "Stari tekst koji treba da ostane vidljiv pored novog unosa."
    _create_legacy(client, name, legacy)
    row = _row_for(name)
    data = _required_edit_data(client, name)
    data.update({
        "item_type": "",
        "description_mode": "structured",
        "description": "Novi uvod.",
        "conversion_source": legacy,
        "conversion_unrecognized": "1",
    })
    resp = client.post(
        f"/pricing/products/{row['id']}/edit", data=data)
    assert resp.status_code == 200
    html = resp.data.decode()
    assert "Vrsta stavke je obavezna" in html
    assert "description-edit-layout is-comparing" in html
    assert "Stari (legacy) opis" in html
    assert legacy in html
    assert "Šablon nije prepoznat" in html
    # Nothing was saved; the old description still exists untouched.
    row = _row_for(name)
    assert row["description"] == legacy
    assert row["description_data"] is None


# ---------- API compatibility ----------

def test_api_direct_description_update_switches_to_legacy():
    client = login_client(app.test_client(), "pricing")
    name = "API Structured Product"
    _create_structured(client, name)
    row = _row_for(name)
    assert row["description_data"] is not None

    resp = client.put(
        f"/api/v1/products/{row['id']}",
        json={"description": "API legacy tekst"},
    )
    assert resp.status_code == 200
    row = _row_for(name)
    assert row["description"] == "API legacy tekst"
    assert row["description_data"] is None


def test_api_rename_of_structured_product_regenerates_title():
    client = login_client(app.test_client(), "pricing")
    name = "API Structured Rename Before"
    _create_structured(client, name)
    row = _row_for(name)
    new_name = "API Structured Rename After"
    resp = client.put(
        f"/api/v1/products/{row['id']}",
        json={"name": new_name},
    )
    assert resp.status_code == 200
    row = _row_for(new_name)
    assert row["description"].startswith(
        f"**{new_name}**")
    assert "| Nosivost | 5.000 kg |" in row["description"]
    assert row["description_data"] is not None


def test_api_create_accepts_structured_description_and_extra_urls():
    client = login_client(app.test_client(), "pricing")
    name = "API Structured Create Product"
    payload = {
        "name": name,
        "category": "Alati",
        "brand": "TestBrand",
        "item_type": "proizvod",
        "description_structured": {
            "subtitle": "API podnaslov",
            "intro": "API uvodni opis.",
            "specifications": [
                {"parameter": "Nosivost", "specification": "5 tona"},
                {"parameter": "Napajanje", "specification": "230 V"},
            ],
            "scope_of_delivery": ["Mašina", "Pribor"],
        },
        "extra_urls": [
            "https://media.example.com/api-1",
            "https://media.example.com/api-2",
        ],
    }
    resp = client.post("/api/v1/products", json=payload)
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert data["description_structured"] == {
        "subtitle": "API podnaslov",
        "intro": "API uvodni opis.",
        "specifications": [
            {"parameter": "Nosivost", "specification": "5 tona"},
            {"parameter": "Napajanje", "specification": "230 V"},
        ],
        "scope_of_delivery": ["Mašina", "Pribor"],
    }
    assert data["extra_urls"] == [
        "https://media.example.com/api-1",
        "https://media.example.com/api-2",
        None,
    ]
    assert data["description"] == description_service.build_description(
        name, data["description_structured"])

    row = _row_for(name)
    assert row["extra_url_1"] == "https://media.example.com/api-1"
    assert row["extra_url_2"] == "https://media.example.com/api-2"
    assert row["extra_url_3"] is None
    assert json.loads(row["description_data"])["subtitle"] == "API podnaslov"

    detail = client.get(f"/api/v1/products/{row['id']}")
    assert detail.status_code == 200
    assert detail.get_json()["data"]["description_structured"] == (
        data["description_structured"])

    listing = client.get(
        "/api/v1/products?search=API+Structured+Create+Product")
    listed = next(
        item for item in listing.get_json()["data"]
        if item["name"] == name
    )
    assert listed["description_structured"] == data["description_structured"]
    assert listed["extra_urls"] == data["extra_urls"]


def test_api_update_replaces_structured_description_and_extra_urls():
    client = login_client(app.test_client(), "pricing")
    name = "API Structured Update Product"
    _create_structured(client, name)
    row = _row_for(name)
    resp = client.put(
        f"/api/v1/products/{row['id']}",
        json={
            "description_structured": {
                "subtitle": "Zamenjen podnaslov",
                "intro": "Zamenjen uvod.",
                "specifications": [
                    {"parameter": "Nova", "specification": "Vrednost"},
                ],
                "scope_of_delivery": ["Samo mašina"],
            },
            "extra_urls": ["https://media.example.com/novi-link"],
        },
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["description"].startswith(
        "**API Structured Update Product**")
    assert "| Nova | Vrednost |" in data["description"]
    assert "| Nosivost | 5.000 kg |" not in data["description"]
    assert data["extra_urls"] == [
        "https://media.example.com/novi-link", None, None]
    row = _row_for(name)
    assert row["extra_url_1"] == "https://media.example.com/novi-link"
    assert row["extra_url_2"] is None
    assert json.loads(row["description_data"])["specs"] == [
        {"name": "Nova", "description": "Vrednost"}]


def test_api_rejects_non_object_structured_description():
    client = login_client(app.test_client(), "pricing")
    resp = client.post(
        "/api/v1/products",
        json={
            "name": "API Invalid Structured Product",
            "category": "Alati",
            "brand": "TestBrand",
            "item_type": "proizvod",
            "description_structured": "not-an-object",
        },
    )
    assert resp.status_code == 400
    assert "description_structured" in resp.get_json()["error"]


def test_api_parse_description_previews_recognized_and_unrecognized_text():
    client = login_client(app.test_client(), "pricing")
    legacy = (
        "**Mašina X**\n"
        "PROIZVODJAC: TestBrand\n\n"
        "Uvod stari.\n\n"
        "* **NOSIVOST** – pet tona.\n"
        "* **NAPAJANJE** – 230 V.\n\n"
        "**TEHNIČKE SPECIFIKACIJE:**\n\n"
        "| Parametar | Specifikacija |\n"
        "|---|---|\n"
        "| Težina | 250 kg |\n\n"
        "**OBIM ISPORUKE:**\n\n"
        "* Mašina\n"
    )
    resp = client.post("/api/v1/products/parse-description", json={
        "description": legacy,
        "product_name": "Mašina X",
    })
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["recognized"] is True
    assert data["recognized_sections"] == {
        "specifications": True,
        "scope_of_delivery": True,
    }
    assert data["warnings"] == []
    assert data["description_structured"]["specifications"] == [
        {"parameter": "NOSIVOST", "specification": "pet tona."},
        {"parameter": "NAPAJANJE", "specification": "230 V."},
        {"parameter": "Težina", "specification": "250 kg"},
    ]
    assert data["description_structured"]["scope_of_delivery"] == ["Mašina"]
    assert data["description"].startswith("**Mašina X**")

    resp = client.post("/api/v1/products/parse-description", json={
        "description": "Samo običan tekst.",
        "product_name": "Mašina Y",
    })
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["recognized"] is False
    assert data["warnings"]
    assert data["description_structured"]["intro"] == "Samo običan tekst."


def test_api_convert_one_description_dry_run_then_apply():
    client = login_client(app.test_client(), "pricing")
    name = "API Convert One Product"
    _create_legacy(client, name, "Stari tekst za API konverziju.")
    row = _row_for(name)

    resp = client.post(
        f"/api/v1/products/{row['id']}/convert-description", json={})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["dry_run"] is True
    assert data["saved"] is False
    assert data["original_description"] == "Stari tekst za API konverziju."
    assert data["description_structured"]["intro"] == (
        "Stari tekst za API konverziju.")
    assert _row_for(name)["description_data"] is None

    resp = client.post(
        f"/api/v1/products/{row['id']}/convert-description",
        json={"dry_run": False},
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["dry_run"] is False
    assert data["saved"] is True
    row = _row_for(name)
    assert row["description_data"] is not None
    assert row["description"] == data["description"]

    resp = client.post(
        f"/api/v1/products/{row['id']}/convert-description", json={})
    assert resp.status_code == 409


def test_api_convert_descriptions_batch_dry_run_then_apply():
    client = login_client(app.test_client(), "pricing")
    first = "API Batch Convert One"
    second = "API Batch Convert Two"
    already = "API Batch Already Structured"
    _create_legacy(client, first, "Prvi stari opis.")
    _create_legacy(client, second, "Drugi stari opis.")
    _create_structured(client, already)
    ids = [_row_for(first)["id"], _row_for(second)["id"],
           _row_for(already)["id"], 999999]

    resp = client.post(
        "/api/v1/products/convert-descriptions",
        json={"product_ids": ids},
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["dry_run"] is True
    assert data["processed"] == 2
    assert data["saved"] == 0
    assert data["skipped"] == 2
    reasons = {
        item.get("product_id"): item.get("reason")
        for item in data["results"] if item.get("skipped")
    }
    assert reasons[_row_for(already)["id"]] == "already_structured"
    assert reasons[999999] == "not_found"
    assert _row_for(first)["description_data"] is None
    assert _row_for(second)["description_data"] is None

    resp = client.post(
        "/api/v1/products/convert-descriptions",
        json={"product_ids": ids, "dry_run": False},
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["dry_run"] is False
    assert data["processed"] == 2
    assert data["saved"] == 2
    assert _row_for(first)["description_data"] is not None
    assert _row_for(second)["description_data"] is not None


def test_openapi_exposes_structured_description_for_ai_and_mcp():
    spec = app.test_client().get("/api/v1/openapi.json").get_json()
    product_props = spec["components"]["schemas"]["Product"]["properties"]
    assert "description_structured" in product_props
    assert "extra_urls" in product_props
    structured = spec["components"]["schemas"]["StructuredDescription"]
    assert set(structured["properties"]) == {
        "subtitle", "intro", "specifications", "scope_of_delivery",
    }
    create_props = spec["paths"]["/api/v1/products"]["post"]["requestBody"][
        "content"]["application/json"]["schema"]["properties"]
    assert "description_structured" in create_props
    assert "extra_urls" in create_props
    update_props = spec["paths"]["/api/v1/products/{product_id}"]["put"][
        "requestBody"]["content"]["application/json"]["schema"]["properties"]
    assert "description_structured" in update_props
    assert "extra_urls" in update_props
    assert "/api/v1/products/parse-description" in spec["paths"]
    assert "/api/v1/products/{product_id}/convert-description" in spec["paths"]
    assert "/api/v1/products/convert-descriptions" in spec["paths"]


def test_description_columns_are_added_by_migration(temp_db):
    conn = get_db()
    try:
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(products);").fetchall()
        }
    finally:
        conn.close()
    assert {
        "description_data", "extra_url_1", "extra_url_2", "extra_url_3",
    } <= columns
