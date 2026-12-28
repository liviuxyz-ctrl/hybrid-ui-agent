#!/usr/bin/env bash
set -uo pipefail
if [ -f /tmp/sway-ci.pid ]; then
  pid=$(cat /tmp/sway-ci.pid 2>/dev/null || true)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && grep -q "sway" "/proc/$pid/cmdline" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
  fi
  rm -f /tmp/sway-ci.pid
fi
exit 0
