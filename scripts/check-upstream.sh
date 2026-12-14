#!/usr/bin/env bash
#
# Check that the files this fork vendors from upstream still match it, and
# report what upstream changed in those files since the pinned reference.
#
# The pinned reference is the "Upstream reference" line in FORK.md. Override it
# with UPSTREAM_SHA=<sha> for a one-off check against another commit.
#
# Exit codes: 0 = all vendored files match, 1 = drift, 2 = cannot check.

set -Eeuo pipefail

root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root_dir"

fork_md="FORK.md"
fetch_first=0

usage() {
    cat <<'EOF'
Usage: scripts/check-upstream.sh [--fetch]

Verifies that the vendored files (see FORK.md) are byte-identical to the pinned
upstream reference, and lists upstream commits that changed them since.

  --fetch    run `git fetch origin` first (best effort)
  -h, --help show this help

Set UPSTREAM_SHA=<sha> to check against a different upstream commit.
EOF
}

for arg in "$@"; do
    case "$arg" in
        --fetch) fetch_first=1 ;;
        -h|--help) usage; exit 0 ;;
        *)
            echo "error: unknown argument: $arg" >&2
            usage >&2
            exit 2
            ;;
    esac
done

sha="${UPSTREAM_SHA:-}"
if [ -z "$sha" ]; then
    if [ ! -f "$fork_md" ]; then
        echo "error: $fork_md not found; run this script from the repository" >&2
        exit 2
    fi
    sha="$(sed -n 's/^Upstream reference:.*`\([0-9a-f]\{40\}\)`.*/\1/p' "$fork_md" | head -n 1)"
fi

if [ -z "$sha" ]; then
    echo "error: no upstream reference found." >&2
    echo "       Expected a line in $fork_md shaped like:" >&2
    echo "       Upstream reference: \`<40 hex chars>\` (origin/main, YYYY-MM-DD)" >&2
    exit 2
fi

if [ "$fetch_first" -eq 1 ]; then
    if ! git fetch --quiet origin; then
        echo "warning: git fetch failed; checking against local refs only" >&2
    fi
fi

if ! git rev-parse --verify --quiet "${sha}^{commit}" >/dev/null; then
    echo "error: upstream commit $sha is not present locally (try --fetch)" >&2
    exit 2
fi

# Files this fork must not modify: see the "File ownership" table in FORK.md.
vendored=(
    backend/serialize_value.py
    backend/constraints-*.txt
)

status=0
echo "Upstream reference: $sha"
echo
echo "Vendored files (must match upstream byte-for-byte):"
for path in "${vendored[@]}"; do
    if [ ! -e "$path" ]; then
        printf '  MISSING  %s\n' "$path"
        status=1
        continue
    fi
    if git diff --quiet "$sha" -- "$path"; then
        printf '  ok       %s\n' "$path"
    else
        printf '  DRIFT    %s\n' "$path"
        status=1
    fi
done

echo
if git rev-parse --verify --quiet origin/main >/dev/null; then
    echo "Upstream commits after the reference that touch vendored files:"
    changed="$(git log --no-merges --format='  %h %s' "$sha..origin/main" -- "${vendored[@]}" || true)"
    if [ -n "$changed" ]; then
        printf '%s\n' "$changed"
        echo
        echo "  Re-read these before bumping the reference in $fork_md."
    else
        echo "  (none)"
    fi
else
    echo "note: origin/main is not available; skipped the upstream changelog check"
fi

if [ "$status" -ne 0 ]; then
    echo
    echo "FAIL: vendored files drifted from upstream. Either restore them or,"
    echo "      if the change is intentional, move the file out of the vendored"
    echo "      list in $fork_md and note why."
fi

exit "$status"
