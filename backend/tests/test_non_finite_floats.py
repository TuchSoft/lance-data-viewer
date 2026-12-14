"""NaN and Infinity are valid Arrow but not valid JSON.

A single such value used to fail the whole response with
`ValueError: Out of range float values are not JSON compliant`, i.e. HTTP 500
for the entire table.
"""


def test_rows_with_non_finite_floats(client):
    response = client.get("/datasets/floats/rows?limit=5")
    assert response.status_code == 200

    body = response.json()
    assert body["total"] == 1
    assert body["rows"] == [{"id": 1, "nan": None, "inf": None}]


def test_datatables_with_non_finite_floats(client, dt):
    response = client.post("/datasets/floats/datatables", json=dt(column="nan"))
    assert response.status_code == 200

    body = response.json()
    assert "error" not in body, body.get("error")
    assert body["data"] == [{"id": 1, "nan": None, "inf": None}]
