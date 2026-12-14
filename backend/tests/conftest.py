"""Shared fixtures for the backend test suite.

The app reads DATA_PATH once at import time, so the environment is prepared
here, before any test module imports `app`. Every test runs against the same
fixture datasets, built once into a temporary directory.
"""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DATA_DIR = Path(tempfile.mkdtemp(prefix="lance-viewer-tests-"))
atexit.register(shutil.rmtree, DATA_DIR, ignore_errors=True)
os.environ["DATA_PATH"] = str(DATA_DIR)

# Payloads used by the XSS tests: the frontend must never turn these into DOM.
SHORT_XSS = "<svg/onload=window.__pwned=1>"
LONG_XSS = '<img src=x onerror="window.__long=1">' + "-pad" * 14


def _seed() -> None:
    import lancedb

    db = lancedb.connect(str(DATA_DIR))
    db.create_table(
        "victim",
        data=[
            {
                "id": 1,
                "label": LONG_XSS,
                "short": SHORT_XSS,
                "quoted": "O'Brien",
                "score": 1.5,
            },
            {"id": 2, "label": "second", "short": "plain", "quoted": "x", "score": 2.5},
        ],
        mode="overwrite",
    )
    db.create_table("images", data=[{"id": 1, "label": "real row", "score": 9.9}], mode="overwrite")
    db.create_table("dotted.v2", data=[{"id": 1}], mode="overwrite")
    db.create_table(
        "mixed",
        data=[{"id": 1, 'we"ird': "v1", "blob": "A" * 600, "vec": [0.1, 0.2, 0.3]}],
        mode="overwrite",
    )
    db.create_table(
        "floats",
        data=[{"id": 1, "nan": float("nan"), "inf": float("inf")}],
        mode="overwrite",
    )


_seed()

import app as app_module  # noqa: E402  (needs DATA_PATH and sys.path above)


@pytest.fixture(scope="session")
def app():
    return app_module


@pytest.fixture(scope="session")
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app.app) as test_client:
        yield test_client


@pytest.fixture()
def dt():
    """DataTables request payload builder."""

    def build(
        column: str = "label",
        value: str = "",
        *,
        searchable: bool = True,
        global_search: str = "",
        order=None,
        search_builder=None,
        start: int = 0,
        length: int = 50,
    ) -> dict:
        return {
            "draw": 1,
            "start": start,
            "length": length,
            "search": {"value": global_search},
            "order": order or [],
            "searchBuilder": search_builder,
            "columns": [
                {
                    "data": column,
                    "name": column,
                    "searchable": searchable,
                    "search": {"value": value},
                }
            ],
        }

    return build
