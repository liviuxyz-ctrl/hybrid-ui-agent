# Security and safety model

This project grants a program the ability to read a desktop UI and press controls. Treat it as privileged automation. It is an **application-level guardrail**, not a security sandbox.

## Defaults

`SafetyPolicy()` is default-deny:

- Only `invoke`, `set_text`, `focus`, `wait` are allowed.
- `click`, `type_text`, `key` are rejected before any side effect unless `allow_pixel_input=True` is explicitly set.
- Coordinate clicks must land inside a showing, enabled, non-sensitive, non-structural node’s valid reported hitbox; the smallest such node wins. An arbitrary `(x,y)` outside known controls is rejected.
- Optional `allowed_apps` restricts semantic and click actions to named applications.
- Targets must exist in the current snapshot, be showing and enabled, and expose the relevant capability:
  - `invoke` requires a non-empty AT-SPI action list;
  - `set_text` requires an editable-text interface;
  - `focus` requires a reported focusable/focused state.
- Text payload length is capped (default 2,000 chars).

The test suite proves blocked actions have no side effect: default policy rejects a pixel click; a missing action is never executed; a Wayland click fails before calling any pointer helper.

## Sensitive fields

- Roles containing `password` or `secret` are marked `redacted`; their values are not read and actions on them are blocked unless `allow_sensitive_controls=True`.
- `compact_snapshot()` omits values for redacted nodes and caps all other text.
- This is a heuristic. Non-password PII, OTP prompts, 2FA codes, tokens pasted into normal text fields, and secrets shown in labels are **not automatically recognized**. Use an app allowlist and screen-scoped test data.

## What a model can and cannot do

The model only proposes an `Action`. `SafetyPolicy` validates every proposed action against a fresh snapshot before execution. A prompt-injected instruction on screen cannot directly run a shell, read arbitrary files or pick coordinates outside trusted hitboxes.

However, this is not a complete prompt-injection defense:

- A semantic `invoke` on a destructive in-app button (for example “Delete account” or “Send payment”) is still an allowed action if it is in an allowed app and shows a real action.
- A model could chain legitimate actions to an unintended state.
- Text typed after explicit pixel-input opt-in is not semantically checked beyond length/app/allow flag.
- The current built-in `ScriptedPlanner` has no free-form goal reasoning; the LLM planner is opt-in and should be used with a scoped app, small goals, human oversight and confirmation gates for high-impact operations.

Recommended next policy layers: per-action confirmations, read-only observation mode, URL/domain allowlists, sensitive-field patterns, rate limits, per-session cost caps and tamper-evident logs.

## Process and privilege boundary

- No root daemon is shipped. X11 fallback uses ordinary `xdotool`/`xwd` as the session user. `ydotool`/uinput and Wayland portals are intentionally not wired in this slice; adding them expands privilege and must be reviewed separately.
- Wayland coordinate click is not supported and raises `BackendUnavailable`; it does not fall back to X11.
- The tool does not inject shell commands from snapshots. External helpers are invoked with argv lists, not a shell.
- It does not currently provide a kernel/container sandbox. A malicious process running as the same user already has desktop access; this tool does not reduce that privilege. For untrusted applications, run the whole agent inside a dedicated VM/container desktop.

## Network and secrets

- Observation, scripted plans and X11/Wayland backends are local-only.
- Network egress happens only when `OpenAICompatiblePlanner` / `--model` is selected. That sends the goal, compact accessibility snapshot and recent results to the configured endpoint. A remote endpoint sees UI text; use a local model for sensitive desktops.
- `HYBRID_AGENT_API_KEY` / `OPENAI_API_KEY` are read from the environment and placed in an Authorization header; they are not logged by the code. Do not pass keys on the command line.
- Trace files (`--trace`) may contain observed UI text/values and action history. Treat them as sensitive; default .gitignore excludes `artifacts/`.
- The repository contains no credentials. Keep API keys in the environment, never in plans, traces or commits.

## MCP exposure

`hybrid_ui_agent.mcp_server` exposes the runtime over local stdio only, not a network socket. It adds no shell tool and only reads/writes its own temp screenshots and demo temp directories.

- Semantic `ui_act` is restricted by `HYBRID_MCP_ALLOWED_APPS`; the installed DSH bundle sets this to `mousepad`.
- Pixel/keyboard `ui_act` is off unless `HYBRID_MCP_ALLOW_PIXEL=1`; the installed bundle leaves it off.
- `ui_snapshot` is read-only but can observe any AT-SPI app unless the caller passes `app_name`/`app_pid`. Treat the returned tree/screenshot as sensitive. It does not read the clipboard or files.
- `ui_demo_mousepad` and `ui_demo_gimp` are fixed plans (Mousepad supports only `backend`; GIMP only `include_image`), executed on private Xvfb/Sway displays with temporary files. They cannot be redirected to arbitrary targets. GIMP uses only AT-SPI semantic menu/dialog actions on its private Xvfb display.
- Tool-call traces and screenshots can contain UI text. Do not feed secrets into an app while recording.
- Any local MCP client that can spawn the server can call these tools; only install the bundle in profiles/agents you trust. An external model receives tool results and images if the client forwards them.

## Coordinate gotchas that are safety issues

- Wayland AT-SPI extents are window-relative. Treating them as screen coordinates can click the wrong window/location. The observer labels them unverified and the Wayland backend refuses coordinate clicks.
- WSLg X11 has no working full-screen XGetImage; per-window xwd includes an outer-window origin (`origin_x/y`). AT-SPI extents on WSLg align with that origin — verified by real click tests. Other compositors/window managers, DPI scaling and multi-monitor layouts may differ; calibrate by cropping the screenshot and checking the resulting hitbox before enabling pixel input.
- A screenshot may omit overlays or other windows. The click policy only checks the accessibility snapshot, not topmost z-order. Use a dedicated desktop for unattended runs.

## Operational checklist

1. Start with the default semantic policy and a specific `--app-name`/`--app-pid`.
2. Prefer `--allowed-app <name>` when enabling pixel input.
3. Use synthetic test data; do not point experimental plans at banking, email or password managers.
4. Keep `--trace` and screenshots in a private directory.
5. Review the actual app state (not just “ok”) for any high-impact workflow.
6. Add an explicit confirmation layer before unattended runs on a real desktop.
