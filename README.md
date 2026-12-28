<p align="center">
  <a href="docs/showcase/control-room.png"><img src="docs/showcase/control-room-hero.png" width="960" alt="Control Trace: real Mousepad 0.6.1 evidence from isolated X11 and Sway Wayland runs, with actual hitboxes, a File-menu click pointer, disk-vs-buffer checks and app-received state."></a>
</p>

<h1 align="center">hybrid-ui-agent</h1>

<p align="center"><strong>Sees the accessibility tree. Acts on it. Then checks that the app really changed.</strong></p>

<p align="center">
  <a href="#what-is-actually-real">What is real</a> ·
  <a href="#mcp--use-it-from-any-agent">MCP</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#tests">Tests</a> ·
  <a href="#honest-limits-and-next-milestones">Limits</a>
</p>

---

An agent runtime for real Linux desktop apps. It works in this order: read the operating system’s accessibility tree first, act through semantic AT-SPI actions, use hitbox coordinates only inside a trusted visible target, and use pixels/keyboard injection only as an explicit, policy-gated fallback. It is not a mock and not just a diagram — the repository drives **real installed desktop apps** on isolated displays: Mousepad 0.6.1 for text on X11 + Wayland, and GIMP 2.10.36 for a real image edit, plugin dialog and PNG overwrite. It checks what the app actually received, and exposes the runtime to any agent through **MCP**.

> **Status:** a working vertical slice, tested on Ubuntu 24.04 with private Xvfb and headless wlroots/Sway displays. It is the *eyes + hands + safety gate + MCP server + planner socket* — not a live autonomous VLM agent. No local VLM is bundled; a model endpoint can drive it through the OpenAI-compatible planner adapter, or an external agent can call the MCP tools (`docs/MCP.md`).

## Real app, real clicks — Mousepad 0.6.1

**No mock UI, no browser page.** “META RESEARCH” in the captures is the working title of the study this prototype came from. It has no connection to Meta Platforms. These animations are built from the untouched frames of real Mousepad runs. The overlays are actual AT-SPI hitboxes and click points from the trace. Both runs are isolated, so the user's keyboard/pointer and visible WSLg windows are untouched.

<p align="center">
  <a href="docs/showcase/x11-run.gif"><img src="docs/showcase/x11-run.gif" width="48%" alt="Animated real Mousepad X11 run: seven steps, hitbox click on File, typed signature, Save, buffer equals disk."></a>
  &nbsp;
  <a href="docs/showcase/wayland-run.gif"><img src="docs/showcase/wayland-run.gif" width="50%" alt="Animated real Mousepad Wayland run: wtype types the document, File menu opens with real dropdown, Save, buffer equals disk."></a>
</p>

| Real Mousepad run | Actions | Ground truth | Art |
|---|---:|---|---|
| **X11 on private Xvfb** | 7 steps, ~7.0 s | AT-SPI buffer == disk == expected **786 chars / 788 bytes**; title `*` clears after Save | [X11 GIF](docs/showcase/x11-run.gif) · [final frame](docs/showcase/real/raw/mousepad-x11/frames/07-07-invoke-save.png) |
| **Wayland native on private headless Sway** | 5 steps, ~8.1 s | AT-SPI buffer == disk == expected **731 chars / 733 bytes**; wtype types all 731 chars; real File dropdown | [Wayland GIF](docs/showcase/wayland-run.gif) · [menu frame](docs/showcase/real/raw/mousepad-wayland-sway/frames/04-04-invoke-file-menu.png) |

- **Full Control Trace poster:** [control-room.png](docs/showcase/control-room.png) · [interactive HTML](docs/showcase/control-room.html) · [hero crop](docs/showcase/control-room-hero.png)
- **Raw proof:** `docs/showcase/real/raw/manifest.json`, per-step `trace.json`, `snapshots.json`, untouched frames, `final-on-disk.md` and `expected-final.md`.
- **Reproduce:** `PYTHONPATH=src python3 scripts/showcase_real_app.py` (X11 + Sway); see [docs/TESTING.md](docs/TESTING.md#real-app-showcase--mousepad-061-not-a-harness).
- **Why isolated:** X11 was visible sharing WSLg focus and could receive the user's typing; normal automation now uses private Xvfb / private Sway. See [X11 vs Wayland safety](docs/X11_VS_WAYLAND_SAFETY.md).

## More complex: real GIMP edit — Invert → Gaussian Blur → Flip → Overwrite

The real installed **GIMP 2.10.36** gets a harder job: edit an actual 960×640 PNG through its menus and a real plugin dialog, then overwrite the file on disk. **All five actions are pure AT-SPI semantic actions — zero pointer events, zero synthetic keys.**

<p align="center">
  <a href="docs/showcase/gimp-control-room.png"><img src="docs/showcase/gimp-control-room-hero.png" width="960" alt="GIMP Control Trace: real GIMP 2.10.36 on isolated Xvfb, Invert, Gaussian Blur dialog with real OK button, Flip Horizontally, Overwrite; real before/after screenshots and pixel proof."></a>
</p>

<p align="center">
  <a href="docs/showcase/gimp-run.gif"><img src="docs/showcase/gimp-run.gif" width="560" alt="Animated real GIMP run: colours invert, the Gaussian Blur dialog opens, OK is activated via AT-SPI, the image flips horizontally and GIMP overwrites the PNG."></a>
</p>

1. **Colors → Invert** — real colour inversion of the image.
2. **Filters → Blur → Gaussian Blur…** — real GEGL dialog opens (Size X/Y **1.50**).
3. **OK** — pressed with the AT-SPI `click` action on the dialog’s real **OK** button.
4. **Image → Transform → Flip Horizontally** — real mirror transform.
5. **File → Overwrite source.png** — GIMP’s real PNG exporter overwrites the file; status bar confirms `Image exported to …/source.png`.

| Proof | Result |
|---|---|
| Steps / mode | **5/5 ok**, all semantic AT-SPI; **GIMP 2.10.36**, private **Xvfb** 1600×1000, no visible WSLg window; ~16.94 s actions excluding startup |
| Real export | `source.png` changed on disk; **960×640**, **96,231 bytes**, sha256 `396e4538…` (direct showcase run); original size 34,538 bytes |
| Pixel transform check | MAE **2.332** vs Pillow’s inverted+mirrored+Gaussian 1.5 expectation (sharp expectation MAE 5.097) |
| Blur check | edge energy **44.25 → 17.182**; mean RGB `[23.63,52.40,66.87] → [232.98,205.60,190.17]` |
| Art / raw | [GIMP Control Trace poster](docs/showcase/gimp-control-room.png) · [interactive HTML](docs/showcase/gimp-control-room.html) · [hero](docs/showcase/gimp-control-room-hero.png) · [GIF](docs/showcase/gimp-run.gif) · raw: `docs/showcase/gimp/raw/manifest.json`, `trace.json`, `snapshots.json`, `source-original.png`, `source-final.png`, 7 frames |
| Reproduce | `PYTHONPATH=src python3 scripts/showcase_gimp.py` — or call MCP `ui_demo_gimp` |

**Honest scope:** this GIMP is 2.10.36 (GTK2) on X11 only; no native Wayland claim. No pointer or keyboard fallback was used. The exported PNG checksum can vary slightly between GIMP runs due exporter metadata; pixels/proof metrics are verified, and the raw run above is archived untouched.

## Deterministic GTK3 harness evidence

<p align="center">
  <a href="docs/evidence/x11-gtk-harness.png"><img src="docs/evidence/x11-gtk-harness.png" width="300" alt="Real GTK3 harness on X11 after the agent pressed the button, typed Grace Hopper and toggled the checkbox."></a>
  &nbsp;&nbsp;
  <a href="docs/evidence/wlroots-wayland-harness.png"><img src="docs/evidence/wlroots-wayland-harness.png" width="480" alt="Real GTK3 harness on a headless Sway Wayland compositor, captured by the agent with grim."></a>
</p>

<p align="center"><sub>These two earlier frames use the purpose-built GTK3 harness for deterministic low-level tests (signals, screenshot mapping, click, typing). <strong>Real-app evidence is the Mousepad and GIMP Control Traces above.</strong></sub></p>

## What is actually real

| Capability | State | Evidence |
|---|---|---|
| AT-SPI2 observation → normalized node tree | **Real, working** | Real GIMP 2.10.36 (~1,100 nodes: menus, dialog, spin buttons) + Mousepad 0.6.1 + GTK3 harness; roles, names, values, states, actions, hitboxes |
| Semantic `invoke` on buttons/checkboxes/other actions | **Real, working** | Real GIMP menus + Gaussian Blur dialog OK (AT-SPI `click`), Mousepad menu Save; app state + exported file confirm change |
| Editable text via AT-SPI EditableText | **Real, working** | Entry `changed` signal and read-back value match |
| Focus via AT-SPI Component | **Real, working** | WSLg focused state confirmed; Sway may delay reporting focus |
| Re-observe → plan → act → verify loop | **Real, working** | Every step takes a fresh snapshot and reports what changed |
| Default-deny safety policy | **Real, working** | Unit tests + GUI tests prove blocked actions have no side effects |
| X11 per-window screenshot | **Real, working in WSLg** | `xwd -id` + pure-Pillow XWD decoder; full-screen XGetImage fails BadMatch here |
| X11 hitbox coordinate click / typing / key | **Real, working** | Tested via `xdotool` with focus/raise + settle; actual GTK signal state confirms |
| Wayland AT-SPI2 semantics | **Real, working** | Native Wayland on WSLg and on Sway; app signal state re-read after each semantic action |
| Wayland screenshot | **Real on wlroots/Sway** | `grim` produced a 1280×720 PNG; unavailable on WSLg’s Weston (unsupported protocol) |
| Wayland typing | **Real on wlroots/Sway** | `wtype` virtual-keyboard protocol; unavailable on WSLg’s Weston |
| Wayland coordinate click / key chords | **Not yet verified — fails closed** | No portal/libei or privileged uinput adapter yet; never silently reuses X11 coordinates |
| Local VLM/LLM brain | **Pluggable socket, not bundled** | Scripted deterministic planner + OpenAI-compatible HTTP planner adapter (unit-tested with fake transport; no live model is installed) |
| MCP server (any agent) | **Real, working** | Stdio JSON-RPC server `python -m hybrid_ui_agent.mcp_server`; DSH bundle installed as `hybrid_ui`; real Mousepad demo returned buffer/disk proof + screenshot through MCP |
| Multi-step real-app image edit + export | **Real, working** | GIMP 2.10.36 on private Xvfb: Invert → Gaussian Blur dialog + OK → Flip → overwrite PNG; 5 pure semantic actions, pixel proof, file changed |

For the full empirical X11-vs-Wayland WSLg comparison, including what failed and why, read [research/WSLG_PROBE.md](research/WSLG_PROBE.md).

## Quick start

Ubuntu 24.04 under WSLg is the tested path. From the project root:

```bash
sudo apt-get update
sudo apt-get install -y python3-pyatspi gir1.2-atspi-2.0 gir1.2-gtk-3.0 \
  python3-pil python3-pytest xdotool x11-utils xvfb weston grim
# For real-app demos + Wayland fallback validation:
# apt-get install -y mousepad gimp libgail-common wtype sway grim

export PYTHONPATH=src
python3 -m hybrid_ui_agent doctor --display-backend x11
```

The AT-SPI bus normally starts automatically. If not, activate it once:

```bash
gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus \
  --method org.a11y.Bus.GetAddress
# fallback if D-Bus activation is unavailable:
nohup /usr/libexec/at-spi-bus-launcher --launch-immediately &
```

### Observe the real desktop

```bash
# Normalized accessibility snapshot of one app (pid or app name scoped)
PYTHONPATH=src python3 -m hybrid_ui_agent snapshot \
  --app-name hybrid-agent-test-x11 --display-backend x11 \
  --screenshot /tmp/atlas-shot.png -o /tmp/snapshot.json

# All apps (can be large; use --max-nodes)
PYTHONPATH=src python3 -m hybrid_ui_agent snapshot -o /tmp/all.json
```

### Run a scripted real action plan

Plans are deterministic and auditable. `target_name` / `target_role` / `target_containing` are resolved against the **fresh** snapshot before each step.

```json
{
  "steps": [
    {"kind": "invoke", "target_name": "Press me", "target_role": "push button"},
    {"kind": "set_text", "target_name": "Your name", "target_role": "text", "text": "Grace Hopper"},
    {"kind": "invoke", "target_name": "Enable feature", "target_role": "check box"},
    {"kind": "focus", "target_name": "Your name", "target_role": "text"}
  ]
}
```

```bash
PYTHONPATH=src python3 -m hybrid_ui_agent run \
  --plan tests/plans/semantic_smoke.json \
  --app-name hybrid-agent-test-x11 \
  --trace /tmp/agent-trace.json
```

The harness at `tests/gtk_harness_app.py` is a real GTK3 app, not a stub. Start it yourself on either backend:

```bash
bash tests/run_gtk_harness.sh x11       # or: bash tests/run_gtk_harness.sh wayland
# ... run the agent ...
bash tests/stop_gtk_harness.sh
```

### Pixel fallback is opt-in

Default policy allows only semantic AT-SPI actions (`invoke`, `set_text`, `focus`, `wait`). Coordinate/keyboard fallback requires both an explicit flag and a scope:

```bash
PYTHONPATH=src python3 -m hybrid_ui_agent run \
  --plan tests/plans/pixel_smoke.json \
  --allowed-app hybrid-agent-test-x11 \
  --allow-pixel-input --display-backend x11
```

The click is accepted only if `(x,y)` is inside the smallest showing, enabled, non-sensitive, non-structural hitbox from the current snapshot. It is not a raw arbitrary-coordinate tool by default.

### Plug a local model into the brain socket

`OpenAICompatiblePlanner` posts a compact snapshot + goal to any OpenAI-compatible `/chat/completions` endpoint (default: local Ollama at `http://127.0.0.1:11434/v1`). The model proposes one JSON action; the same safety policy still validates it.

```bash
# Example once a capable local vision/text model is running at that endpoint:
PYTHONPATH=src python3 -m hybrid_ui_agent run \
  --model qwen2.5vl:3b \
  --base-url http://127.0.0.1:11434/v1 \
  --goal "Press the button, rename the person to Grace Hopper and enable the feature." \
  --app-name hybrid-agent-test-x11 --trace /tmp/model-trace.json
```

No model is bundled or auto-downloaded. The adapter is unit-tested with a fake transport; live model quality is not claimed yet.

## MCP — use it from any agent

The runtime is agent-agnostic. `hybrid_ui_agent.mcp_server` is a standard **MCP stdio** server (JSON-RPC 2.0, no client-specific code) exposing:

| MCP tool | What it does |
|---|---|
| `ui_list_apps` | List AT-SPI applications |
| `ui_snapshot` | Read nodes + hitboxes and optionally attach a real screenshot image |
| `ui_act` | Execute one policy-validated action on the last snapshot, re-observe and return the diff |
| `ui_demo_mousepad` | Run the fixed, safe **real Mousepad 0.6.1** demo on private Xvfb or private headless Sway; returns trace, buffer==disk proof and real screenshot |
| `ui_demo_gimp` | Run the **real GIMP 2.10.36** edit on private Xvfb (Invert → Gaussian Blur dialog OK → Flip → Overwrite); returns 5-step trace, real dialog metadata, pixel proof, final GIMP screenshot and exported PNG |
| `ui_doctor` | Environment, tools, apps and effective safety policy |

A ready-made bundle for DeepSeek Harness (DSH) is in `integrations/dsh-mcp/` ([DSH integration details](docs/MCP.md#dsh-integration)) and registers the server as `hybrid_ui`; tools appear as `mcp__hybrid_ui__ui_*`. Its policy restricts semantic actions to `mousepad` and `gimp` and keeps pixel fallback **off**; both built-in demos are still usable because they are fixed plans on isolated displays.

```json
{"name":"ui_demo_mousepad","arguments":{"backend":"wayland-sway","include_image":true}}
```

A separate agent session made this exact call through DSH and got a real final Mousepad screenshot with `buffer_chars=731`, `disk_bytes=733`, `buffer_matches_expected=true`, `final_disk_matches_expected=true`. A safe `ui_act` before any snapshot was also verified to fail with `no_snapshot`.

The GIMP demo is live too:

```json
{"name":"ui_demo_gimp","arguments":{"include_image":true}}
```

This was also called through DSH, and both real image blocks reached the agent: the final GIMP window screenshot and the exported 960×640 PNG. The result was 5/5 semantic steps with the real Gaussian Blur dialog, `file_changed=true`, `same_dimensions=true`, `blur_softens_edges=true`, and MAE 2.332 against the expected transform.

Any MCP client can launch the server; config, schema, env controls and safety notes: [docs/MCP.md](docs/MCP.md).

## Tests

```bash
PYTHONPATH=src python3 -m pytest tests -q
```

**41 tests pass in the default isolated run** on Ubuntu 24.04 / headless displays: **33 non-GUI tests + 8 real GUI tests**. Six additional visible-WSLg acceptance tests are opt-in; all passed before they were isolated from normal runs.

- **33 non-GUI tests**: models, geometry, policy/default-deny, planner parsing, fake-agent loop, editing confirmation, ambiguity handling, plus 2 MCP stdio protocol/tool-discovery tests.
- **8 real GUI tests in the default run — no visible desktop, no focus stealing:**
  - **Real Mousepad X11 (1):** installed desktop editor on private Xvfb — AT-SPI focus/edit, End + xdotool typing, real File-menu hitbox click, Save, buffer == disk == expected 786 characters.
  - **Real Mousepad Wayland (1):** same real app native on isolated Sway — wtype types the full 731-character document, AT-SPI opens File/Save, buffer == disk == expected.
  - **MCP real Mousepad demos (2):** the same two demos called through the stdio MCP server: `ui_demo_mousepad` for X11 and Wayland returns verified proof and a real PNG image block.
  - **MCP live control loop (1):** raw MCP client calls `ui_snapshot` → `ui_act set_text` → `ui_act invoke File` → `ui_act invoke Save` on real Mousepad under Xvfb; disk and buffer both equal the new text.
  - **MCP real GIMP demo (1):** `ui_demo_gimp` over raw stdio: 5 pure semantic steps on real GIMP 2.10.36 under private Xvfb, real Gaussian Blur dialog OK, image flip, PNG overwrite; exported pixels match the expected transform; two PNG image blocks returned (GIMP window + exported artwork).
  - **GTK3 harness on Xvfb (1):** seven-step mixed semantic + pixel scenario (invoke, hitbox click, edit, key, typing, checkbox) confirmed by real GTK signals.
  - **GTK3 harness on Sway (1):** grim screenshot (1280×720) + wtype typing + menu/control actions.
- **6 visible-WSLg acceptance tests — opt-in (`AGENT_INTERACTIVE_DESKTOP_TESTS=1`)**: earlier X11/native-Wayland semantic loop, xwd mapping, xdotool click, typing/BackSpace, and the honest Weston screenshot/input gap test. They are opt-in because visible WSLg windows share the user's keyboard/focus.

Run unit tests only: `PYTHONPATH=src python3 -m pytest tests -m "not integration"`.

Tests need a graphical AT-SPI session. Integration modules skip automatically elsewhere. CI (`.github/workflows/ci.yml`) runs the unit suite on `ubuntu-24.04` and expects the GUI suites to skip on a headless runner. See [docs/TESTING.md](docs/TESTING.md) for the exact environment, test matrix and known WSLg gaps.

## Architecture in one view

<p align="center">
  <a href="docs/assets/hybrid-ui-agent-loop.svg"><img src="docs/assets/hybrid-ui-agent-loop.svg" width="940" alt="The loop: Plan, Observe, Gate, Act, Verify. A scripted plan or local model proposes an action; a fresh AT-SPI2 snapshot feeds a default-deny policy gate; semantic AT-SPI actions or an explicitly opted-in X11/Wayland fallback run; the agent settles, re-reads and diffs before writing the trace."></a>
</p>

The key rule is **read → act → read again**. A native call returning `True` is recorded, but the test suite validates against the app’s own signal handlers and a fresh snapshot. If the app did not change, verification says so.

<details>
<summary><strong>Text version of the loop</strong></summary>

```text
goal ──► Planner ({scripted | OpenAI-compatible local model})
             │ proposed action
             ▼
  AtspiObserver.snapshot() ──► normalized Snapshot (ids, roles, names, states,
             ▲                  actions, values, hitboxes, screenshot metadata)
             │ fresh observation before every step
             ▼
       SafetyPolicy.validate(action, snapshot)  ← default deny, app scope,
             │                                     hitbox + sensitive gates
             ▼
   semantic AT-SPI action OR opt-in display backend
   (invoke / set_text / focus)   (X11: xdotool, xwd; Wayland: wtype, grim, fail-closed click)
             │
             ▼
   settle → re-observe → diff states/values/focus → trace
```

</details>

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · safety model: [docs/SECURITY.md](docs/SECURITY.md) · **X11 vs Wayland safety:** [docs/X11_VS_WAYLAND_SAFETY.md](docs/X11_VS_WAYLAND_SAFETY.md) · evidence: [docs/TESTING.md](docs/TESTING.md) · WSLg probe: [research/WSLG_PROBE.md](research/WSLG_PROBE.md).

## Related work — generalize with CUA

[**trycua/cua**](https://github.com/trycua/cua) is the broad open-source computer-use stack for the next layer beyond our Linux slice: Cua Driver (native GUI + browser automation over CLI/MCP/SDK for macOS, Windows and Linux, with background delivery and exact refusals), Cua Cloud, Spaces, Lume, the `cua` SDK, CUA-S1 small models, and Cua Bench. We pinned it at `77757a6` (2026-12-24), added a reference clone + research note, and **installed CUA Driver 0.85.0 in WSL for isolated evaluation**: real Mousepad AT-SPI tree + screenshot, targeted `type_text`, and a background File→Save verified on disk all worked on private Xvfb. It is **not registered in DSH, not given the live desktop, and not benchmarked here**; reproduce it with `scripts/cua_eval.py`.

The two are complementary: **CUA generalizes across OSes/browsers and evaluation**, while **hybrid-ui-agent** contributes the strict Linux AT-SPI + policy + hitbox model and reproducible real-app evidence (Mousepad/GIMP). We verified a side-by-side MCP handoff on the same isolated Mousepad: CUA read the real tree + PNG → `hybrid_ui` edited the buffer → CUA confirmed the change → `hybrid_ui` invoked Save with disk match → CUA confirmed the saved state. Next steps are optional DSH registration and borrowing CUA's one-use capture IDs, permission manifests and exact refusal codes. Details, evidence, licence boundaries (MIT / FSL / AGPL components) and the honest “not yet tested” list: [docs/RELATED_WORK.md](docs/RELATED_WORK.md).

**Custom extension built from those learnings:** [`extensions/cua_hybrid_verify/`](extensions/cua_hybrid_verify/) — **`hybrid-verify`**, an MCP sidecar that upgrades CUA's honest `effect:unverifiable` File→Save receipts only when an independent oracle proves it (file sha/text, GIMP pixel transform, fresh AT-SPI readback). Real archived CUA receipt upgraded to `confirmed`; 17 selftests pass; no CUA fork, no desktop input. See the [custom SVG](extensions/cua_hybrid_verify/cua-hybrid-extension.svg) and [README](extensions/cua_hybrid_verify/README.md).

## Honest limits and next milestones

1. **Wayland pointer fallback is unsupported here.** WSLg Weston exposes neither `wlr-screencopy` nor virtual-keyboard; Sway headless supports grim + wtype but not a working pointer path in our probes. Production Wayland clicking needs an `xdg-desktop-portal` RemoteDesktop/libei adapter (GNOME/KDE) or a deliberately privileged `uinput` bridge. It fails closed today.
2. **Wayland coordinates are window-local.** X11 AT-SPI extents on WSLg align with the outer-window xwd origin; Wayland extents are relative to the window. A window-origin provider is required before mapping those hitboxes to full-output screenshots on a floating desktop. Our Sway test uses a full-output window and calls this out.
3. **Toolkit coverage:** the real tested apps are Mousepad 0.6.1 (GTK3) and GIMP 2.10.36 (GTK2); both expose AT-SPI. Qt, GTK4, Electron/Chromium, terminals and custom canvas need their own probes; AT-SPI quality varies. GIMP 2.10 is X11-only here.
4. **Environment coverage:** WSLg + private Xvfb + headless Sway. Not yet tested in a full Ubuntu GNOME Wayland/Xorg VM, HiDPI, multi-monitor, or Wayland portals. General cross-OS/browser coverage is CUA's track, not ours yet.
5. **Brain:** no live local VLM is installed. The planner socket exists and is tested; model quality/tool-use robustness is the next milestone.
6. **Safety policy is an application guardrail, not a kernel sandbox.** It blocks dangerous actions within this tool; it does not stop a malicious process already running as your user.

The hybrid approach is worth building, but it must be honest about protocol and permission boundaries rather than pretending all Linux desktops expose one uniform screen. Here is the real first slice to extend.

## Evidence and licence

The screenshots and measurements are from the recorded runs and are not retouched. In the JSON traces and logs, local folder paths are replaced with `<repo>` and one unrelated window title is redacted.

[MIT](LICENSE)
