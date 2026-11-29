#!/usr/bin/env bash
# Prove both audit gates' threshold with fixture reports, so a clean lockfile still shows the gate works:
#   critical fixture -> the gate fails (and names the critical finding)
#   high fixture     -> the gate passes
#   real lockfile    -> the gate passes
# Python: ci/audit/uv_audit_gate.py on uv audit reports (registry-service is the real one).
# Frontend: the real `npm audit --audit-level=critical`, fed a fixture advisory report by fake_npm_registry.py.
# Nothing is added to uv.lock or package-lock.json. Needs uv, npm and network (OSV, GitHub, npm registry).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
FIXTURES="$HERE/fixtures"
PY=(uv run --no-project --quiet python)
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
failures=0

# expect NAME WANT_EXIT MUST_PRINT (or "") COMMAND...
expect() {
  local name=$1 want=$2 must=$3; shift 3
  local got=0
  echo; echo "==> $name (want exit $want)"
  "$@" > "$WORK/out" 2>&1 || got=$?
  cat "$WORK/out"
  # A crash also exits non-zero; the critical case only counts if the gate says why it failed.
  if [ "$got" -eq "$want" ] && { [ -z "$must" ] || grep -qF -- "$must" "$WORK/out"; }; then
    echo "--> ok: exit $got"
  else
    echo "--> WRONG: exit $got${must:+, expected output containing '$must'}" >&2
    failures=$((failures + 1))
  fi
}

# --- Python gate (registry-service) ---
expect "uv gate, critical fixture" 1 "FAIL: critical: GHSA-x8q7-6c7m-52gw" \
  "${PY[@]}" "$HERE/uv_audit_gate.py" "$FIXTURES/uv-audit-critical.json"
expect "uv gate, high fixture" 0 "0 critical" \
  "${PY[@]}" "$HERE/uv_audit_gate.py" "$FIXTURES/uv-audit-high.json"

status=0
(cd "$ROOT/services/registry-service" &&
  uv audit --locked --preview-features audit-command,json-output --output-format json) > "$WORK/registry.json" || status=$?
[ "$status" -le 1 ] || { echo "uv audit failed (exit $status)" >&2; exit 2; }  # 1 only means it found something
expect "uv gate, real registry-service report" 0 "" \
  "${PY[@]}" "$HERE/uv_audit_gate.py" "$WORK/registry.json"

# --- Frontend gate: npm audit --audit-level=critical ---
# The real package.json and lockfile in a scratch folder, so npm reads them without node_modules.
mkdir "$WORK/frontend"
cp "$ROOT/services/frontend/package.json" "$ROOT/services/frontend/package-lock.json" "$WORK/frontend/"

npm_audit_with() {
  local fixture=$1 port pid
  "${PY[@]}" "$HERE/fake_npm_registry.py" "$fixture" > "$WORK/port" &
  pid=$!
  for _ in $(seq 1 50); do [ -s "$WORK/port" ] && break; sleep 0.1; done
  port=$(cat "$WORK/port")
  # A fresh cache each time: npm caches advisory answers and would replay the previous fixture.
  local code=0
  (cd "$WORK/frontend" && npm audit --audit-level=critical --registry "http://127.0.0.1:$port/" \
    --cache "$(mktemp -d "$WORK/npm-cache.XXXX")") || code=$?
  kill "$pid"; wait "$pid" 2>/dev/null || true
  : > "$WORK/port"
  return "$code"
}

expect "npm gate, critical fixture" 1 "Severity: critical" \
  npm_audit_with "$FIXTURES/npm-advisories-critical.json"
expect "npm gate, high fixture" 0 "Severity: high" \
  npm_audit_with "$FIXTURES/npm-advisories-high.json"
expect "npm gate, real frontend lockfile" 0 "" \
  bash -c "cd '$WORK/frontend' && npm audit --audit-level=critical --cache '$(mktemp -d "$WORK/npm-cache.XXXX")'"

echo
if [ "$failures" -ne 0 ]; then
  echo "$failures gate check(s) wrong" >&2
  exit 1
fi
echo "All gate checks behaved as expected"
