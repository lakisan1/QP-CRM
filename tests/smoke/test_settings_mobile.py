"""Settings page must share the app's mobile behaviour (user report 2026-12-13).

The page looked bigger on a phone and the shared header behaved differently
because it carried its own viewport meta and Inter webfont; every other app
page renders with main.css and the system font stack. This pins the shared
setup so the difference cannot come back.
"""
from qp_crm.main import app


def test_settings_uses_the_shared_css_and_no_local_viewport():
    client = app.test_client()
    response = client.get("/settings/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "css/main.css" in html
    assert 'name="viewport"' not in html
    assert "fonts.googleapis.com" not in html
    # full-width content like the other sub-apps (no narrow 600px column)
    assert "max-width: 600px" not in html
