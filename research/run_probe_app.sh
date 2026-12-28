#!/usr/bin/env bash
# Launch probe_app.py under a chosen GDK backend and wait until it reports READY.
# usage: run_probe_app.sh {x11|wayland} [--no-gtk-modules] [--no-gtk-a11y]
# Writes state/ready/log/pid under $PROBE_RUNDIR (default /tmp/hybrid-probe).
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="${1:-x11}"; shift || true
RUNDIR="${PROBE_RUNDIR:-/tmp/hybrid-probe}"
mkdir -p "$RUNDIR"
STATE="$RUNDIR/state-$BACKEND.json"; READY="$RUNDIR/ready-$BACKEND.json"
LOG="$RUNDIR/app-$BACKEND.log"; PIDFILE="$RUNDIR/pid-$BACKEND"

# stop only a previous probe app started by this script for the same backend
if [ -f "$PIDFILE" ]; then
  old=$(cat "$PIDFILE" 2>/dev/null || true)
  if [ -n "$old" ] && kill -0 "$old" 2>/dev/null && grep -q "probe_app.py" "/proc/$old/cmdline" 2>/dev/null; then
    kill "$old" 2>/dev/null || true
    sleep 0.5
  fi
fi
rm -f "$STATE" "$READY" "$LOG"

# ensure the AT-SPI bus is up (systemd user service normally handles this)
if ! pgrep -f '/usr/libexec/at-spi-bus-launcher' >/dev/null 2>&1; then
  nohup /usr/libexec/at-spi-bus-launcher --launch-immediately > "$RUNDIR/at-spi-bus-launcher.log" 2>&1 &
  sleep 1
fi

export GDK_BACKEND="$BACKEND"
export PROBE_STATE="$STATE" PROBE_READY="$READY"
unset NO_AT_BRIDGE
if [ "${1:-}" = "--no-gtk-modules" ]; then
  unset GTK_MODULES
else
  export GTK_MODULES="${GTK_MODULES:-gail:atk-bridge}"
fi
if [ "${2:-}" = "--no-gtk-a11y" ] || [ "${1:-}" = "--no-gtk-a11y" ]; then
  unset GTK_A11Y
fi

nohup python3 "$DIR/probe_app.py" --title "Hybrid Probe ${BACKEND^^}" --label "$BACKEND" --prgname "hybrid-probe-$BACKEND" > "$LOG" 2>&1 &
echo $! > "$PIDFILE"
for _i in $(seq 1 80); do [ -s "$READY" ] && break; sleep 0.1; done
if [ -s "$READY" ]; then
  echo "APP READY pid=$(cat "$PIDFILE")"
  cat "$READY"; echo
else
  echo "APP NOT READY"; cat "$LOG" 2>/dev/null; exit 1
fi
