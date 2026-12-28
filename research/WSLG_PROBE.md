# WSLG_PROBE — real AT-SPI / X11 / native-Wayland behaviour in WSLg

Factual spike for `hybrid-ui-agent`. All results below were observed in this environment on
2026-12-23 (WSL session clock) by launching our own GTK3 probe app only. Nothing outside
`hybrid-ui-agent/research/` was modified. Probe apps were killed at the end; the AT-SPI user
bus was left running (systemd user service).

**TL;DR**

| Capability | X11 backend (`GDK_BACKEND=x11`) | Native Wayland (`GDK_BACKEND=wayland`) |
|---|---|---|
| GTK3 window appears on WSLg | YES (560x420 content window) | YES (CSD window, 612→664x509, auto-resizes) |
| pyatspi/Atspi sees app + full tree | YES (20 nodes) | YES (27 nodes, extra GTK CSD panel/Close/title) |
| roles, names, states, actions | YES | YES |
| extents / hitboxes | **screen (desktop) coordinates** | **window-local** (frame @0,0) — NOT screen coordinates |
| `Action.do_action` button / checkbox / switch | YES, real state change | YES, real state change |
| `EditableText.set_text_contents` / `insert_text` entry & textview | YES, `changed` signal fires | YES, `changed` signal fires |
| `Component.grab_focus` | YES | YES |
| Linux-side screenshot | **per-window `xwd -id` works** (own XWD decoder); full-screen ImageGrab / `xwd -root` fail BadMatch | **NO Linux-side method found** (grim, weston-screenshooter, ImageGrab, xwd all fail) |
| xdotool click | YES (via AT-SPI extents); foreground caveat | NO (window is not an X window) |
| xdotool type / key | YES **only when the WSLg window is the active/foreground window** | NO |
| wtype (virtual-keyboard protocol) | n/a | NO: "Compositor does not support the virtual keyboard protocol" |
| Recommended automation path | AT-SPI semantic + xdw/xwd + xdotool | **AT-SPI semantic only** |

Evidence files are in `research/evidence/` (index at the bottom). Scripts are in `research/`.

---

## 1. Environment facts observed

```
uname: 6.18.33.2-microsoft-standard-WSL2  (Ubuntu-24.04, uid 1000)
DISPLAY=:0  WAYLAND_DISPLAY=wayland-0  XDG_RUNTIME_DIR=/run/user/1000
DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus
xrandr missing; xdpyinfo: 1920x1080, 96 dpi; /tmp/.X11-unix/X0 present
```

* WSLg's compositor is **not in this distro's PID namespace** (not killable/visible from
  Ubuntu). `/mnt/wslg/weston.log` shows: `weston 9.0.0`, command line
  `--backend=rdp-backend.so --modules=wslgd-notify.so --xwayland --socket=wayland-0
  --shell=rdprail-shell.so`. It is **Weston 9 + RDP backend + rdprail-shell**, not wlroots.
  Its XWayland is `DISPLAY=:0`; the client `weston` in Ubuntu is 13.0.0 (not the server).
* Installed/observed: xdotool 3.20160805.1, xwd (x11-apps), xwininfo/xprop/xdpyinfo, xev,
  weston 13 client tools (`weston-screenshooter`, `weston-debug`), grim, python3-gi 3.48.2,
  gi Atspi 2.52.0, pyatspi 1.9.0, Pillow 10.2.0, pytest 7.4.4.
* `at-spi-bus-launcher` / `at-spi2-registryd` live in **`/usr/libexec/`**, not on `$PATH`.
* `xdg-desktop-portal*` is not installed; no GNOME/KDE session; no gnome-screenshot,
  ImageMagick, wl-clipboard at start.
* **wtype 0.4 (36 KB) was installed via apt solely for this probe** (`apt-get install -y
  wtype`). `ydotool` was NOT installed (see §7).
* The lead's own test harness windows appeared transiently in the same WSLg session during
  probing. That caused real interference (active-window hand-off, coordinates covered);
  see §7 "focus". Findings were re-verified after it exited.

## 2. Turning AT-SPI on (exact steps)

At session start the accessibility bus was **not** running (`dbus-send ... ListNames` showed
only `org.freedesktop.DBus`, `org.freedesktop.systemd1`), `AT_SPI_BUS` was absent from the X
root, and `gsettings get org.gnome.desktop.interface toolkit-accessibility` was `false`.

```
# 1. ask for the a11y bus address; this D-Bus-activates the systemd user service
gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus \
  --method org.a11y.Bus.GetAddress
# => ('unix:path=/run/user/1000/at-spi/bus,guid=...',)
# 2. after a moment:
systemctl --user status at-spi-dbus-bus.service
# => active (running): at-spi-bus-launcher, dbus-daemon --config-file=.../accessibility.conf,
#    at-spi2-registryd --use-gnome-session
ls /run/user/1000/at-spi/bus     # socket now exists
```

Fallback that also worked: `nohup /usr/libexec/at-spi-bus-launcher --launch-immediately &`
(then `at-spi2-registryd` is spawned on the a11y bus). Once the bus is up it stays up for the
session; every later `Atspi.get_desktop(0)` call works without special env.

**GTK3 bridge:** on this Ubuntu 24.04, `libgtk-3.so.0` links `libatk-bridge-2.0.so.0` and
`libatspi.so.0` directly; there is no `gtk-3.0/modules` directory (the `libatk-adaptor`
package only ships a gtk-2.0 module). Empirically the app is enumerated **both** with
`GTK_MODULES=gail:atk-bridge` and with `GTK_MODULES` unset. `NO_AT_BRIDGE` must be unset;
`toolkit-accessibility` stayed `false` the whole time and did not matter. `GTK_A11Y` was
not needed / not tested.

Minimal launch environment used for every probe:

```
GDK_BACKEND=x11     python3 probe_app.py --title "Hybrid Probe X11"     --label x11     --prgname hybrid-probe-x11
GDK_BACKEND=wayland python3 probe_app.py --title "Hybrid Probe WAYLAND" --label wayland --prgname hybrid-probe-wayland
# optional: GTK_MODULES=gail:atk-bridge ; NO_AT_BRIDGE unset ; DISPLAY/WAYLAND_DISPLAY as inherited
```

`run_probe_app.sh <x11|wayland> [--no-gtk-modules]` wraps this: ensures the bus, starts the
app with `nohup`, waits for its READY file, writes pid/state/log under `/tmp/hybrid-probe/`.
`--no-gtk-modules` was used once to confirm the bridge is built in.

## 3. GTK3 probe app (`probe_app.py`)

A real Gtk.Window (560x420 default) with: two labels, Gtk.Entry (`initial`, placeholder),
Gtk.TextView (`line one\nline two`), Gtk.CheckButton "Enable feature", Gtk.Switch ("Dark mode"
label), push buttons "Run Action", "Secondary Action", "Quit", and a status label. Every
signal appends `EVENT {...}` to stdout and atomically writes **`state-<backend>.json`**
(the widget's own values: click counters, entry text, checkbox/switch, status label). That
state file plus AT-SPI re-reads plus the screenshot are the ground truth used below.

Both backends launched successfully in WSLg:
* X11: `gdk_display ":0"`, content window **560x420** at X root `+686+357` (xwininfo), no CSD.
  `get_position()` at first `map-event` returned `-32768,-32768` — do not trust it at map time.
* Wayland: `gdk_display "wayland-0"`, frame **612x509** with GTK CSD: AT-SPI `panel` +
  `Close` push button + title labels. `get_position()` returned `26,23` which is **not** a
  desktop position (don't use it). After text changed in the entry/status, the window
  auto-resized and re-mapped: **612→664 wide**, READY fired twice (`allocated_w 664`) — re-read
  geometry/extents after mutating text.

## 4. What AT-SPI returns (X11 vs native Wayland)

`probe_atspi_dump.py --match hybrid-probe-<backend> --out tree-<backend>.json` prints the
filtered tree (only our app; never the full desktop). `evidence/tree-x11.json` (20 nodes),
`evidence/tree-wayland.json` (27 nodes).

X11 (abridged; extents are **desktop** coordinates):

```
[application] name='hybrid-probe-x11' pid=661
  [frame] name='Hybrid Probe X11' @648,298 636x517 {active,enabled,sensitive,showing,visible}
    [filler] @700,371 532x392
      [label] 'Hybrid UI Probe — x11' @700,371 532x17
      [filler] @700,398 532x34
        [label] 'Probe _entry:' @700,398 85x34
        [text] @793,398 439x34 {editable,enabled,focusable,focused,sensitive,showing,visible} actions=activate text='initial'
      [scroll pane] @700,442 532x48
        [text] @701,443 530x46 {editable,...} text='line one\nline two'
        [scroll bar] @-2147483648,-2147483648 1x1 value=0.0   (x2)
      [check box] 'Enable feature' @700,500 532x21 actions=click
      [filler] @700,531 532x26
        [label] 'Dark mode' @700,531 72x26
        [toggle button] @780,531 50x26 actions=toggle
      [filler] @700,567 532x34
        [push button] 'Run Action' @700,567 104x34 actions=click
        [push button] 'Secondary Action' @812,567 147x34 actions=click
        [push button] 'Quit' @1171,567 61x34 actions=click
      [label] "clicks=0 secondary=0 checkbox=False switch=False entry='initial'" @700,611 532x17
```

Wayland (abridged; extents are **window-local**, frame at 0,0):

```
[application] name='hybrid-probe-wayland' pid=860
  [frame] name='Hybrid Probe WAYLAND' @0,0 612x509 {active,...}
    [panel] @26,23 560x37
      [filler] @554,27 28x28
        [separator] ...
        [push button] 'Close' @554,27 28x28 actions=click
      [filler] @197,32 217x18
        [label] 'Hybrid Probe WAYLAND' @197,32 217x18
        [label] ''
    [filler] @40,74 532x392
      [label] 'Hybrid UI Probe — wayland' @40,74 532x18
      ... [text] entry @145,102 427x34 actions=activate text='initial'
      ... [text] textview @41,147 530x46 text='line one\nline two'
      ... [check box] 'Enable feature' @40,204 532x22 actions=click
      ... [toggle button] @128,236 50x26 actions=toggle
      ... [push button] 'Run Action' @40,272 113x34 actions=click ...
      ... [label] "clicks=0 ..." @40,316 532x18
```

Key points:
* **Extents:** on X11 the frame extents equal the Windows-host RAIL window rect in desktop
  coordinates, and every widget extent is desktop-absolute (verified twice: initially
  `648,298 636x517`; after `xdotool windowmove ... 20 20` the AT-SPI frame became
  `-12,-12 658x517`, identical to the Win32 `GetWindowRect` of the RAIL window). On native
  Wayland the frame is at `0,0` and children are relative to it. The actual desktop position
  of the Wayland window is known only to the host: a Win32 enumeration gave
  `RAIL_WINDOW` at `924,311 612x509`, exactly the AT-SPI frame size, so
  `desktop = host_window_origin + atspi_extent` (e.g. entry local `145,102` → desktop
  `1069,413`). Do not treat Wayland AT-SPI extents as screen coordinates.
* **Accessible names are thin:** entry and textview names are `''`; the `Dark mode` label is
  not linked to the switch (toggle button name `''`); the entry label is the raw
  `Probe _entry:` (mnemonic underscore). Buttons/checkbox get names from their labels.
  Automation needs role + label/position heuristics, or the app must set accessible names.
* **States:** `showing, visible, enabled, sensitive, focusable, editable, focused, checked,
  active` came through. Scrollbars report nonsense extents (`-2147483648,-2147483648 1x1`).
* **API gotchas (gi Atspi 2.52):**
  * `node.get_text(...)` is the deprecated `Accessible.get_text` attribute getter and raises
    `TypeError`; use **`Atspi.Text.get_text(node, 0, -1)`** and
    `Atspi.Text.get_character_count(node)`. (Same for `node.get_text_attributes()`.)
  * Use static interface calls: `Atspi.Action.do_action(node, i)`,
    `Atspi.Action.get_action_name(node, i)`, `Atspi.EditableText.set_text_contents(node, s)`,
    `Atspi.Text.set_caret_offset(node, n)`, `Atspi.Component.get_extents(node, Atspi.CoordType.SCREEN)`.
  * `get_state_set().get_states()` returned `[]` for the desktop root; iterating
    `Atspi.StateType` members with `state_set.contains(s)` worked reliably (used in the dump).
  * Calling `get_n_actions()` / `get_extents()` on nodes that do not implement Action /
    Component makes the **app's** atk-bridge print CRITICALs to stderr
    (`impl_get_NActions: assertion 'ATK_IS_ACTION (user_data)' failed`,
    `impl_GetExtents: assertion 'ATK_IS_COMPONENT ...'`). Harmless but noisy; check
    `node.get_interfaces()` first (the dump does this for Action; it still queries extents
    on all nodes, hence one CRITICAL in `app-x11.log`).
  * `pyatspi` is importable, but all code here uses `gi.repository.Atspi`. App filter:
    `app.get_name() == GLib prgname` and `app.get_process_id() == pid`; both held.

## 5. Semantic actions — verified on BOTH backends

`probe_semantic.py --backend <x11|wayland>` finds widgets by role/name, calls the AT-SPI
action, then waits 0.5 s and checks (a) the app's own state JSON, (b) a fresh AT-SPI read.

| step | return | observed real change (X11 + Wayland) |
|---|---|---|
| `Atspi.Action.do_action(push button 'Run Action', 0)` | True | `button-clicked`; clicks 0→1; status label `clicks=1 ...` |
| `do_action(check box 'Enable feature', 0)` | True | `checkbox-toggled`; checkbox True; state `checked` |
| `do_action(toggle button, 0)` (Gtk.Switch) | True | `switch-toggled`; switch True |
| `EditableText.set_text_contents(entry, 'set-by-atspi')` | True | `entry-changed`; text read back `set-by-atspi`; state + status label updated |
| `EditableText.set_text_contents(textview, 'replaced via AT-SPI')` | True | `textview-changed`; text read back `replaced via AT-SPI` |
| `EditableText.insert_text(entry, caret_end, ' +insert', 8)` | True | text `set-by-atspi +insert` |
| `Component.grab_focus(entry)` | True | focused state on the text node |

Evidence: `evidence/semantic-x11.json`, `evidence/semantic-wayland.json` (full before/after
state, text before/after, AT-SPI re-reads). No backend difference in semantic behaviour.

## 6. Screenshots

`probe_screenshot.py --backend <x11|wayland>` runs all methods and records stderr/rc. Raw:
`evidence/screenshots-x11.json`, `evidence/screenshots-wayland.json`.

| method | X11 app | native Wayland app |
|---|---|---|
| Pillow `ImageGrab.grab()` | **FAIL** `OSError('X get_image failed: error 8 (73, 0, 1080)')` | same (root = XWayland) |
| `xwd -root` | **FAIL** `X Error ... BadMatch ... 73 (X_GetImage)` | same |
| `xwd -id <win>` | **WORKS** — 560x420, 32bpp, 943,989 B; PNG rebuilt | no X window (not applicable) |
| `grim out.png` | FAIL `compositor doesn't support wlr-screencopy-unstable-v1` | same |
| `weston-screenshooter` | segfault (`rc -11`, no file) | same |
| `weston-debug -l` | `The Wayland server does not support weston_debug_v1 interface` | same |

* **Pillow has no XWD reader.** `xwd -id` produces a valid XWD v7 (ZPixmap, 24-bit depth,
  32bpp, LSBFirst, 256-entry colormap, bytes_per_line 2240, window name in header). Our
  `xwd_to_png.py` decodes it (100-byte header + colormap + rows; raw mode BGRX) and saves
  PNG. `evidence/shot-x11-xwd-window.png` (560x420) was visually verified: it shows the
  window exactly after semantic actions (`clicks=1 … checkbox=True switch=True
  entry='set-by-atspi +insert'`, textview `replaced via AT-SPI`).
* X11 screenshot targeting: `xdotool search --name '^Hybrid Probe X11$'` → one 560x420
  window (partial name `Hybrid Probe` also matches two 10x10 GTK helper windows — use the
  anchored title and/or size). xwd header carries the current desktop `window_x/window_y`.
* **No working Linux-side screenshot of a native Wayland window was found** in WSLg.
  `grim`/weston-screenshooter fail for protocol reasons (Weston does not implement
  wlr-screencopy; the WSLg shell exposes no weston screenshooter/debug protocol); the X11
  root cannot be read (BadMatch); no portal / no GNOME Shell.
* **Host-side capture (exploratory, Windows):** `winhost_capture.ps1` enumerates Windows
  top-level windows. WSLg windows are `RAIL_WINDOW`s owned by a Windows process (pid 24100
  here), titled `[WARN:COPY MODE] Hybrid Probe X11 (Ubuntu-24.04)` — title is decorated, class
  is not the app. `GetWindowRect` gives the desktop rect. `PrintWindow(PW_RENDERFULLCONTENT)`
  returns `True` but the bitmap is **entirely black** (mean RGB 0; see
  `winhost-printwindow-*.png`). `CopyFromScreen` captured the *occluding* window when the
  WSLg window was behind another window (that capture was deleted, not kept). So host
  capture only works if the target WSLg window is foreground/unoccluded; it is not reliable
  and is not portable to plain Linux. The Win32 rect is nevertheless the only way we found
  to learn a native Wayland window's desktop position.

## 7. Input

### X11 — works, with a foreground precondition (important)

`probe_input.py --backend x11`; raw: `evidence/input-x11.json`.

* `xdotool search --name '^Hybrid Probe X11$'` → `6291463`. **`xdotool getwindowgeometry`
  is misleading:** it reported `X=724,Y=416` while `xwininfo -id` says absolute upper-left
  `686,357` (it added the 38,59 reparent offset). Use `xwininfo -id <id>` or AT-SPI extents
  for screen coordinates. (After `windowmove ... 20 20`: xwininfo 26,47 vs xdotool 64,106.)
* **No EWMH active window at first:** `xdotool getactivewindow` failed
  (`XGetWindowProperty[_NET_ACTIVE_WINDOW] failed`), `getwindowfocus` failed, and
  `windowactivate --sync` hung 8 s. `xev` proved XTEST itself works: clicking inside an xev
  window then `xdotool type` delivered synthetic (non-`send_event`) KeyPress/ButtonPress
  events. Clicks on our app by AT-SPI extents **did** work (Run Action, checkbox).
* **But typing did not** reach the entry until the WSLg window was actually the active
  window. WSLg's `_NET_ACTIVE_WINDOW` was pointing at another/expired window (the lead's
  harness / a dead xev window), so XWayland had no keyboard focus for our app. After
  bringing the WSLg RAIL window to the Windows foreground (`winhost_activate.ps1`, i.e.
  Win32 `ShowWindow`/`BringWindowToTop`/`SetForegroundWindow` on the `RAIL_WINDOW` handle —
  or simply when WSLg makes the freshly launched window active), `_NET_ACTIVE_WINDOW` became
  our window, `getwindowfocus` printed `Hybrid Probe X11`, `windowactivate --sync` returned
  rc 0 in 0.04 s, and then:
  * click Run Action at AT-SPI center `(92,274)` → `clicks` 2→3, `button-clicked`;
  * click entry `(352,105)`, `xdotool type --delay 25 'typed via xdotool'` → entry
    `initialtyped via xdotool`, `entry-changed`;
  * `xdotool key --clearmodifiers ctrl+a` + type `replaced via xdotool` → entry
    `replaced via xdotool`;
  * click checkbox `(317,200)` → checked true.
  All confirmed by the state JSON **and** AT-SPI re-read in the same run.
* Concurrency pitfall: while both our X11 and Wayland windows existed, the later window
  covered the X11 button/entry coordinates and the first click/typing run had no effect.
  After moving the X11 window (`xdotool windowmove <id> 20 20`) and making it active,
  everything worked. For a real agent: re-read extents, ensure the target window is
  foreground and unobscured, or use AT-SPI actions (no focus needed). Note WSLg's rdprail
  shell does not expose `_NET_ACTIVE_WINDOW`-style focus updates reliably when windows die.

### Native Wayland — no working synthetic input found

`probe_input.py --backend wayland`; raw: `evidence/input-wayland.json`.

* `xdotool search --name '^Hybrid Probe WAYLAND$'` → rc 1, no window (broad search found
  only the X11 app's helper windows). The native window is not an X window.
* `xdotool type 'xdo-wayland'` while the Wayland app had focus: **no effect** (state
  identical before/after). `xdotool click` at the Wayland window's desktop coords
  (`507,607`, from host rect + local extents) + type: **no effect**. XTEST only reaches
  XWayland clients.
* `wtype 0.4` (zwp_virtual_keyboard_manager_v1): rc 1,
  **`Compositor does not support the virtual keyboard protocol`** — WSLg's Weston 9 /
  rdprail-shell does not implement it.
* `ydotool`: **not installed and not tested**. It needs a root `ydotoold` and `/dev/uinput`
  (the device exists here, root-only). WSLg runs its compositor in the separate system
  distro and takes input from the RDP client, not evdev/libinput, so kernel-level uinput
  injection is very unlikely to reach WSLg windows; installing it was judged not worth the
  risk/time. Treat as unavailable on WSLg until proven otherwise.
* No wlr-virtual-pointer / portal RemoteDesktop / xdg-desktop-portal installed. No pointer
  injection mechanism for native Wayland was found.
* **Semantic AT-SPI is the working Wayland path** for buttons, checkboxes, switches, entry
  text (set/insert), textview text and focus — all verified in §5. For typing into native
  Wayland apps on WSLg without AT-SPI editability, we have no solution (open gap).

## 8. Recommendations for the project

1. **Observer:** AT-SPI-first via `gi.repository.Atspi`. Enumerate apps by `prgname` and
   `get_process_id`. Read role/name/states/actions/extents; check interfaces before Action/
   Text/EditableText/Component calls; use static interface functions; use `contains()` for
   states. Do not expect accessible names on entries/switches — combine role, labels,
   placeholders (`get_attributes()` gave `{'toolkit': 'gtk', 'placeholder-text': 'type here'}`
   for the entry), extents and tree position.
2. **Extents are backend-dependent:** X11 → desktop coordinates; native Wayland →
   window-local. Normalise: X11 use as-is; Wayland add the window origin (needs WSLg host
   `GetWindowRect`, or treat relative-only). Never click Wayland AT-SPI extents as screen
   coordinates.
3. **Actions:** prefer semantic AT-SPI (`do_action`, `EditableText.set_text_contents` /
   `insert_text`, `grab_focus`). They work identically on both backends, need no focus, and
   are immune to occlusion. Use `xdotool` only as an X11 fallback for real keyboard/mouse
   gestures, and only after confirming the window is active/foreground (or after host-side
   activation under WSLg).
4. **Screenshots:** X11 → per-window `xwd -id` + own XWD decoder (we provide `xwd_to_png.py`);
   full-screen ImageGrab/`xwd -root` do not work in WSLg. Native Wayland → no Linux-side
   screenshot; do not promise one from this environment. Windows-host capture is unreliable
   (PrintWindow black, CopyFromScreen occlusion) and non-portable — at best an optional
   foreground-only fallback.
5. **If the agent controls how it launches target apps under WSLg:** forcing X11
   (`GDK_BACKEND=x11`, Qt `QT_QPA_PLATFORM=xcb`) gives the full feature set (AT-SPI + xwd
   per-window screenshot + xdotool click/type). Native Wayland keeps full semantic AT-SPI
   but loses screenshots and synthetic input.
6. **Robustness:** WSLg window titles on Windows get `[WARN:COPY MODE] ... (Ubuntu-24.04)`
   decoration; X11 exact-title search via xdotool matched the real X window. Match by pid/
   process name, not title, where possible.
7. **Keep `windows` isolated:** other WSLg windows can cover coordinates and change the
   active window; re-read extents right before coordinate input and verify state changes.

## 9. Reproduce / re-run

All commands below are run from Windows via WSL. `R=/path/to/hybrid-ui-agent/research`.
(Inline bash from PowerShell mangles `$var` in this session; use scripts as below.)

```powershell
# 0. environment overview (read-only)
wsl.exe -d Ubuntu-24.04 -- bash "$R/probe_env.sh"
wsl.exe -d Ubuntu-24.04 -- bash "$R/probe_atspi_bus.sh"     # before: bus not running

# 1. X11 session
wsl.exe -d Ubuntu-24.04 -- bash "$R/run_probe_app.sh" x11
wsl.exe -d Ubuntu-24.04 -- python3 "$R/probe_atspi_dump.py" --match hybrid-probe-x11 --out "$R/evidence/tree-x11.json"
wsl.exe -d Ubuntu-24.04 -- python3 "$R/probe_semantic.py" --backend x11
wsl.exe -d Ubuntu-24.04 -- python3 "$R/probe_screenshot.py" --backend x11 --title "Hybrid Probe X11"
#    terminal A (foreground/active window + xdotool typing):
powershell -NoProfile -File "<win path>\research\winhost_activate.ps1" -TitleLike "Hybrid Probe X11"
wsl.exe -d Ubuntu-24.04 -- python3 "$R/probe_input.py" --backend x11

# 2. native Wayland session (ideally close the X11 probe window first)
wsl.exe -d Ubuntu-24.04 -- bash "$R/run_probe_app.sh" wayland
wsl.exe -d Ubuntu-24.04 -- python3 "$R/probe_atspi_dump.py" --match hybrid-probe-wayland --out "$R/evidence/tree-wayland.json"
wsl.exe -d Ubuntu-24.04 -- python3 "$R/probe_semantic.py" --backend wayland
wsl.exe -d Ubuntu-24.04 -- python3 "$R/probe_screenshot.py" --backend wayland --title "Hybrid Probe WAYLAND"
wsl.exe -d Ubuntu-24.04 -- python3 "$R/probe_input.py" --backend wayland

# 3. optional host-side window geometry (from Windows PowerShell)
powershell -NoProfile -File "<win path>\research\winhost_capture.ps1" -TitleLike "Hybrid Probe" -ListOnly
powershell -NoProfile -File "<win path>\research\winhost_capture.ps1" -TitleLike "Hybrid Probe" -PrintWindow   # black

# 4. cleanup (only probe apps; never WSLg/at-spi)
wsl.exe -d Ubuntu-24.04 -- bash "$R/cleanup_probe.sh"
powershell -NoProfile -File "<win path>\research\winhost_activate.ps1" -Restore   # restore prior foreground window
```

Notes: run `run_probe_app.sh wayland` and `... x11` one at a time if you care about focus/
occlusion. If `xdotool type` does nothing, first check `xprop -root _NET_ACTIVE_WINDOW` /
`xdotool getwindowfocus getwindowname`; if it is not the probe window, activate the
`RAIL_WINDOW` (host) or close the other WSLg windows. `wtype` needs `apt-get install -y wtype`
(already done here; small package). `probe_input.py` uses AT-SPI for widget extents, so do
not move the window while it runs.

### Files

| file | purpose |
|---|---|
| `probe_env.sh` | read-only environment snapshot |
| `probe_atspi_bus.sh` | AT-SPI bus / helper locations / package state |
| `probe_weston_tools.sh` | Weston version/tools, WSLg log capabilities, uinput/portal |
| `probe_app.py` | the GTK3 probe app (state JSON + EVENT log) |
| `run_probe_app.sh` | launch `probe_app.py` under `x11`/`wayland`, wait READY, ensure bus |
| `probe_atspi_dump.py` | filtered AT-SPI tree dump (JSON + readable) |
| `probe_semantic.py` | do_action / set_text_contents / insert_text / grab_focus verification |
| `probe_screenshot.py` | ImageGrab / xwd-root / xwd-window / grim / weston-screenshooter |
| `xwd_to_png.py` | XWD v7 ZPixmap TrueColor decoder → PNG (Pillow lacks it) |
| `probe_input.py` | xdotool click/type/key on X11; negative tests + wtype on Wayland |
| `probe_x11_keys.sh` | xev proof that XTEST works when a window has focus |
| `probe_text_api.py` | gi Atspi text API diagnosis (`Atspi.Text.get_text` vs `node.get_text`) |
| `winhost_capture.ps1` | Win32 enumerate WSLg RAIL windows; PrintWindow/CopyFromScreen probe |
| `winhost_activate.ps1` | Win32 SetForegroundWindow on a WSLg RAIL window (+ `-Restore`) |
| `cleanup_probe.sh` | kill only probe_app pids from pidfiles; remove /tmp scratch |

### Evidence index (`research/evidence/`)

* `tree-x11.json`, `tree-wayland.json` — final filtered AT-SPI trees (X11 after semantic
  actions; Wayland fresh launch).
* `semantic-x11.json`, `semantic-wayland.json` — every step's return value, before/after
  state, AT-SPI re-read, text before/after.
* `screenshots-x11.json`, `screenshots-wayland.json`, `shot-x11-xwd-window.png` — method
  results and the decoded X11 window capture (verified visually; final X11 state after
  semantic actions).
* `input-x11.json` — full successful xdotool run after host activation (windowactivate rc 0,
  `getwindowfocus` = `Hybrid Probe X11`, click/type/ctrl+a/checkbox all reflected in state).
  `input-wayland.json` — xdotool search=rc1, xdotool type/click no effect, wtype rc1 protocol
  unsupported.
* `app-x11.log`, `app-wayland.log` — app stdout EVENT/READY lines + stderr (one harmless
  `impl_GetExtents` CRITICAL in the X11 log from dumping extents on non-Component nodes;
  earlier runs before the Action-interface guard had many `impl_get_NActions` CRITICALs).
* `winhost-windows.json` — Win32 enumeration: both RAIL windows with desktop rects;
  `winhost-foreground.json` — prior foreground window for restore;
  `winhost-printwindow-*.png` — all-black results of `PrintWindow`.

## 10. Not tested / open gaps

* `ydotool` (uinput) on WSLg — not installed/tested; expected not to reach the RDP-driven
  compositor.
* Native Wayland pointer injection and non-AT-SPI keyboard injection — no working method
  found (wtype fails; no portal, no wlr-virtual-pointer).
* xdg-desktop-portal Screenshot/RemoteDesktop, GNOME Shell / KDE / Sway / wlroots (the
  wlroots `grim` path likely works there, but that was not this environment).
* Non-GTK toolkits (Qt, Electron, GTK4, Chromium), Firefox, Java AT-SPI — only a GTK3 app
  was tested.
* AT-SPI **events** (property-change / focus listeners, `pyatspi.Registry` event loop) —
  only synchronous polling was exercised.
* Long-running AT-SPI bus / registryd stability; accessibility enabled via `gsettings
  toolkit-accessibility true` or `GTK_A11Y=atspi`; pure Xvfb (no WSLg) and multi-monitor /
  HiDPI behaviour.
* Windows-host keyboard/mouse injection (SendInput) into WSLg windows and the host
  foreground-only screenshot fallback were not developed into a working path (PrintWindow
  black; CopyFromScreen only valid when unobscured).
* `xwd -root` BadMatch reason was not root-caused (XWayland root depth/visual); per-window
  xwd is the working X11 path.
