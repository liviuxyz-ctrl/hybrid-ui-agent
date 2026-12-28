# Testing and evidence

## Last recorded run

Ubuntu 24.04 under WSL2/WSLg, 2026-12-23, default isolated run:

```text
$ PYTHONPATH=src python3 -m pytest tests -q
.........................................                                [100%]
41 passed
```

Six additional visible-WSLg acceptance tests live in `tests/test_integration_wsl.py` and are **opt-in** via `AGENT_INTERACTIVE_DESKTOP_TESTS=1`. They passed in earlier runs but are skipped by default because visible WSLg windows share the user's keyboard/focus. All visible-WSLg runs from the earlier milestone remain labelled as such; the new real-app proof runs on isolated displays.

Breakdown:

| Suite | Tests | Needs GUI? | What it proves |
|---|---:|---|---|
| `test_models_policy.py` | 18 | No | Geometry, serialization, default-deny action policy, hitbox selection, app allowlists, sensitive fields, length limits |
| `test_planner.py` | 8 | No | Scripted target resolution by name/role, unique-target enforcement, hitbox-center click resolution, compact redacted model projection, OpenAI-compatible request/response parsing incl. malformed output |
| `test_agent_loop.py` | 5 | No | Simulated observe→act→verify loop, re-observation, policy blocks without execution, click gating, changed-value confirmation, ambiguity handling |
| `test_mcp_server.py` | 6 | Mixed — 2 protocol, 4 isolated GUI | Real stdio `initialize`, `tools/list`, notifications, unknown tool, `ping`, `ui_doctor`, `ui_list_apps`; `ui_demo_mousepad` for real X11 + Sway Mousepad via MCP (proof + PNG block); interactive MCP loop `ui_snapshot` → `ui_act set_text` → invoke File → invoke Save on real Mousepad where disk == buffer == new text; `ui_demo_gimp` 5-step real GIMP edit/dialog/export with 2 PNG blocks and pixel checks |
| `test_integration_isolated_x11.py` | 1 | Yes — private Xvfb | Real X11 mixed 7-step scenario: AT-SPI focus/edit, xdotool End + typing, checkbox; actual GTK signal state |
| `test_integration_real_app.py` | 2 | Yes — Xvfb + Sway | **Real Mousepad 0.6.1**: X11 edit/menu hitbox click/Save and Wayland wtype typing/AT-SPI Save; AT-SPI buffer == disk == expected text |
| `test_integration_wlroots.py` | 1 | Yes — Sway | Real headless Wayland: grim screenshot + wtype typing + semantic controls on the GTK3 harness |
| `test_integration_wsl.py` | 6 | Yes — **WSLg opt-in** | Earlier visible-WSLg acceptance evidence: X11 + native-Wayland semantic loop, xwd/hitbox mapping, xdotool click, typing/BackSpace, Weston screenshot/input gap and fail-closed click |

**Default run: 33 non-GUI tests (31 core + 2 MCP protocol) + 8 real GUI tests = 41 passed. Opt-in WSLg: 6 additional tests.**

Run:

```bash
PYTHONPATH=src python3 -m pytest tests -q            # 41 default tests
PYTHONPATH=src python3 -m pytest tests -m "not integration" -q   # 33 protocols/unit, no desktop needed
PYTHONPATH=src python3 -m pytest tests/test_mcp_server.py -q    # MCP stdio + real demo tools
# Visible-WSLg acceptance tests only when no one is using the desktop:
AGENT_INTERACTIVE_DESKTOP_TESTS=1 PYTHONPATH=src python3 -m pytest tests/test_integration_wsl.py -q
```

## Isolation policy for automation

The user asked that automation never disturb their own keyboard, pointer or windows. Therefore:

- **X11 tests use a private Xvfb display over loopback TCP** (`127.0.0.1:8x`), because WSLg's `/tmp/.X11-unix` is read-only and because it must not attach to the user's `DISPLAY=:0`.
- **Wayland tests use a private headless Sway/wlroots compositor** (`XDG_RUNTIME_DIR=/tmp/sway-runtime`, `WAYLAND_DISPLAY=wayland-1`), never the visible WSLg Wayland output.
- Visible WSLg tests are opt-in. Earlier evidence frames from visible WSLg are retained for the X11/AT-SPI capability record and are not used for the new real-app showcase.
- An automated run cannot receive the user's typing or move the user's pointer: those are different X servers/compositors. The trade-off is that X11 and Wayland capabilities are proven in isolated sessions; a real user session with portals still needs separate acceptance testing.

## Environment used for the recorded run

- Host: Windows with WSL2 kernel `6.18.33.2-microsoft-standard-WSL2`
- Distro: Ubuntu 24.04, Python 3.12.3
- WSLg: `DISPLAY=:0`, `WAYLAND_DISPLAY=wayland-0`, `XDG_RUNTIME_DIR=/run/user/1000`
- Installed with apt: `at-spi2-core`, `gir1.2-atspi-2.0`, `python3-pyatspi`, `gir1.2-gtk-3.0`, `python3-gi`, `gir1.2-gdkpixbuf-2.0`, `python3-pil`, `python3-pytest`, `xdotool`, `x11-utils`, `xvfb`, `x11-apps`, `weston`, `grim`, `dbus-x11`
- Added for real-app demos: `mousepad` 0.6.1 (GTK3), `gimp` 2.10.36 + `libgail-common` (GTK2 AT-SPI bridge via `GTK_MODULES=gail:atk-bridge`)
- Added for wlroots validation: `sway` 1.9, `wtype` 0.4
- AT-SPI bus: auto-activated via
  `gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus --method org.a11y.Bus.GetAddress`;
  fallback `/usr/libexec/at-spi-bus-launcher --launch-immediately &`

The integration test modules skip automatically when not on Linux with a graphical AT-SPI session (and wlroots test skips if sway/grim/wtype are missing).

## How the real tests work

`tests/gtk_harness_app.py` is a real GTK3 window with:

- an entry (`Your name`) initially `Ada` (name inferred via AT-SPI LABELLED_BY);
- a checkbox `Enable feature`;
- a `Press me` button that increments `clicks` and changes a status label;
- a `Quit` button;
- signal handlers that write a JSON state file on every change.

`run_gtk_harness.sh` starts it with `GDK_BACKEND=x11` or `wayland`, `GTK_MODULES=gail:atk-bridge` and a deterministic app id (`hybrid-agent-test-x11|wayland`). The test waits for a ready file and later stops only that harness pid.

The integration assertions read the app’s JSON state plus a fresh AT-SPI snapshot. Example from the passing X11/Wayland semantic test:

```json
{"event": "check-toggled", "clicks": 1, "name": "Grace Hopper",
 "enabled": true, "status": "Status: pressed 1"}
```

This is stronger than checking that `do_action` returned `True`: the button’s GTK signal handler had to run, the entry’s `changed` signal had to fire, and the checkbox toggle had to happen.

## X11-specific evidence

Real screenshot captured by the agent (via `xwd -id 8388611`, 480×340, origin 726,397): [evidence/x11-gtk-harness.png](evidence/x11-gtk-harness.png). It shows the post-action state: name `Grace Hopper`, checkbox ticked, status `Status: pressed 1`.

Tested details:

- `Pillow.ImageGrab.grab()` and `xwd -root` both fail with `X GetImage ... BadMatch` on WSLg XWayland root. This is environment-specific; normal Xorg may allow full-screen capture.
- `xwd -id <window>` succeeds. `src/hybrid_ui_agent/xwd.py` decodes ZPixmap TrueColor 24/32-bit into Pillow; no ImageMagick dependency.
- AT-SPI widget extents align with xwd’s outer-window origin on WSLg. `xdotool getwindowgeometry` reports a different CSD client position; do not use it for hitbox mapping.
- An immediate `xdotool mousemove ... click 1` was silently dropped in probes. Robust path: find window by pid+exact title, `windowfocus --sync`, `windowraise`, issue a plain `mousemove` (not `--sync`, which can block until timeout on WSLg even after the pointer moved), delay 180 ms, mousedown, delay 100 ms, mouseup. After that, the hitbox-center click changed `clicks: 0 → 1`.
- Typing and key delivery require the target WSLg window to be foreground/active. The backend focuses and raises the known window first. Tested with `type_text("hello")` + `key("BackSpace")` → entry value `hell`.
- Concurrent WSLg windows covering the same coordinates can intercept clicks; scoped window lookup and raise reduce but do not eliminate this. Use a dedicated desktop for unattended runs.

## Wayland evidence

### WSLg native Wayland (Weston/RDP)

Tested app launched with `GDK_BACKEND=wayland`:

- AT-SPI works: 17–27 nodes depending on CSD/titlebar; entry, checkbox, buttons, labels, actions, text all present.
- Semantic `invoke`, `set_text`, `focus` all work and changed the GTK signal state: `clicks=1`, `name="Grace Hopper"`, `enabled=true`.
- Extents are **window-local** (frame at 0,0), unlike X11.
- No Linux-side screenshot of native Wayland was found: `grim` reports `compositor doesn't support wlr-screencopy-unstable-v1`; `weston-screenshooter` segfaults; `ImageGrab`/`xwd` only see XWayland root and do not contain the native window; `weston-debug` unsupported.
- `xdotool` sees no native window and has no effect. `wtype` fails: `Compositor does not support the virtual keyboard protocol`.
- Therefore the agent records `screenshot unavailable` as a warning, leaves `screenshot: null`, and refuses a Wayland pixel click with `BackendUnavailable` before any input call. The integration test asserts no state change.

The complete standalone probe (29 KB report + scripts + raw evidence) is in [../research/WSLG_PROBE.md](../research/WSLG_PROBE.md).

### wlroots Wayland — headless Sway

`tests/start_sway_headless.sh` runs Sway 1.9 with:

```
WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1
XDG_RUNTIME_DIR=/tmp/sway-runtime
WAYLAND_DISPLAY=wayland-1
```

The harness runs as a real native Wayland client in a 1280×720 output. Agent capabilities:

- **grim screenshot works**: 1280×720 PNG, real pixels ([evidence/wlroots-wayland-harness.png](evidence/wlroots-wayland-harness.png)).
- **wtype typing works**: `set_text("")` + `focus` + `type_text("wayland is real")` → GTK `changed` state exactly `wayland is real`. A 250 ms pre-typing delay avoids a dropped first character on virtual-keyboard startup.
- **Focus state may lag**: initial AT-SPI snapshot had `focused_node_id: null`; `grabFocus` returned True; after typing, `focused_node_id` became the entry. `focus` verification therefore records `focus_state_reported`, accepts a native `True` only when no focus state is reported at all, and still fails if a different node is focused.
- **Wayland key chords are not exposed**: wtype named-key probes (`BackSpace`) returned exit 0 but did not modify the entry, so `WaylandBackend.key` raises `BackendUnavailable` rather than silently no-op.
- **Wayland pointer click remains disabled**: Sway IPC cursor commands and root `ydotool` probes did not produce a verified click on the GTK button. No claim is made for them.
- Window-origin caveat: in this headless test the window fills the 1280×720 output, so window-local hitboxes align with the grim image. A floating window would need a compositor origin provider; the prototype does not pretend otherwise.

## Real-app showcase — Mousepad 0.6.1, not a harness

The earlier GTK3 harness is useful for deterministic unit-level assertions, but the user asked for a **real installed desktop app**, not a bespoke test window. The showcase now runs **Mousepad 0.6.1**, the real Ubuntu text editor, on isolated displays. Evidence: `docs/showcase/real/raw/` and `scripts/showcase_real_app.py`.

| Lane | Real app | Inputs proven | Screen | Steps | Time | Final truth |
|---|---|---|---:|---:|---:|---|
| X11 | installed Mousepad 0.6.1 | AT-SPI focus, EditableText rewrite, xdotool End, xdotool Return×2 + typed signature, **hitbox pixel click on File menu**, AT-SPI Save | 900×620 Xvfb, origin 140,90 | 7 | ~7.0 s | buffer == disk == expected **786 chars** |
| Wayland | same Mousepad 0.6.1 | AT-SPI clear + focus, **wtype virtual keyboard types all 731 chars**, AT-SPI File-menu invoke, AT-SPI Save | 1280×720 Sway | 5 | ~8.1 s | buffer == disk == expected **731 chars** |

What the real app received, read back independently:

- AT-SPI text buffer equals the expected full document; not a truncated or synthetic copy.
- Window title showed a leading `*` after editing and lost it after real `File → Save`.
- `final-on-disk.md` equals both expected text and the buffer; SHA/diff verified by the runner.
- X11: File menu was opened by an actual `xdotool` hitbox click at the menu’s reported bounds. Popup menus are separate X windows, so the per-window `xwd` of the parent would black out the menu area; the runner intentionally skips that one frame and keeps the pre-click target bounds for the art.
- Wayland: grim captures the real File dropdown (`04-04-invoke-file-menu.png`) before Save. No harness, no browser page, no mock screenshot.
- `docs/showcase/real/raw/manifest.json` records every step, target hitbox, duration, buffer/disk state, frame path and frame origin.

## GIMP showcase — real image edit, real dialog, real overwrite

The second real-app showcase is **GIMP 2.10.36** (`gimp` + `libgail-common` on Ubuntu 24.04). GIMP exposes a rich AT-SPI tree (~1,100 nodes: menu bar and every menu item, real dialog, push buttons, spin buttons). The scenario is deliberately harder than typing/saving text: edit actual pixels through GIMP’s menus, interact with a real GEGL plugin dialog, apply a geometric transform, and overwrite the PNG on disk. Evidence: `docs/showcase/gimp/raw/` and `scripts/showcase_gimp.py`.

| Step | Real AT-SPI semantic action | Real app state / proof |
|---:|---|---|
| 1 | `Colors → Invert` (`invoke` menu item, AT-SPI `click`) | colours inverted; window title gains `*`; file still original until export |
| 2 | `Filters → Blur → Gaussian Blur…` | real **Gaussian Blur** dialog opens; accessible `Size X = 1.50`, `Size Y = 1.50`; OK button `n1120` at screen `894,687 85×29` |
| 3 | press dialog **OK** using native AT-SPI `click` action | plugin applies blur; dialog closes; title still modified |
| 4 | `Image → Transform → Flip Horizontally` | image mirrored in GIMP |
| 5 | `File → Overwrite source.png` | GIMP PNG plugin writes actual file; status bar `Image exported to …/source.png`; file bytes change |

- **Interaction:** 5/5 steps ok, **pure AT-SPI semantic — zero pointer events, zero synthetic keys**. GIMP is GTK2/X11; isolated on private **Xvfb 1600×1000**. No native Wayland claim.
- **Why full-screen crop:** GIMP dialogs are separate X11 windows; a per-window `xwd` of the main frame would black out the dialog. The runner captures the private Xvfb root and crops to the GIMP frame bounds (origin 200,100), so the dialog screenshot is real and coordinate-compatible. This works on Xvfb even though WSLg root capture fails.
- **GTK2 dialog nuance:** AT-SPI exposes `click`, `press`, `release` on the OK button. Sending `press` returns true but leaves the modal dialog open; the full `click` action activates OK and lets the filter finish. The trace explicitly records `native_action: "click"`.
- **Independent pixel proof** (`source-original.png` vs `source-final.png`, 960×640 both):
  - exported SHA changes; original 34,538 bytes → final 96,231 bytes (direct run `sha256 396e4538…`; GIMP exporter metadata can change byte checksum slightly per run, pixel proof is stable);
  - MAE vs Pillow **inverted + mirrored + GaussianBlur(1.5)** expectation = **2.332**; vs sharp inverted+mirrored = **5.097**;
  - edge energy **44.25 → 17.182** (blur softens); mean RGB `[23.63,52.40,66.87] → [232.98,205.60,190.17]`.
- **Frames:** 7 real PNGs: initial, after invert, dialog-open, dialog crop, after blur, after flip, after overwrite (all 1394×778; origin 200,100).
- **Reproduce:** `PYTHONPATH=src python3 scripts/showcase_gimp.py` (takes ~35–45 s including GIMP startup) — or via MCP tool `ui_demo_gimp`.
- **Art:** `docs/showcase/gimp-control-room.png`, `docs/showcase/gimp-control-room-hero.png`, `docs/showcase/gimp-run.gif`.

## WSLg vs wlroots matrix (what is implemented vs what is only possible)

| Path | WSLg X11 | WSLg native Wayland (Weston) | Sway headless Wayland |
|---|---|---|---|
| AT-SPI observation | Verified | Verified | Verified |
| semantic invoke/set_text/focus | Verified | Verified | Verified |
| app screenshot | Verified via per-window xwd | Not available via tested compositor APIs → warning | Verified via grim |
| pointer click | Verified via xdotool + hitbox | Not available → fail closed | Not verified → fail closed |
| keyboard text | Verified via xdotool | Unsupported protocol → fail closed | Verified via wtype |
| key chord | Verified (`BackSpace`) | Unsupported → fail closed | Not verified → fail closed |

## MCP validation — agent-agnostic drive

The DSH bundle in `integrations/dsh-mcp/` was installed with `plugin_manager install_bundle`. It inserted `@deepseek-ai/dsh-mcp-client` with `serverName: hybrid_ui`; the tools appeared live in this session:

`mcp__hybrid_ui__ui_doctor`, `mcp__hybrid_ui__ui_list_apps`, `mcp__hybrid_ui__ui_snapshot`, `mcp__hybrid_ui__ui_act`, `mcp__hybrid_ui__ui_demo_mousepad`, `mcp__hybrid_ui__ui_demo_gimp`.

A separate agent session (`mcp-tester`) was asked to use only the MCP tools. Its verified results:

- `ui_doctor`: ok, server `hybrid-ui-agent 0.1.0`, Linux WSL2, xdotool/xwd/grim/wtype/Xvfb/sway/mousepad present; effective policy `allow_pixel_input=false`, initially `allowed_apps=["mousepad"]` after fixing WSL env forwarding in the bundle command (now widened to `["mousepad","gimp"]`).
- `ui_act {kind:"click",x:100,y:100}` **before any snapshot**: clean `no_snapshot` error and no side effect.
- `ui_demo_mousepad {backend:"wayland-sway"}`: 5/5 steps ok; `buffer_chars=731`, `buffer_lines=21`, `disk_bytes=733`, `title_modified=false`, `buffer_matches_disk/buffer_matches_expected/final_disk_matches_expected=true`, `doc_sha256=0ed87adc…`; **real PNG image block reached the other agent** (1280×720 grim frame, sha256 `f053df3a…`).
- `ui_demo_mousepad {backend:"x11"}`: 7/7 steps ok; `buffer_chars=786`, `buffer_lines=23`, `disk_bytes=788`, all match flags true, `doc_sha256=e6dbb80c…`; 900×620 xwd image.
- Automated raw-MCP loop test: `ui_snapshot` then `ui_act set_text`, `invoke File`, `invoke Save` all ok; Mousepad's buffer and saved disk file equal the new text. `ui_act` before snapshot returns clean `no_snapshot`.
- Local protocol tests cover initialize/tools/tools.list/notifications/ping/unknown tool and both demos over raw stdio.

The new **GIMP demo over MCP** was called live through DSH as `mcp__hybrid_ui__ui_demo_gimp {include_image:true}` and returned both real image blocks (final GIMP window 1394×778 and exported PNG 960×640), 5/5 semantic steps, dialog 1.50/1.50, and `file_changed/same_dimensions/blur_softens_edges = true`. `test_mcp_demo_gimp_returns_real_edit_dialog_export_proof` reproduces this over raw stdio.

A separate agent session (`mcp-tester`) also drove the GIMP tool using only MCP: `ui_doctor` reported `allowed_apps=["mousepad","gimp"]`, `allow_pixel_input=false`, `gimp=/usr/bin/gimp`; `ui_demo_gimp` returned 5/5 semantic steps, dialog bounds `615,409 370×313`, OK `894,687 85×29`, both dialog parameters `1.50`, final 960×640 with mean RGB `[232.98,205.60,190.17]` and MAE 2.332. **Both image blocks reached that other agent**: the final GIMP window (1394×778) and exported PNG (960×640). Its run produced a different PNG metadata checksum (`11f6075d…`, same 96,231 bytes) while pixel metrics matched — confirming the pixel proof, not a fixed byte checksum, is the invariant.

No file edits or non-MCP desktop actions were made by the tester. This is the evidence that the server is driven by a different agent through the standard protocol, not just internal function calls.

## CUA Driver external evaluation (not part of the default pytest suite)

CUA Driver 0.85.0 was installed in WSL for isolated evaluation (not registered in DSH, never pointed at the visible desktop). Reproduce with `scripts/cua_eval.py` and `scripts/cua_compose_eval.py`; both write to `artifacts/cua-evidence/`. The raw output of the recorded run is not included in this repository.

- `scripts/cua_eval.py` on private Xvfb 1400×900 + real Mousepad: legacy MCP `list_apps`/`list_windows`/`get_window_state` returned a real 25-element AT-SPI tree + 640×480 PNG; targeted `type_text` via `element_token s00000001:22` inserted 40 chars by AT-SPI; background `invoke_menu ["File","Save"]` resolved the menu and dispatched via accessibility (`route: accessibility`, `effect: unverifiable`, background delivery); independent disk read matched typed-prefix + original text. Default MCP `apps {}` listed Mousepad; `--pid` mode exposed only `computer`, whose `{}` observation returned text + image. All checks passed (`results.json`).
- `scripts/cua_compose_eval.py`: both stdio MCP servers ran independently on the same isolated Mousepad with sequential one-writer ownership — CUA read → `hybrid_ui` `ui_act set_text` (`text_confirmed:true`) → CUA re-read saw the new text/old gone → `hybrid_ui` File→Save → disk matched buffer → CUA final read saw the saved text. All five checks passed (`composition.json`).
- **Not tested:** CUA foreground/Wayland/browser paths, CUA Cloud/Spaces/Lume/CUA-S1/Cua Bench, DSH registration or any benchmark. CUA's own report `effect: unverifiable` is why our script checks the disk independently.

## Extension self-test — hybrid-verify (standalone, not in default pytest count)

`extensions/cua_hybrid_verify/selftest.py` → **17 PASS**. It tests `verify_file` (confirmed/refuted/unverifiable), the GIMP pixel oracle on the real exported PNG (MAE 2.332), upgrade of the **actual archived CUA Mousepad receipt** from `effect:"unverifiable"` → `"confirmed"` using the real saved text, tamper rejection, and an MCP stdio initialize/tools/list/upgrade round-trip. Run: `PYTHONPATH=src python3 extensions/cua_hybrid_verify/selftest.py`. Evidence: `extensions/cua_hybrid_verify/evidence/demo-receipt.json`.

## Not tested yet

- Full Ubuntu GNOME Wayland or Xorg VM, xdg-desktop-portal ScreenCast/RemoteDesktop, libei.
- Qt, GTK4, Electron/Chromium, Firefox, LibreOffice, terminal emulators, native canvas apps.
- HiDPI scaling, multiple monitors, monitor rotation, WSLg display changes.
- Non-GTK AT-SPI implementations that return different extents or omit states.
- Live local or remote VLM planning; only planner parsing/transport is unit-tested.
- Long-running unattended sessions, event-driven observation, multi-app workflows, rollback/confirmation UI.

Those are scope boundaries, not hidden assumptions. The tested claims are the matrix above.
