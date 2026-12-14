"""Category Defaults layout: sticky form above the table, grouped costs."""

import pytest

from conftest import login_client
from qp_crm.main import app


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def test_category_form_is_sticky_above_table_and_costs_are_grouped(client):
    html = client.get("/pricing/category-defaults").data.decode()

    assert 'class="category-form-sticky"' in html
    assert 'class="category-form"' in html
    assert 'class="split-layout"' not in html

    form_start = html.index('<form method="post" class="category-form">')
    form_end = html.index("</form>", form_start)
    form_html = html[form_start:form_end]

    # The same field names must reach the route (logic is unchanged).
    for name in (
        "category", "margin_percent", "import_percent",
        "domestic_transport", "instalation", "default_extras",
        "warranty_percent", "service_percent", "traning", "other",
    ):
        assert f'name="{name}"' in form_html

    # Zarada % sits under the (now narrow) category-name field.
    identity_start = form_html.index('class="category-form-identity"')
    identity_end = form_html.index('class="category-form-actions"', identity_start)
    identity_html = form_html[identity_start:identity_end]
    assert identity_html.index('name="category"') < identity_html.index('name="margin_percent"')

    order = [
        "Transportni troškovi",
        "Uvoz %",
        "Domaći transport",
        "Troškovi instalacije",
        "Montaža",
        "Additional Costs",
        "Troškovi održavanja",
        "Garancija %",
        "Servis %",
        "Ostali troškovi",
        "Obuka",
        "Ostalo",
    ]
    positions = [form_html.index(text) for text in order]
    assert positions == sorted(positions)

    assert "Instalacija" not in html
    assert "<th scope=\"col\">Montaža</th>" in html

    form_pos = html.index('id="category_input"')
    table_pos = html.index('id="catTable"')
    assert form_pos < table_pos
