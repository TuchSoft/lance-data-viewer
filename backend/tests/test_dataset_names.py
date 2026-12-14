"""Dataset names may contain periods, but nothing else filesystem-shaped."""

import pytest


def test_dotted_dataset_is_listed(client):
    body = client.get("/datasets").json()
    assert "dotted.v2" in body["datasets"]


def test_dotted_dataset_is_browsable(client):
    assert client.get("/datasets/dotted.v2/schema").status_code == 200
    assert client.get("/datasets/dotted.v2/rows?limit=1").status_code == 200


@pytest.mark.parametrize("name", ["..", "%2E%2E", ".hidden", "a%2Fb", "victim%00x"])
def test_path_shaped_names_are_still_rejected(client, name):
    response = client.get(f"/datasets/{name}/schema")
    assert response.status_code in (400, 404)
    if response.status_code == 400:
        assert response.json()["detail"] == "Invalid dataset name"


def test_validation_function(app):
    assert app.validate_dataset_name("dotted.v2")
    assert app.validate_dataset_name("plain_name-1")
    assert not app.validate_dataset_name("..")
    assert not app.validate_dataset_name(".hidden")
    assert not app.validate_dataset_name("has/slash")
    assert not app.validate_dataset_name("has\\backslash")
    assert not app.validate_dataset_name("")
    assert not app.validate_dataset_name("x" * 101)
