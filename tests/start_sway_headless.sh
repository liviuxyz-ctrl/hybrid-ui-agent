#!/usr/bin/env bash
# Start a private headless Sway compositor (Wayland + wlroots) for fallback checks.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME="${SWAY_RUNTIME_DIR:-/tmp/sway-runtime}"
LOG="${SWAY_LOG:-/tmp/sway-ci.log}"
# Sway 1.9 creates wayland-1 in a clean private runtime directory (it ignores
# an inherited WAYLAND_DISPLAY for its own listening socket).
DISPLAY_NAME="${SWAY_SOCKET_NAME:-wayland-1}"
if [ -f /tmp/sway-ci.pid ]; then
  old=$(cat /tmp/sway-ci.pid 2>/dev/null || true)
  if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then kill "$old" 2>/dev/null || true; sleep 0.3; fi
fi
rm -rf "$RUNTIME"
mkdir -p "$RUNTIME"
chmod 700 "$RUNTIME"
export XDG_RUNTIME_DIR="$RUNTIME"
export WAYLAND_DISPLAY="$DISPLAY_NAME"
export WLR_BACKENDS=headless
export WLR_RENDERER=pixman
export WLR_LIBINPUT_NO_DEVICES=1
export WLR_HEADLESS_OUTPUTS=1
nohup sway -d -c "$DIR/sway-headless.conf" >"$LOG" 2>&1 &
echo $! >/tmp/sway-ci.pid
for _ in $(seq 1 80); do
  [ -S "$RUNTIME/$DISPLAY_NAME" ] && break
  sleep 0.1
done
if [ -S "$RUNTIME/$DISPLAY_NAME" ]; then
  echo "SWAY_READY pid=$(cat /tmp/sway-ci.pid) runtime=$RUNTIME display=$DISPLAY_NAME"
else
  echo "SWAY_NOT_READY"
  tail -30 "$LOG" || true
  exit 1
fi
