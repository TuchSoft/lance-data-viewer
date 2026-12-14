"""The DataTables endpoint answers and pages correctly.

Regression guard for the DuckDB result API: `con.execute(...).arrow()` was
removed in duckdb 2.x, which made every request to this endpoint fail.
"""


def test_baseline_request(client, dt):
    response = client.post("/datasets/victim/datatables", json=dt())
    assert response.status_code == 200

    body = response.json()
    assert "error" not in body
    assert body["draw"] == 1
    assert body["recordsTotal"] == 2
    assert body["recordsFiltered"] == 2
    assert [row["id"] for row in body["data"]] == [1, 2]


def test_ordering_and_pagination(client, dt):
    desc = client.post(
        "/datasets/victim/datatables", json=dt(order=[{"column": 0, "dir": "desc"}])
    ).json()
    assert [row["id"] for row in desc["data"]] == [2, 1]

    page = client.post(
        "/datasets/victim/datatables",
        json=dt(order=[{"column": 0, "dir": "asc"}], start=1, length=1),
    ).json()
    assert [row["id"] for row in page["data"]] == [2]


def test_global_search(client, dt):
    body = client.post(
        "/datasets/victim/datatables", json=dt(global_search="second")
    ).json()
    assert [row["id"] for row in body["data"]] == [2]
