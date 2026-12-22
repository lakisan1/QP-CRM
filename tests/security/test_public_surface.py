"""Headers and crawl controls for the unauthenticated login surface."""

from qp_crm.main import app


def test_login_response_has_basic_security_headers():
    response = app.test_client().get("/login")
    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "same-origin"
    assert "noindex" in response.headers["X-Robots-Tag"]
    assert "camera=()" in response.headers["Permissions-Policy"]


def test_robots_txt_disallows_crawling():
    response = app.test_client().get("/robots.txt")
    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    assert "Disallow: /" in response.get_data(as_text=True)
