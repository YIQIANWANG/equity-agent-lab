#!/bin/sh
# Run from the project root after building frontend/dist.
set -eu
mkdir -p tmp
export TMPDIR="$(mktemp -d "$PWD/tmp/browser-XXXXXX")"
export PYTHONDONTWRITEBYTECODE=1
export npm_config_cache="$TMPDIR/npm"
export NODE_PATH="$TMPDIR/ui/node_modules"
export PLAYWRIGHT_BROWSERS_PATH="$TMPDIR/browsers"
fixture=''
cleanup() {
    if [ -n "$fixture" ]; then
        kill "$fixture" 2>/dev/null || true
        wait "$fixture" 2>/dev/null || true
    fi
    rm -rf "$TMPDIR"
}
trap cleanup EXIT
npm install --no-fund --no-audit --prefix "$TMPDIR/ui" playwright@1.56.1
if [ -z "${CHROME:-}" ]; then
    "$TMPDIR/ui/node_modules/.bin/playwright" install --only-shell chromium
fi
PYTHONPATH=. .venv/bin/python -B tests/workbench_server.py &
fixture=$!
i=0
until curl -fs http://127.0.0.1:18765/api/bootstrap >/dev/null; do
    i=$((i+1))
    if [ "$i" -gt 60 ]; then exit 1; fi
    sleep .1
done
kill -0 "$fixture"
node tests/browser.cjs
