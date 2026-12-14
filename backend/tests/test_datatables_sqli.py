"""Every client-supplied value and identifier must stay a value/identifier.

These are the payloads from the audit. They are asserted to be inert: no
boolean bypass, no second statement, no file read, no file write, no SSRF.
"""


def _rows(response):
    body = response.json()
    assert "error" not in body, body["error"]
    return body["data"]


def test_apostrophe_in_value_is_a_literal(client, dt):
    """'O'Brien' is data, not syntax, and still matches the row it names."""
    body = client.post(
        "/datasets/victim/datatables", json=dt(column="quoted", value="O'Brien")
    ).json()
    assert "error" not in body, body["error"]
    assert [row["id"] for row in body["data"]] == [1]


def test_boolean_bypass_is_neutralised(client, dt):
    """A search that matches nothing cannot be turned into 'match everything'."""
    body = client.post(
        "/datasets/victim/datatables", json=dt(column="short", value="zzz' OR 1=1 -- ")
    ).json()
    assert "error" not in body, body["error"]
    assert body["data"] == []
    assert body["recordsFiltered"] == 0


def test_column_name_identifier_injection_is_neutralised(client, dt, tmp_path):
    target = tmp_path / "column-injection.csv"
    payload = dt(
        column=f'label" AS VARCHAR) ILIKE \'%\' OR 1=1 ; COPY (SELECT 1) TO \'{target}\' -- '
    )
    body = client.post("/datasets/victim/datatables", json=payload).json()
    assert "error" not in body, body["error"]
    assert not target.exists()


def test_order_by_identifier_injection_is_neutralised(client, dt, tmp_path):
    target = tmp_path / "order-injection.csv"
    payload = dt(column=f'label" ; COPY (SELECT 1) TO \'{target}\' -- ', searchable=False)
    payload["order"] = [{"column": 0, "dir": "asc"}]
    body = client.post("/datasets/victim/datatables", json=payload).json()
    assert "error" not in body, body["error"]
    assert not target.exists()


def test_file_read_payload_is_neutralised(client, dt):
    """read_text() must never reach the query because the value is a literal."""
    body = client.post(
        "/datasets/victim/datatables",
        json=dt(
            global_search=(
                "' OR 1=0) UNION ALL SELECT 1, content, '', '', 0.0 "
                "FROM (SELECT content FROM read_text('/etc/hosts') LIMIT 1) "
                "AS t(content) -- "
            )
        ),
    ).json()
    assert "error" not in body, body["error"]
    assert body["data"] == []


def test_stacked_statement_is_neutralised(client, dt, tmp_path):
    target = tmp_path / "stacked.csv"
    value = (
        "zzz' OR 1=1 OR 'a'='a%' ; COPY (SELECT 'pwned') TO '"
        + str(target)
        + "' ; SELECT 1=1 OR 'a'='a"
    )
    body = client.post("/datasets/victim/datatables", json=dt(value=value)).json()
    assert "error" not in body, body["error"]
    assert body["data"] == []
    assert not target.exists()


def test_ssrf_payload_is_neutralised(client, dt):
    """DuckDB/httpfs must not be asked to fetch a URL on the client's behalf."""
    body = client.post(
        "/datasets/victim/datatables",
        json=dt(
            value=(
                "zzz' OR (SELECT count(*) FROM read_text('http://169.254.169.254/')) > 0 -- "
            )
        ),
    ).json()
    assert "error" not in body, body["error"]
    assert body["data"] == []


def test_search_builder_values_are_literals(client, dt):
    payload = dt(
        search_builder={
            "logic": "AND",
            "criteria": [
                {"condition": "=", "data": "quoted", "origData": "quoted", "value": ["O'Brien"]}
            ],
        }
    )
    body = client.post("/datasets/victim/datatables", json=payload).json()
    assert "error" not in body, body["error"]
    assert [row["id"] for row in body["data"]] == [1]


def test_search_builder_logic_and_condition_are_allow_listed(client, dt):
    """The AND/OR joiner was interpolated unvalidated; it is now allow-listed."""
    payload = dt(
        search_builder={
            "logic": "AND) OR (1=1",
            "criteria": [
                {"condition": "=", "data": "short", "origData": "short", "value": ["nomatch"]}
            ],
        }
    )
    body = client.post("/datasets/victim/datatables", json=payload).json()
    assert "error" not in body, body["error"]
    assert body["data"] == []


def test_search_builder_unknown_column_is_ignored(client, dt):
    """Unknown identifiers are dropped instead of being pasted into the query."""
    payload = dt(
        search_builder={
            "logic": "AND",
            "criteria": [
                {"condition": "=", "data": "nope\" OR 1=1 --", "origData": "nope\" OR 1=1 --",
                 "value": ["x"]}
            ],
        }
    )
    body = client.post("/datasets/victim/datatables", json=payload).json()
    assert "error" not in body, body["error"]
    assert body["recordsFiltered"] == 2
