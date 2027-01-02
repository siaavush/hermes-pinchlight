#!/usr/bin/env bash
# Runs the browser tests in parallel, each against its own scratch gateway. Needs HERMES_SRC, a prepared
# Hermes checkout, and `npx playwright install chromium` in web/. Pass suite names to run only those.
set -uo pipefail
cd "$(dirname "$0")/.."
suites=("$@")
[ $# -gt 0 ] || suites=(assistant:connection assistant:talking assistant:working assistant:timing reading webmcp idle)
out="$(mktemp -d)"
stacks=()
cleanup() {
  [ ${#stacks[@]} -eq 0 ] || { kill "${stacks[@]}"; wait "${stacks[@]}"; } 2>/dev/null
  rm -rf "$out"
}
trap cleanup EXIT

run() { # suite
  local info="$out/$1.json"
  SECONDS=0
  timeout 120 bash -c "until [ -s '$info' ]; do sleep 0.5; done" || { echo "$1: the gateway did not start"; return 1; }
  (cd web && STACK_INFO="$info" PART="${1#*:}" timeout 400 node "e2e/${1%%:*}.e2e.mjs")
  local result=$?
  echo "(${SECONDS} s)"
  return $result
}

port="${PORT:-8670}"
tests=()
for suite in "${suites[@]}"; do
  idle=30
  [ "$suite" = idle ] && idle=0.1
  "$HERMES_SRC/.venv/bin/python" tests/stack.py --port "$port" --idle-minutes "$idle" --info "$out/$suite.json" \
    >"$out/$suite.stack.log" 2>&1 &
  stacks+=($!)
  run "$suite" >"$out/$suite.log" 2>&1 &
  tests+=($!)
  port=$((port + 1))
done
status=0
for i in "${!tests[@]}"; do
  wait "${tests[$i]}" && result=passed || { result=FAILED; status=1; }
  echo "== ${suites[$i]}: $result"
  cat "$out/${suites[$i]}.log"
  [ $result = passed ] || tail -n 40 "$out/${suites[$i]}.stack.log"
done
exit $status
