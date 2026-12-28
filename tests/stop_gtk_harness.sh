#!/usr/bin/env bash
# Stop only harness instances launched by run_gtk_harness.sh.
set -uo pipefail
RUNDIR="${1:-${AGENT_TEST_RUNDIR:-/tmp/hybrid-agent-test}}"
for f in "$RUNDIR"/pid-*; do
  [ -e "$f" ] || continue
  pid=$(cat "$f" 2>/dev/null || true)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && grep -q "gtk_harness_app.py" "/proc/$pid/cmdline" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
  fi
  rm -f "$f"
done
exit 0
