#!/usr/bin/env bash
# Clean up ONLY the probe apps started by run_probe_app.sh (never WSLg's weston,
# never other apps). Reads /tmp/hybrid-probe/pid-* and double-checks cmdline.
set +e
RUNDIR=/tmp/hybrid-probe
for b in x11 wayland; do
  f="$RUNDIR/pid-$b"
  [ -f "$f" ] || continue
  pid=$(cat "$f" 2>/dev/null)
  [ -n "$pid" ] || continue
  if [ -r "/proc/$pid/cmdline" ] && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q 'probe_app.py'; then
    kill "$pid" 2>/dev/null
    for _i in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 0.2; done
    if kill -0 "$pid" 2>/dev/null; then kill -9 "$pid" 2>/dev/null; fi
    echo "killed probe app ($b) pid=$pid"
  else
    echo "skip $b pid=$pid (gone or not probe_app.py)"
  fi
  rm -f "$f"
done
# xev helper, only if still around
pkill -x xev 2>/dev/null
sleep 0.4
echo "--- remaining probe_app processes (should be empty) ---"
pgrep -af 'probe_app.py' || true
echo "--- WSLg / at-spi untouched ---"
pgrep -af 'at-spi-bus-launcher|at-spi2-registryd' | cut -c1-120 || true
# keep logs in research/evidence; remove runtime scratch
rm -rf "$RUNDIR"
echo "cleanup done; /tmp/hybrid-probe removed"
