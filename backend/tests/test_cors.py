"""CORS must stay permissive for the local UI without implying credentials.

`allow_origins=["*"]` together with `allow_credentials=True` makes Starlette
reflect whatever Origin arrives, so any website could read every dataset.
"""

FOREIGN_ORIGIN = "https://evil.example"


def test_origin_is_not_reflected(client):
    response = client.get("/datasets", headers={"Origin": FOREIGN_ORIGIN})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in response.headers


def test_preflight_does_not_offer_credentials(client):
    response = client.options(
        "/datasets/victim/datatables",
        headers={
            "Origin": FOREIGN_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in response.headers
    assert "POST" in response.headers["access-control-allow-methods"]


def test_datatables_post_is_still_reachable(client, dt):
    """The UI posts cross-origin-ish to the same host; keep that working."""
    response = client.post(
        "/datasets/victim/datatables",
        json=dt(),
        headers={"Origin": FOREIGN_ORIGIN, "Content-Type": "application/json"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
