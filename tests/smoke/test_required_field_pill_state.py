"""Required-field pills are red only while their control is empty.

The shared field-titles script wraps every required label at runtime and
also marks filled controls with .is-filled, so forms such as Add/Edit
Product match the price form's filled-label treatment.
"""
from pathlib import Path

from qp_crm.shared.config import STATIC_DIR


def test_required_pills_get_filled_state_and_neutral_style():
    js = Path(STATIC_DIR, "js", "field-titles.js").read_text()
    css = Path(STATIC_DIR, "css", "main.css").read_text()

    assert "function syncFilledRequiredTitles()" in js
    assert "pill.classList.toggle('is-filled'" in js
    assert "document.addEventListener('input', syncFilledRequiredTitles, true);" in js
    assert "document.addEventListener('change', syncFilledRequiredTitles, true);" in js
    assert ".field-title.is-filled {" in css
    assert "background-color: var(--bg-input);" in css
