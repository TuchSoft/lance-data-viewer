"""Blocking work must not run on the event loop, and pages must be bounded.

Every handler does synchronous Lance/DuckDB work. Declared `async def`, they
occupied the single event loop, so one slow request stalled the whole server
(an injected read_text() to the app's own port deadlocked it outright).
"""

import inspect


def test_handlers_run_in_the_threadpool(app):
    """FastAPI offloads plain `def` endpoints; coroutine functions it does not."""
    for endpoint in (
        app.list_datasets,
        app.get_dataset_schema,
        app.get_dataset_columns,
        app.get_dataset_rows,
        app.get_vector_preview,
        app.get_datatables_data,
    ):
        assert not inspect.iscoroutinefunction(endpoint), endpoint.__name__


def test_rows_limit_must_be_non_negative(client):
    assert client.get("/datasets/victim/rows?limit=-5").status_code == 422
    assert client.get("/datasets/victim/rows?limit=0").status_code == 200
    assert client.get("/datasets/victim/rows?limit=999").status_code == 422


def test_datatables_negative_start_is_rejected(client, dt):
    response = client.post("/datasets/victim/datatables", json=dt(start=-10))
    assert response.status_code == 422


def test_datatables_page_size_is_capped(client, dt, caplog, app):
    caplog.set_level("INFO", logger="app")
    client.post("/datasets/victim/datatables", json=dt(length=-1))
    client.post("/datasets/victim/datatables", json=dt(length=10**9))

    queries = [r.getMessage() for r in caplog.records if "Executing data query" in r.getMessage()]
    assert queries, "no query was logged"
    assert all(f"LIMIT {app.MAX_DATATABLES_LENGTH}" in q for q in queries), queries
