# Fork notes: TuchSoft "enhanced" fork

Fork of [lance-format/lance-data-viewer](https://github.com/lance-format/lance-data-viewer),
maintained at <https://github.com/TuchSoft/lance-data-viewer>.

Upstream reference: `7ba181df48611f967335e53000ff91d526c99c30` (origin/main, 2026-09-01)

The line above is machine-read by `scripts/check-upstream.sh`. Keep its exact
shape (`Upstream reference: \`<40 hex chars>\``) if you edit this file.

## What this fork adds

The "enhanced" layer, all of it in code upstream does not have:

- **Server-side table** — DataTables 2.3.7 (with SearchBuilder, colReorder,
  date) rendering pages, sorting and filtering on the server.
- **DuckDB query layer** — `POST /datasets/{dataset_name}/datatables` registers
  the Lance dataset with DuckDB and builds the `WHERE` / `ORDER BY` / `LIMIT`
  server-side.
- **URL parameters and reference links** — `?dataset=name&column=value` applies
  filters on load; `{"type": "reference"}` values render as links to the
  referenced dataset.
- **Inline media preview** — image/audio/video columns render in the table.

## Why this fork will not track upstream

Not a matter of effort: upstream has decided against this direction in writing.
`CONTRIBUTING.md` on upstream lists "load-bearing" constraints and this fork
violates three of them directly:

| Upstream constraint | This fork |
| --- | --- |
| "GET-only, stateless API … proposals that introduce POST endpoints, server-side query state, or filtering that accepts raw SQL from the client" | `POST /datatables`, server-side filtering |
| "No metadata database … the viewer does not maintain a separate SQLite, DuckDB, or Redis" | DuckDB is the query engine |
| "Vanilla JS, no build step … proposals to introduce … jQuery … fall under this constraint" | DataTables/jQuery/Select2 vendored in `web/vanilla/vendor/` |

Upstream points to **issue #39 (jQuery + DataTables + DuckDB)** as the prior
discussion of why that direction does not fit. So merging or rebasing onto
upstream is not a strategy that will ever converge — only selective, manual
porting is possible.

Measured at the reference commit (`git rev-list --no-merges --count`):
46 upstream non-merge commits since the merge-base `3b6d593`, of which **17
touch `backend/app.py` or `web/vanilla/app.js`** (both rewritten here, porting
is manual) and **29 touch other files** (portable).

## File ownership

| Set | Files | Rule |
| --- | --- | --- |
| **Vendored** | `backend/serialize_value.py`, `backend/constraints-*.txt` | Must match upstream byte-for-byte. Enforced by `scripts/check-upstream.sh`. |
| **Fork-owned** | everything else, notably `backend/app.py`, `web/vanilla/**`, `docker/**`, `backend/requirements.txt`, `scripts/**`, `README.md` | May diverge freely. Upstream fixes here are ported by hand, or deliberately ignored. |

`serialize_value.py` is the reason this distinction exists: it parses untrusted
binary column values and is the most security-sensitive shared module. Keeping
it identical is how this fork inherits upstream's media hardening
(`cd665ef` BMP/ID3 signature checks, `432696d` MPEG/ISO signatures,
`8d99d85` inline size cap, `0546cf9` UTF-8 decoding).

Known divergences in fork-owned files, and why:

- `backend/requirements.txt` / `pyproject.toml` — adds `duckdb`, `pylance`,
  `packaging` for the query layer.
- `backend/app.py` — the `/datatables` endpoint plus `duckdb` usage; upstream
  has no SQL and no POST.
- `web/vanilla/app.js` — data layer replaced by DataTables; the manual
  `renderTable` path is gone.
- `docker/entrypoint.sh` — no `PORT` support (upstream `769df9b`) and no
  null-safe `DATA_PATH` check. Open item, low priority.
- `VERSION` — `0.4.0` is the fork version and is **not** comparable with
  upstream's (`0.3.1`); the two version lines are independent.
- `scripts/download_web_deps.sh`, `scripts/make-demo-dataset.py` — kept here,
  removed upstream.

## Security posture

Upstream's stance, which this fork inherits: **no authentication**, deploy on
localhost or behind a reverse proxy that terminates auth (`CONTRIBUTING.md`,
"No in-app authentication").

This fork makes that requirement stricter. Upstream's API is read-only GET; this
fork adds a POST endpoint that composes and executes SQL. Consequences that must
hold for any deployment:

- The standalone server binds `127.0.0.1` by default (`HOST=0.0.0.0` is an
explicit opt-in) and the README publishes Docker on `127.0.0.1` too. Never
expose the container beyond localhost / an authenticating proxy.
- No upstream security fix will ever land on the fork-owned paths. The datatable
  layer is this fork's own attack surface; `backend/tests` now covers it
  (`test_datatables_sqli.py`, `test_frontend_xss.py`, `test_request_limits.py`,
  ...), including the browser-side rendering paths. Keep that suite green.
- SQL is never built from request text: column names are resolved against the
  live schema and values are escaped as literals (`_quote_ident`,
  `_sql_literal`). Anything that touches `con.execute` must go through those.
- Dataset content is untrusted: the frontend escapes every interpolated value
  (`escapeHtml`) and a strict CSP (`script-src 'self'`) is applied.
- Upstream security commits and their status here:
  - `10cd7ff` "render frontend content with safe DOM APIs" — reimplemented as
    `escapeHtml` in the fork's `app.js`.
  - `4e54f61` "ignore stale frontend responses" — still deferred; the data path
    is DataTables ajax rather than a page fetch, so a request counter is needed.

## Syncing from upstream

Upstream is a reference, not a parent. Recommended cadence: monthly, or before
any release.

```bash
# 1. See what is new in the files we still share.
git fetch origin
git log --no-merges --oneline 7ba181df48611f967335e53000ff91d526c99c30..origin/main -- \
  backend/serialize_value.py backend/constraints-*.txt docker/ backend/requirements.txt scripts/ .github/

# 2. Check for LanceDB API deprecations, which upstream hits before we do
#    (historically: table_names() -> list_tables(), take_offsets, to_lance).
git log --no-merges --oneline 7ba181df48611f967335e53000ff91d526c99c30..origin/main -- backend/app.py

# 3. Verify the vendored files have not drifted (and whether upstream changed them).
./scripts/check-upstream.sh --fetch

# 4. Re-read upstream's design constraints before porting anything large.
git show origin/main:CONTRIBUTING.md
```

Port what applies by hand and ignore the frontend rewrites. Do not attempt a
merge, a rebase, or `git cherry-pick` of `app.js`/`app.py` commits: both files
are rewritten here and every such pick conflicts across hundreds of lines.

After reviewing a new upstream state, bump the SHA in the line at the top of
this file and record anything absorbed or consciously skipped below.

## Divergence log

| Date | Upstream commit | Decision |
| --- | --- | --- |
| 2026-12-14 | `cd665ef`, `432696d`, `8d99d85`, `0546cf9` | Absorbed — `serialize_value.py` is byte-identical to upstream. |
| 2026-12-14 | `cd3d22e` (`list_tables()`), `d83e2ec` (`take_offsets` pagination) | Absorbed in the fork's own `app.py`. |
| 2026-12-14 | `a739fb4`, `c2a2983` (FastAPI 0.141.1, package pins) | Absorbed in `requirements.txt`. |
| 2026-12-14 | `4fe4268` (FixedSizeList vectors, nested schemas, text wrapping) | Reimplemented in the fork as `5b3980b`, `19b0dcc`, `83ba9d3`; not cherry-picked. |
| 2026-12-14 | `10cd7ff` (safe DOM APIs), `4e54f61` (stale responses) | Deliberately deferred — conflicts with the DataTables frontend; to be reimplemented manually. |
| 2026-12-14 | `298e964` (blob visualization) | Serializer half inherited via `serialize_value.py`; UI half superseded by the fork's own media preview (`aba9956`). |
| 2026-12-14 | — | Security hardening pass on fork-owned paths: escaped/composed SQL, HTML escaping for dataset content, CORS credentials off, loopback-by-default bind, threadpool handlers with a page cap, non-finite float handling, security headers, and a regression suite in `backend/tests`. |
| 2026-12-14 | `d1f6fba` (IO optimization), `docker/Dockerfile.legacy*` | Skipped — the fork has its own pagination and a single Dockerfile. |
