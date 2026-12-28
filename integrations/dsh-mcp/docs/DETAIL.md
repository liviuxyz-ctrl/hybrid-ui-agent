![Real Mousepad 0.6.1 under agent control; X11 pointer target and Wayland File menu](preview.png)

# Hybrid UI Agent for Linux

Connect a real accessibility-first UI agent to DSH through the Model Context Protocol. The server runs inside **WSL Ubuntu 24.04**, where it can observe actual apps over AT-SPI and drive real keyboard/pointer fallbacks on isolated displays.

## Tools

| MCP tool | What it does |
|---|---|
| `ui_list_apps` | Lists applications registered on the Linux AT-SPI bus. Read-only. |
| `ui_snapshot` | Returns normalized controls (snapshot-scoped ID, role, name, value, states, actions, hitbox) and optionally a real screenshot image. |
| `ui_act` | Executes one action on the latest snapshot and re-observes. Semantic `invoke` / `set_text` / `focus` are allowed by default. `click` / `type_text` / `key` need server pixel permission; clicks must be inside a trusted visible hitbox. |
| `ui_demo_mousepad` | Runs a self-contained demo against the **real installed Mousepad 0.6.1**: actual Mousepad on private Xvfb or private headless Sway, edits a document, clicks/invokes the real File menu, saves, verifies buffer == disk, and returns the final screenshot. No visible desktop window. |
| `ui_demo_gimp` | More complex demo against the **real installed GIMP 2.10.36** on private Xvfb: Colors → Invert, open the Gaussian Blur dialog, press OK via AT-SPI, flip horizontally, overwrite the PNG. Pure semantic actions (zero pointer/key events); returns real dialog/GIMP screenshots, exported artwork and pixel verification. |
| `ui_doctor` | Reports environment, helper tools, AT-SPI apps and pixel-policy flags. |

## How to use it in DSH

The bundle inserts `@deepseek-ai/dsh-mcp-client` with `serverName: hybrid_ui`, so tools appear as:

`mcp__hybrid_ui__ui_demo_gimp`, `mcp__hybrid_ui__ui_demo_mousepad`, `mcp__hybrid_ui__ui_snapshot`, `mcp__hybrid_ui__ui_act`, `mcp__hybrid_ui__ui_list_apps`, `mcp__hybrid_ui__ui_doctor`.

Try:

> Use mcp__hybrid_ui__ui_demo_mousepad with backend x11. Show me the real Mousepad screenshot and confirm the saved file matches the buffer.

> Use mcp__hybrid_ui__ui_demo_gimp. Show me the real GIMP dialog, the exported image, and verify the pixels changed as expected.

For a live snapshot of a visible X11 app, call `ui_snapshot` with `app_name` and `screenshot: true`. For native Wayland apps pass `display_backend: "wayland"` (WSLg's Weston lacks screenshot/virtual-keyboard protocols; Sway works for grim + wtype).

## Safety defaults

- Server semantic actions are restricted to `mousepad` and `gimp` by this bundle (`HYBRID_MCP_ALLOWED_APPS`).
- Pixel/keyboard fallback is **off** (`HYBRID_MCP_ALLOW_PIXEL=0`). The built-in Mousepad demo is safe because it runs only its fixed plan on a private display.
- To widen control deliberately, launch with `HYBRID_MCP_ALLOWED_APPS=mousepad,other_app` and optionally `HYBRID_MCP_ALLOW_PIXEL=1`. Click targets are still validated against trusted hitboxes and app allowlists.
- Wayland coordinate click and Wayland key chords fail closed. Prefer semantic actions.
- AT-SPI and mouse automation can still modify app state. Do not point it at banking, email or production admin apps.

## Requirements

Ubuntu 24.04 under WSL with:

`python3-pyatspi gir1.2-atspi-2.0 python3-pil xdotool x11-utils`, plus `grim` for Wayland screenshots, `wtype` for typing, `sway` for isolated Wayland tests, the real `mousepad` app and `gimp` 2.10.36 + `libgail-common` for the demos. Demo processes are isolated from the user's WSLg desktop.

The server is agent-agnostic: any MCP stdio client can run

`wsl -d Ubuntu-24.04 -- bash -lc "cd '/path/to/hybrid-ui-agent' && PYTHONPATH=src exec python3 -m hybrid_ui_agent.mcp_server"`

and speak JSON-RPC 2.0. No DSH-specific code is in the server.
