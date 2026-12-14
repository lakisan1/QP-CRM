"""Brands page layout: add/edit form above the table, sticky."""

import pytest

from conftest import login_client
from qp_crm.main import app


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def test_brand_form_is_above_table_and_sticky(client):
    html = client.get("/pricing/brands").data.decode()

    assert 'class="brand-form-sticky"' in html
    assert 'class="brand-form-inline"' in html
    assert 'class="split-layout"' not in html

    form_pos = html.index('id="brand_name"')
    table_pos = html.index('id="brandTable"')
    assert form_pos < table_pos
