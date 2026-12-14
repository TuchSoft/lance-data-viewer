"""Internal failure text must not be echoed to the client.

DuckDB errors carried absolute paths and the offending SQL (which included
whatever the user had typed); a missing key surfaced as a bare KeyError repr.
"""


def test_datatables_error_is_redacted(client, dt, monkeypatch, app, caplog):
    def boom(con, query):
        raise RuntimeError(
            "IO Error: /Users/someone/data/secret.lance: bytes 0-42 corrupt\n\n"
            "LINE 1: SELECT * FROM dataset WHERE x = 'private'"
        )

    monkeypatch.setattr(app, "_execute_arrow", boom)
    caplog.set_level("ERROR", logger="app")

    body = client.post("/datasets/victim/datatables", json=dt()).json()

    assert body["data"] == []
    assert "error" in body
    assert "/Users/someone" not in body["error"]
    assert "LINE 1" not in body["error"]
    assert "bytes 0-42 corrupt" in body["error"]  # the useful part survives
    # The detail is still available to whoever runs the tool.
    assert any("/Users/someone" in r.getMessage() for r in caplog.records)


def test_safe_error_detail(app):
    detail = app._safe_error_detail(
        RuntimeError(
            "IO Error: /Users/someone/data/secret.lance: bad footer\n\n"
            "LINE 1: SELECT * FROM dataset WHERE x = 'private'"
        )
    )
    assert detail.startswith("IO Error:")
    assert "/Users/someone" not in detail
    assert "LINE 1" not in detail
    assert len(detail) <= 200


def test_rows_endpoint_stays_generic_on_failure(client, monkeypatch, app):
    def boom():
        raise RuntimeError("IO Error: /Users/someone/data/secret.lance: bad footer")

    class BoomConnection:
        def open_table(self, name):
            boom()

    monkeypatch.setattr(app, "get_lance_connection", BoomConnection)
    response = client.get("/datasets/victim/rows?limit=1")

    assert response.status_code == 500
    assert "/Users/someone" not in response.text
