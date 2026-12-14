"""A table called `images` is just a table.

The fork hardcoded a schema-only response for any dataset with that name, so a
healthy table was replaced by a synthetic "corrupted" row and could not be
paged, filtered or inspected.
"""


def test_images_dataset_returns_real_rows(client):
    response = client.get("/datasets/images/rows?limit=5")
    assert response.status_code == 200

    body = response.json()
    assert body["total"] == 1
    assert body["rows"] == [{"id": 1, "label": "real row", "score": 9.9}]


def test_images_dataset_honours_pagination(client):
    body = client.get("/datasets/images/rows?limit=5&offset=1").json()
    assert body["rows"] == []


def test_images_dataset_is_filterable(client, dt):
    body = client.post("/datasets/images/datatables", json=dt(column="label")).json()
    assert "error" not in body, body.get("error")
    assert body["recordsTotal"] == 1
    assert [row["id"] for row in body["data"]] == [1]
