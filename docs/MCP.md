# MCP server — use the agent from any MCP client

`hybrid_ui_agent.mcp_server` is a **standard MCP stdio server** implemented with only the Python standard library. It is not tied to any one agent: Claude Desktop/Code, Cursor, Codex, or a custom agent loop can spawn it and speak JSON-RPC 2.0.

The DeepSeek Harness (DSH) bundle in `integrations/dsh-mcp/` is only a connection wrapper. It installs as `@local/hybrid-ui-agent-mcp` and exposes the tools here as `mcp__hybrid_ui__*`.

## Run / configure from any MCP client

The server must run inside the Linux environment that owns the display/AT-SPI session — here that is **WSL Ubuntu 24.04**. From a Windows MCP client:

```json
{
  "mcpServers": {
    "hybrid_ui": {
      "command": "C:\\Windows\\System32\\wsl.exe",
      "args": [
        "-d", "Ubuntu-24.04", "--", "bash", "-lc",
        "cd '/path/to/hybrid-ui-agent' && PYTHONPATH=src exec python3 -m hybrid_ui_agent.mcp_server"
      ]
    }
  }
}
```

Or run the process inside WSL directly:

```bash
cd "/path/to/hybrid-ui-agent"
PYTHONPATH=src python3 -m hybrid_ui_agent.mcp_server
```

It reads one JSON-RPC message per line on stdin and writes one per line on stdout; diagnostics are on stderr. Supported revisions include `2024-11-05`, `2025-03-26`, `2025-06-18` and `2026-07-28`.

## Tools

| Tool | Purpose |
|---|---|
| `ui_list_apps` | List apps currently registered on the AT-SPI bus. |
| `ui_snapshot` | Read a real app into normalized nodes (ID, role, name, value, states, actions, bounds) and optionally return a real screenshot as MCP image content. |
| `ui_act` | Execute one action against the latest snapshot, then re-observe and return the diff. Semantic `invoke` / `set_text` / `focus` are default; `click` / `type_text` / `key` need explicit pixel permission. |
| `ui_demo_mousepad` | Run a **fixed, safe real-app demo** on the installed Mousepad 0.6.1 for X11 (`x11`) or headless Wayland (`wayland-sway`). Returns step trace, disk/buffer proof and the final screenshot image. |
| `ui_demo_gimp` | Run the **more complex real GIMP 2.10.36 demo** on private Xvfb: Colors → Invert, open the real Gaussian Blur dialog, press OK via AT-SPI, flip horizontally, overwrite the PNG. Pure semantic actions (zero pointer/key events). Returns 5-step trace, dialog metadata, pixel proof, final GIMP screenshot and exported artwork. |
| `ui_doctor` | Report environment, helper tools, AT-SPI app list and effective policy. |

### Example agent loop

1. `ui_list_apps` → find `{name,pid}`.
2. `ui_snapshot {app_name,pid,screenshot:true}` → read nodes. Note the current `snapshot_id` and target node IDs.
3. `ui_act {kind:"set_text",node_id:"n0123",text:"…"}` → server executes, re-observes, returns `verification` + refreshed `snapshot`.
4. Use IDs only from that refreshed snapshot. To get a screenshot of the result, call `ui_snapshot` again.

`click` requires `x`/`y` inside the smallest showing non-sensitive hitbox from the latest snapshot. `type_text`/`key` rely on real input injection; Wayland `key` and pointer click fail closed in this build.

### One-call real-app demos

```json
{"name":"ui_demo_mousepad","arguments":{"backend":"wayland-sway","include_image":true}}
```

This runs the same script that produced `docs/showcase/` evidence: real Mousepad on private Xvfb or private headless Sway, real AT-SPI edit/menu/save, xdotool/wtype typing, and verifies **AT-SPI buffer == file on disk == expected**. It never opens a visible window and returns the final real screenshot in MCP image content.

```json
{"name":"ui_demo_gimp","arguments":{"include_image":true}}
```

This runs GIMP 2.10.36 on private Xvfb and performs five real AT-SPI semantic actions: **Colors → Invert**, **Filters → Blur → Gaussian Blur…** (opens the real dialog with Size X/Y 1.50), presses its **OK** button with the AT-SPI `click` action, **Image → Transform → Flip Horizontally**, then **File → Overwrite source.png**. No pointer or synthetic keyboard event is used. It returns the final real GIMP window screenshot **and** the exported PNG as two MCP image blocks. Pixel verification: file changed, same 960×640 dimensions, MAE 2.33 vs Pillow's inverted+mirrored+Gaussian 1.5 expectation (sharp expectation MAE 5.00), edge energy falls 44.25 → 17.18.

### Requirements inside WSL

`python3-pyatspi gir1.2-atspi-2.0 python3-pil xdotool x11-utils xvfb` are required for the runtime. Add `mousepad` 0.6.1 for `ui_demo_mousepad` / live Mousepad control, and `gimp` 2.10.36 + `libgail-common` for `ui_demo_gimp` / live GIMP semantic control. Optional Wayland helpers: `sway grim wtype`. GIMP 2.10 here is GTK2/X11 only — the GIMP demo runs on private Xvfb, not Wayland; no X11/XWayland shared-desktop target is used.

## Safety / environment controls

| Env var | Default | Effect |
|---|---|---|
| `HYBRID_MCP_ALLOWED_APPS` | empty (any app for semantic) | Comma-separated app allowlist applied to semantic and pixel actions. The DSH bundle sets `mousepad,gimp`. |
| `HYBRID_MCP_ALLOW_PIXEL` | false | Enables `click`/`type_text`/`key` in `ui_act`; still restricted to allowed apps and trusted hitboxes. The DSH bundle keeps this `false`. |
| `HYBRID_MCP_DISPLAY_BACKEND` | `auto` | Default display backend for `ui_snapshot`: `auto`, `x11`, `wayland`, `none`. `none` is AT-SPI only. Pass `display_backend` per call to override. |

The DSH bundle is intentionally scoped: semantic actions only in `mousepad` and `gimp`, pixel fallback off. Both built-in demos are safe because they have no free-form target input and run only on their own temporary isolated display. To control other apps, widen the env explicitly in the bundle's `cordis.patch.yml` or launch the server yourself.

The server has no shell/tool that executes arbitrary commands. It never reads clipboard or files other than its own screenshot temp files and demo temp dir. Treat traces/screenshots as sensitive.

## DSH integration

Bundle directory: `integrations/dsh-mcp/`

- `cordis.patch.yml` inserts `@deepseek-ai/dsh-mcp-client` with `serverName: hybrid_ui`, stdio via `wsl.exe`, a 120 s tool timeout and `failOnStartupError: false`.
- The wrapper launches the same server inside WSL and sets the safety env vars there (`HYBRID_MCP_ALLOWED_APPS=mousepad,gimp`, `HYBRID_MCP_ALLOW_PIXEL=0`). Environment variables do **not** automatically cross from Windows into WSL custom variables, so these are explicit in the WSL command.
- It was installed with `plugin_manager install_bundle` and is usable in this session as `mcp__hybrid_ui__ui_*`. Evidence of the live call is in the PR/README.
- To change config after installation, edit the bundle and recompose (`plugin_manager set_plugin include:hybrid-ui-agent-mcp enabled=true`) or restart DSH. `HYBRID_MCP_ALLOWED_APPS` currently includes `mousepad` and `gimp`.

## Verification

```bash
PYTHONPATH=src python3 -m pytest tests/test_mcp_server.py -q
```

The tests spawn the real stdio server, check `initialize`/`tools/list`/notifications/unknown tool/`ping`, then call `ui_demo_mousepad` and `ui_demo_gimp` for real app runs and inspect the returned proof, dialog metadata and PNG image blocks.

## Companion extension: `hybrid-verify`

`extensions/cua_hybrid_verify/server.py` is a separate stdio MCP server for use beside **CUA Driver**. It adds postcondition oracles (`verify_file`, `verify_image_transform`, `verify_ui_text`) and `upgrade_cua_receipt` so CUA's `effect:"unverifiable"` receipt can become `confirmed` only with independent evidence. It never acts on a desktop. See [extensions/cua_hybrid_verify/README.md](../extensions/cua_hybrid_verify/README.md); self-test: `PYTHONPATH=src python3 extensions/cua_hybrid_verify/selftest.py` (17 PASS, standalone, not part of the default pytest count).
