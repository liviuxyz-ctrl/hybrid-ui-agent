#!/usr/bin/env bash
# Diagnose why xdotool typing did not reach the X11 probe app: is XTEST keyboard
# delivered to *any* X11 client on WSLg XWayland? Uses a throwaway xev window.
set +e
RUNDIR=/tmp/hybrid-probe
mkdir -p "$RUNDIR"
rm -f "$RUNDIR/xev.log"
echo "=== focus info now ==="
xdotool getwindowfocus getwindowname 2>&1; echo "rc=$?"
xdotool getmouselocation 2>&1
echo "=== xev window ==="
nohup xev -name xevprobe -geometry 300x200+100+100 > "$RUNDIR/xev.log" 2>&1 &
XEV=$!
sleep 1.2
xdotool search --name '^xevprobe$' 2>&1
echo "--- click into xev at 250,200, then type 'abc' and key Return ---"
xdotool mousemove --sync 250 200 click 1 2>&1
sleep 0.3
xdotool type --delay 40 'abc' 2>&1
xdotool key Return 2>&1
sleep 0.6
echo "--- try windowfocus on xev then type 'xyz' ---"
XEVWIN=$(xdotool search --name '^xevprobe$' | head -1)
echo "xevwin=$XEVWIN"
xdotool windowfocus "$XEVWIN" 2>&1
sleep 0.2
xdotool type --delay 40 'xyz' 2>&1
sleep 0.6
kill "$XEV" 2>/dev/null
sleep 0.4
echo "=== xev log: key/button events (first 40 lines) ==="
grep -nE '^(KeyPress|KeyRelease|ButtonPress|ButtonRelease|FocusIn|FocusOut|EnterNotify|LeaveNotify|ConfigureNotify)' "$RUNDIR/xev.log" | head -40
echo "=== xev log head ==="
head -30 "$RUNDIR/xev.log"
echo "=== window tree now (titles) ==="
xwininfo -root -tree 2>&1 | grep -Ei 'hybrid|xev' | head
