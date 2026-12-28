#!/usr/bin/env bash
# Inspect AT-SPI bus state and helper locations (no modifications).
set +e
echo "=== at-spi package files ==="
dpkg -L at-spi2-core 2>/dev/null | grep -Ei 'bus-launcher|registryd|at-spi-bus|at-spi2' 
echo "--- libexec ---"
ls -la /usr/libexec/at-spi* /usr/lib/at-spi2-core/* /usr/lib/at-spi2-core/at-spi-bus-launcher 2>&1 | head -20
echo "=== dpkg status ==="
dpkg -l | grep -Ei 'at-spi|atk|gtk-3|gtk-4|weston|xwayland|xdotool|wtype|ydotool|python3-gi' | awk '{print $2, $3}'
echo "=== AT_SPI_BUS root property ==="
timeout 5 xprop -root AT_SPI_BUS 2>&1
echo "=== gsettings a11y ==="
gsettings get org.gnome.desktop.interface toolkit-accessibility 2>&1
echo "=== session bus names (brief) ==="
timeout 5 dbus-send --session --dest=org.freedesktop.DBus --type=method_call --print-reply /org/freedesktop/DBus org.freedesktop.DBus.ListNames 2>&1 | tail -n +2
echo "=== ~/.dbus ==="
ls -laR ~/.dbus 2>&1 | head -20
echo "=== weston / WSLg wayland info ==="
ls -la /mnt/wslg/ 2>&1 | head -20
ls -la /mnt/wslg/runtime-dir/ 2>&1 | head -20
echo "=== apt candidates (no install) ==="
apt-cache policy wtype ydotool wl-clipboard 2>&1 | head -30
apt-cache show wtype 2>/dev/null | grep -E '^(Package|Version|Installed-Size|Depends):' | head -8
apt-cache show ydotool 2>/dev/null | grep -E '^(Package|Version|Installed-Size|Depends):' | head -8
