#!/usr/bin/env bash
# Launch the real GTK3 harness under a chosen GDK backend and wait for READY.
# usage: run_gtk_harness.sh x11|wayland [rundir]
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="${1:-x11}"
RUNDIR="${2:-${AGENT_TEST_RUNDIR:-/tmp/hybrid-agent-test}}"
mkdir -p "$RUNDIR"
READY="$RUNDIR/ready-$BACKEND.json"
LOG="$RUNDIR/app-$BACKEND.log"
PIDFILE="$RUNDIR/pid-$BACKEND"

# Activate the session AT-SPI bus. On this Ubuntu it is D-Bus-activated; the
# fallback binary lives in /usr/libexec, not PATH.
timeout 5 gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus --method org.a11y.Bus.GetAddress >/dev/null 2>&1 || true
if ! pgrep -f '/usr/libexec/at-spi-bus-launcher' >/dev/null 2>&1; then
  nohup /usr/libexec/at-spi-bus-launcher --launch-immediately >"$RUNDIR/at-spi-bus.log" 2>&1 &
  sleep 1
fi

if [ -f "$PIDFILE" ]; then
  old=$(cat "$PIDFILE" 2>/dev/null || true)
  if [ -n "$old" ] && kill -0 "$old" 2>/dev/null && grep -q "gtk_harness_app.py" "/proc/$old/cmdline" 2>/dev/null; then
    kill "$old" 2>/dev/null || true
    sleep 0.4
  fi
fi
rm -f "$READY" "$LOG"
export GDK_BACKEND="$BACKEND"
export GTK_MODULES="${GTK_MODULES:-gail:atk-bridge}"
unset NO_AT_BRIDGE
export TEST_STATE="$RUNDIR/state-$BACKEND.json"
export TEST_READY="$READY"

nohup python3 "$DIR/gtk_harness_app.py" \
  --title "Hybrid Agent Test ${BACKEND^^}" \
  --prgname "hybrid-agent-test-$BACKEND" \
  --state "$TEST_STATE" --ready "$READY" >"$LOG" 2>&1 &
echo $! >"$PIDFILE"
for _ in $(seq 1 100); do
  [ -s "$READY" ] && break
  sleep 0.1
done
if [ -s "$READY" ]; then
  echo "HARNESS_READY pid=$(cat "$PIDFILE") backend=$BACKEND state=$TEST_STATE"
  cat "$READY"
  echo
else
  echo "HARNESS_NOT_READY"
  cat "$LOG" 2>/dev/null
  exit 1
fi
