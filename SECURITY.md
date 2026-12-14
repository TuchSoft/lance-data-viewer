# Security policy

## What this is

A **local, single-user, read-only** viewer for [Lance](https://lancedb.github.io/lance/)
datasets. It serves a web UI and a small HTTP API, and it is meant to be run on
your own machine or in a container you control.

## Threat model

- The server binds **`127.0.0.1` by default** (`HOST=0.0.0.0` is an explicit
  opt-in). Treat the port as trusted: there is no authentication, so whoever can
  reach it can read every dataset under `DATA_PATH`.
- **No authentication, sessions or cookies — by design.** Do not deploy this
  where untrusted users can reach it; put it behind a proxy that authenticates
  if you must.
- **Dataset content is untrusted input.** Values, column names and blob media
  come from files, and files come from anywhere: downloads, other people's
  pipelines, scraped data.
- The query surface is read-only, but the process can read files and reach the
  network through its dependencies. That is why the API must never build SQL
  from request text.

## Supported versions

`main` and the `latest` / `stable` container tags. The older `lancedb-*` tags
exist to read older data formats and get fixes on a best-effort basis only.

## Reporting a vulnerability

Please use **GitHub private vulnerability reporting** on this repository
(*Security → Report a vulnerability*). Do not open a public issue.

A useful report includes the version or tag, the smallest dataset or HTTP
request that reproduces it, and what you expected versus what happened. We aim
to acknowledge within a few days and to ship a fix — or a reasoned "out of
scope" — within 30 days.

## In scope

- A **malicious dataset** that achieves code execution in the viewer or escapes
  the page (stored/DOM XSS, injection through column names, path traversal).
- **Injection** of any kind reachable through the HTTP API (SQL, identifier,
  path, header).
- **Leaks** of host paths, credentials or datasets the user did not open.
- Bypasses of this repository's own escaping, redaction or request limits.

## Out of scope

- **No authentication**, or anyone who can reach the port reading everything.
  This is the documented design; see `FORK.md`, "Security posture".
- The service being exposed to the internet or the local network.
- `Access-Control-Allow-Origin: *`: the API is intentionally cross-origin
  readable and carries **no credentials** (`FORK.md` explains why).
- **Vulnerabilities in dependencies** — LanceDB, PyArrow, DuckDB, FastAPI, the
  vendored jQuery/DataTables/Select2. Report them upstream; this repository
  picks up fixes.
- Resource exhaustion of your own local instance, or limits you configure.
- Anything that requires the attacker to already run code as your user or to
  have write access to `DATA_PATH`.

## Hardening that is expected to stay in place

- SQL is built only from **schema-resolved identifiers** and **escaped
  literals** (`_quote_ident`, `_sql_literal` in `backend/app.py`, discussed in
  `FORK.md`).
- Dataset values and column names are **HTML-escaped** before reaching the DOM,
  and the CSP is `script-src 'self'` with `frame-ancestors 'none'`.
- Loopback bind by default; datatables page size capped; non-finite floats
  serialised as `null`; error text scrubbed of host paths and SQL echoes.
- `backend/tests` runs in CI, including browser tests against hostile fixture
  datasets.
- `scripts/check-upstream.sh` keeps the vendored files byte-identical to
  upstream. Run it before a release.
