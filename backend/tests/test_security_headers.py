"""Defence in depth for the HTML surface: CSP, nosniff, no referrer, no framing.

All scripts and styles are vendored locally, so a strict CSP costs nothing.
Media previews use data: URLs, which the policy has to allow explicitly.
"""


def _headers(response):
    return {name.lower(): value for name, value in response.headers.items()}


def test_html_response_has_security_headers(client):
    headers = _headers(client.get("/"))
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"

    csp = headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "img-src 'self' data:" in csp
    assert "media-src 'self' data:" in csp


def test_api_response_has_security_headers(client):
    headers = _headers(client.get("/datasets"))
    assert headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" in headers
