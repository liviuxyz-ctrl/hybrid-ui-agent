#!/usr/bin/env bash
# Environment probe for WSLg (run as your normal user). Read-only except /tmp scratch.
set +e
echo "=== identity ==="
id
uname -a
echo "USER=$USER HOME=$HOME LANG=$LANG"
echo "DISPLAY=$DISPLAY WAYLAND_DISPLAY=$WAYLAND_DISPLAY XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
echo "DBUS_SESSION_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS"
echo "XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-<unset>} XDG_CURRENT_DESKTOP=${XDG_CURRENT_DESKTOP:-<unset>}"
echo "GTK_MODULES=${GTK_MODULES:-<unset>} NO_AT_BRIDGE=${NO_AT_BRIDGE:-<unset>} GTK_A11Y=${GTK_A11Y:-<unset>}"

echo "=== sockets ==="
ls -la /tmp/.X11-unix/ 2>&1
ls -la /run/user/1000/ 2>&1 | head -30

echo "=== relevant processes (this PID namespace only; WSLg compositor lives elsewhere) ==="
ps -eo pid,user,comm,args --sort=pid | grep -Ei 'weston|at-spi|atspi|dbus|Xwayland|Xorg|Xvfb|gnome|gtk' | grep -v grep | cut -c1-220

echo "=== tools ==="
for t in at-spi-bus-launcher at-spi2-registryd dbus-launch dbus-run-session dbus-send gdbus xdotool xwd xwininfo xvfb-run weston grim wtype ydotool wl-copy wl-paste xclip xsel gnome-screenshot import scrot xprop xdpyinfo xrandr wmctrl xev; do
  p=$(command -v "$t" 2>/dev/null)
  printf '%-24s %s\n' "$t" "${p:-MISSING}"
done

echo "=== python modules ==="
python3 - <<'PY'
import sys
print("python", sys.version.split()[0])
for m in ("gi", "pyatspi", "PIL", "pytest"):
    try:
        mod = __import__(m)
        print(m, "OK", getattr(mod, "__version__", ""), getattr(mod, "__file__", ""))
    except Exception as e:
        print(m, "FAIL", repr(e))
try:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    print("gi Atspi OK", Atspi.get_version())
except Exception as e:
    print("gi Atspi FAIL", repr(e))
try:
    from PIL import ImageGrab
    print("PIL.ImageGrab import OK")
except Exception as e:
    print("PIL.ImageGrab FAIL", repr(e))
PY

echo "=== session bus reachability ==="
timeout 5 dbus-send --session --dest=org.freedesktop.DBus --type=method_call --print-reply /org/freedesktop/DBus org.freedesktop.DBus.ListNames 2>&1 | head -30

echo "=== X server probes ==="
timeout 5 xdpyinfo 2>&1 | head -8
timeout 5 xrandr 2>&1 | head -8

echo "=== weston version ==="
weston --version 2>&1 | head -2
grim --version 2>&1 | head -2
xdotool --version 2>&1 | head -2
