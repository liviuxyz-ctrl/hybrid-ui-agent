#!/usr/bin/env bash
# Probe WSLg compositor capabilities observable from this distro + available screenshot helpers.
set +e
echo "=== weston package binaries ==="
dpkg -L weston | grep -E '/bin/|/libexec/|screenshooter|/lib/weston/' | head -40
echo "=== libweston / weston modules (screenshot / virtual input?) ==="
dpkg -L weston | grep -E '\.so$' | head -30
find /usr/lib -maxdepth 4 -iname '*screenshoot*' -o -iname '*weston*' 2>/dev/null | grep -v '/usr/share' | head -30
echo "=== strings: virtual-keyboard / screencopy support in weston libs ==="
for f in $(dpkg -L weston | grep -E '\.so' ); do strings "$f" 2>/dev/null | grep -E 'virtual_keyboard|virtual-keyboard|screencopy|screenshooter|xdg-output' | sed "s|^|$(basename $f): |" | sort -u | head -8; done
echo "=== WSLg weston log head (compositor capabilities, no user data) ==="
head -40 /mnt/wslg/weston.log 2>&1
echo "--- grep capabilities ---"
grep -Ei 'backend|virtual|screencopy|screenshot|xwayland|xdg|protocol|version' /mnt/wslg/weston.log 2>&1 | head -30
echo "=== /dev/uinput ==="
ls -la /dev/uinput /dev/uhid 2>&1
echo "=== xdg-desktop-portal? ==="
ls /usr/libexec/xdg-desktop-portal* /usr/lib/x86_64-linux-gnu/libexec/xdg-desktop-portal* 2>&1 | head
echo "=== dbus a11y activation files ==="
ls -la /usr/share/dbus-1/services/ 2>/dev/null | grep -i a11y
cat /usr/share/dbus-1/services/org.a11y.Bus.service 2>/dev/null
echo "=== try org.a11y.Bus.GetAddress on session bus ==="
timeout 10 gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus --method org.a11y.Bus.GetAddress 2>&1
