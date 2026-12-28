# Architecture

## The core idea

Most “computer-use agents” look at pixels first and guess where to click. This runtime does the opposite:

1. **Read structure** from the operating system’s accessibility bus (AT-SPI2 on Linux).
2. **Act semantically** when an accessible control exposes a real action.
3. **Fall back to geometry** only when policy allows it and the target is a trusted, visible hitbox.
4. **Read again** after every action and report the diff.

That division matters on Linux:

- AT-SPI is a D-Bus protocol and is largely independent of the display server. Both X11 and native Wayland apps can expose it.
- X11 lets a local helper see and inject global pointer/keyboard events.
- Native Wayland intentionally isolates clients. Global capture/input requires compositor protocols or a desktop portal. A runtime that assumes X11 coordinates work everywhere is unsafe and usually wrong.

This first slice implements the real AT-SPI path, a working X11 fallback, a working wlroots/Sway Wayland capture+typing path, and **fails closed** where a verified Wayland pointer backend is missing.

## Components

```
src/hybrid_ui_agent/
├── models.py          Rect, UINode, Screenshot, Snapshot, Action, ActionResult
├── atspi_observer.py  pyatspi tree walk, label inference, states/text/actions,
│                      semantic do_action / set_text / grabFocus
├── policy.py          default-deny SafetyPolicy + trusted hitbox selection
├── planner.py         Planner protocol, ScriptedPlanner, OpenAICompatiblePlanner,
│                      compact model-facing snapshot projection
├── backends.py        X11Backend (xdotool, ImageGrab, xwd), WaylandBackend
│                      (grim, wtype, fail-closed click/key)
├── xwd.py             pure-Pillow XWD TrueColor decoder
├── agent.py           HybridAgent: observe→plan→validate→execute→verify loop
├── mcp_server.py      agent-agnostic MCP stdio server (6 tools + image content)
└── cli.py             doctor / snapshot / run
```

The MCP bridge is a thin protocol adapter over the same `HybridAgent` and policy — it is not DSH-specific. `integrations/dsh-mcp/` is an optional DSH bundle that launches the stdio server inside WSL. Tests and the real GTK3 harness live in `tests/`; raw WSLg experiments and the probe report live in `research/`; real Mousepad and GIMP showcase evidence and runners live under `docs/showcase/` and `scripts/showcase_real_app.py` / `scripts/showcase_gimp.py`.

## Observation model

`AtspiObserver.snapshot()` walks the AT-SPI desktop and normalizes every accessible node to:

```json
{
  "id": "n0010",
  "parent_id": "n0009",
  "role": "push button",
  "name": "Press me",
  "description": "",
  "value": null,
  "bounds": {"x": 740, "y": 540, "w": 94, "h": 34},
  "states": ["enabled", "focusable", "sensitive", "showing", "visible"],
  "actions": ["click"],
  "children": [],
  "depth": 2,
  "app": "hybrid-agent-test-x11",
  "pid": 944,
  "enabled": true,
  "showing": true,
  "focused": false,
  "editable": false,
  "redacted": false,
  "name_source": "native"
}
```

Design decisions:

- **IDs are snapshot-scoped** (`n0000…` preorder). A planner must only use IDs from the snapshot it was just given. The loop refreshes before each decision.
- **The full tree is local JSON.** Models receive only `compact_snapshot()`: showing nodes, structural roles pruned, values capped, password values omitted. That keeps the model prompt small and reduces leak surface.
- **Label inference:** GTK entries often have an empty accessible `name` but a real `LABELLED_BY` relation to the visible label. The observer follows that relation, strips GTK mnemonic `_` and trailing `:`, and records `name_source: "labelled_by"`. That is how the typed target is found as `Your name`.
- **Redaction:** roles containing `password` or `secret` are marked `redacted`, value is never read, and actions on them are blocked unless explicitly overridden.
- **Defunct/stale nodes are skipped.** Hidden subtrees are skipped unless `include_hidden=True`.
- **The raw accessible object map is kept in memory** only for the latest snapshot; semantic actions use that native handle, not a re-query by name.

The observer uses the `pyatspi` bindings rather than raw generated GI calls. The WSLg probe documented GI pitfalls (`get_text` property getter collisions, state iteration) separately in [../research/WSLG_PROBE.md](../research/WSLG_PROBE.md).

## Coordinate systems (important)

`Snapshot.coordinate_space` is explicit:

| Value | Meaning |
|---|---|
| `atspi_x11_screen_coords` | Raw AT-SPI extents in the X11 desktop coordinate space. In WSLg X11 they match the widget pixel positions; xwd `window_x/window_y` gives the outer-window origin for screenshot-relative mapping. |
| `atspi_wayland_window_relative_unverified` | Raw AT-SPI extents appear relative to the app window (frame at 0,0), not global desktop coordinates. Never pass them directly to a global pointer API without adding the window origin. |
| `atspi_unknown_coordinate_space` | Observer run without a display backend label; do not assume global coordinates. |

The X11 screenshot metadata carries `origin_x`, `origin_y`, `width`, `height`. For a node:

```
screenshot_x = node.bounds.x - screenshot.origin_x
screenshot_y = node.bounds.y - screenshot.origin_y
```

On WSLg X11 this maps widget hitboxes into the 480×340 xwd image while `xdotool getwindowgeometry` reports a different CSD client position. The integration test proves the mapping by clicking a hitbox centre and observing the real button signal.

On Wayland there is currently no general window-origin provider. A fullscreen/tiled window that fills the output makes window-local coordinates line up with a full-output grim image, as in the headless Sway test; a floating window does not. This is why coordinates remain explicitly “unverified” and global clicking fails closed.

## Action pipeline

`HybridAgent.execute(action, snapshot)`:

1. Calls `SafetyPolicy.validate(action, snapshot)` — before any side effect.
2. Executes one of:
   - `invoke`: selects a preferred AT-SPI action (`press`, `click`, `activate`, `toggle`, `open`, `invoke`) or caller-specified native name; calls `doAction`.
   - `set_text`: `queryEditableText().setTextContents(text)` with Text-interface fallback.
   - `focus`: `queryComponent().grabFocus()`.
   - `click`: backend pointer click at `(x,y)` using a verified hitbox; X11 focuses/raises the target window first and delays press/release for WSLg delivery.
   - `type_text`: backend text injection into currently focused control; X11 uses xdotool; Wayland uses wtype where the compositor supports virtual-keyboard.
   - `key`: X11 key chord only; Wayland currently raises `BackendUnavailable`.
   - `wait`: sleep then re-observe.
3. Sleeps `settle_s`.
4. Calls `refresh()` to obtain a new snapshot.
5. Builds verification:
   - before/after focused IDs, node counts, warnings;
   - target value/states/name before/after;
   - IDs whose `(name, value, states)` tuple changed;
   - `native_return` from AT-SPI;
   - `text_confirmed` for `set_text` (observed value equals expected prefix);
   - `focus_confirmed` and `focus_state_reported` for focus;
   - `observed_change` for pixel actions (changed nodes/focus/node count).

`set_text` is considered successful only if the value is confirmed. `focus` is confirmed when the target is reported focused; if the backend accepts focus but the toolkit reports **no focused node at all**, it is provisionally accepted and that uncertainty is recorded (`focus_state_reported: false`). This unblocks environments such as Sway headless that omit focus state until the first keyboard event, while still failing if a different node is focused.

The run loop records `{step, note, action, ok, executed, message, verification, error?}` per step and writes an optional trace JSON.

## Planner boundary

`Planner.next_action(goal, snapshot, history) -> PlanDecision(action|None, done, note)`.

Two implementations ship:

1. **ScriptedPlanner** — deterministic JSON steps. Supports `target_name`, `target_role`, `target_containing`; resolves against the fresh snapshot every step. A click step with a target resolves `x,y` from that target’s current hitbox center, so plans survive window movement. This is what tests and demos use.
2. **OpenAICompatiblePlanner** — sends one user message with the goal, compact snapshot and last three results to `POST {base_url}/chat/completions`; expects strict JSON:

   ```json
   {"done": false, "reason": "…", "action": {"kind": "invoke", "target_id": "n0010"}}
   ```

   or `{"done": true, "reason": "…"}`. Default endpoint is local Ollama (`http://127.0.0.1:11434/v1`). API key is read from `HYBRID_AGENT_API_KEY` or `OPENAI_API_KEY` if using an authenticated endpoint.

No network calls happen unless the model planner is selected. The safety policy remains authoritative regardless of what the planner proposes.

## Display backends

### X11Backend

- `click(x,y)`:
  - finds the target window by pid + exact title when available and calls `xdotool windowfocus --sync` + `windowraise`;
  - separate `mousemove x y`, sleep 180 ms, `mousedown`, sleep 100 ms, `mouseup` calls (mouseup is in a `finally`).
  - These delays were required on WSLg; an immediate synthetic click was silently dropped. `mousemove --sync` is deliberately avoided: on WSLg it can block until timeout even though the pointer already moved.
- `type_text` / `key`: focuses target window, then xdotool injection with clear modifiers for key chords.
- `capture`: when given the active window title/pid, uses `xwd -id` then the pure-Pillow XWD decoder. Without a target it tries full-screen Pillow ImageGrab on normal Xorg. WSLg's XWayland root XGetImage rejects (BadMatch), so the per-window path is the tested one.

### WaylandBackend

- `capture`: `grim -t png -` where `wlr-screencopy` is supported. Works on Sway headless; fails on WSLg Weston, reported as a warning and `screenshot: null`.
- `type_text`: `wtype -s 250 -- TEXT`. Works on Sway; WSLg Weston reports unsupported virtual-keyboard protocol and the action fails.
- `click`: **raises** `BackendUnavailable` with an explanation. No X11 fallback is attempted.
- `key`: **raises** `BackendUnavailable` — wtype named-key probes did not modify the GTK entry on Sway, so it is not exposed as a working feature.

Extending Wayland: a portal RemoteDesktop/ScreenCast implementation (or compositor-specific adapters) can be added behind the same method signatures; `SafetyPolicy` already gates coordinate actions.

## Extension points

- Add an observer for another accessibility API by returning the same `Snapshot` JSON shape.
- Add a planner by implementing `next_action`; use `compact_snapshot()` and never bypass policy.
- Add a display backend with `name`, `capture(...)`, `click(...)`, `type_text(...)`, `key(...)`; surface failures as `BackendUnavailable`/`InputBackendError`.
- Emit stronger verification by extending `ActionResult.verification` and tests that read the real application state, not only `native_return`.
