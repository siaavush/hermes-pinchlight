#!/usr/bin/env bash
# Runs the real-gateway tests in three parallel parts. Needs HERMES_SRC, a prepared Hermes checkout.
set -uo pipefail
cd "$(dirname "$0")/.."
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
parts=("answer or recording or sessions or stop" "camera or attached or location or image" "approval or question_from or failure or doctor or setup_command")
pids=()
for i in "${!parts[@]}"; do
  "$HERMES_SRC/.venv/bin/python" -m pytest -q tests/test_gateway.py -k "${parts[$i]}" --basetemp="$out/$i" >"$out/$i.log" 2>&1 &
  pids+=($!)
done
status=0
for i in "${!pids[@]}"; do
  wait "${pids[$i]}" || status=1
  tail -n "${LINES_SHOWN:-60}" "$out/$i.log"
done
exit $status
