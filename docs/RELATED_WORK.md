# Related work — generalizing beyond this Linux slice

## CUA (trycua/cua)

<https://github.com/trycua/cua> · pinned main `77757a6f3962cbbe50284bfba3312dab7781f71a` (2026-12-24)

**CUA is the broad general computer-use stack; `hybrid-ui-agent` is the focused Linux accessibility-first evidence slice. They are complementary.**

CUA's **Cua Driver** is an MIT-licensed native GUI + browser automation driver for macOS, Windows and Linux, usable from any agent over CLI, **MCP over stdio**, or typed SDKs. It supports background delivery without moving the pointer/taking focus where the platform and app allow it, and returns exact structured refusals elsewhere (`background_unavailable`, `background_occluded`, `target_occluded`, etc.). The wider repo also contains Cua Cloud (dedicated macOS environments), Cua Spaces, Lume VMs, the `cua` SDK/CLI and sandboxes, CUA-S1 small models, and Cua Bench for tasks/evaluation/trajectories.

### How it relates to us

| | hybrid-ui-agent | CUA |
|---|---|---|
| Focus | Linux AT-SPI2 observation + semantic actions + trusted hitboxes + default-deny policy + reproducible real-app evidence | General OS/browser automation, cross-platform background delivery, sandboxes/VMs, benchmarking, models |
| Real app evidence | Mousepad 0.6.1 (X11 + Sway), GIMP 2.10.36 (Xvfb), with buffer/disk/pixel oracles | Driver action-support matrices across OS/compositor fixtures; Cua Bench tasks/trajectories |
| MCP | `ui_list_apps`, `ui_snapshot`, `ui_act`, `ui_demo_mousepad`, `ui_demo_gimp`, `ui_doctor` — stdio, default-deny app policy | `cua-driver mcp` → `apps`, `browser`, `computer`; legacy full registry; skills as MCP resources |
| Safety | App allowlist; pixel fallback off by default; hitbox validation; sensitive redaction; fixed isolated demos | Permission modes (`standard`/`bounded`/`unrestricted`), reviewed manifests, explicit profile grants, one-use capture IDs, focus/cursor/input-leak oracles |

### Composition paths

1. **Side-by-side MCP servers.** An agent host can register both `hybrid_ui` and `cua-driver mcp`. Use CUA Driver for macOS/Windows/browser tasks or isolated sandboxes; use `hybrid_ui` for strict Linux AT-SPI evidence and policy-gated semantic actions. Give each window one clear owner.
2. **Adopt stronger contracts.** Our next policy iteration should borrow CUA's one-use capture tokens, exact structured refusal codes, reviewed capability manifests, and background-delivery oracles. Our snapshot-scoped node IDs and trusted-hitbox checks are an early version of this idea.
3. **Use CUA sandboxes/bench as an evaluation layer** for Linux tasks while our server supplies AT-SPI + policy actions and real-app assertions.

### What we verified here

Read GitHub metadata/README and pinned driver docs; a read-only clone. **CUA Driver 0.85.0 is now installed in WSL for isolated evaluation** (`~/.local/bin/cua-driver` → `~/.cua-driver/...`, release SHA-256 checked, telemetry disabled) and evaluated with `scripts/cua_eval.py` against real Mousepad on private Xvfb:

- legacy MCP read-only: `list_apps`, `list_windows`, `get_window_state` (real 25-element AT-SPI tree + 640×480 screenshot) worked;
- targeted AT-SPI `type_text` with an `element_token` inserted 40 chars into real Mousepad (caret was at start);
- background `invoke_menu ["File","Save"]` resolved the live menu and dispatched via accessibility (`route: accessibility`, `effect: unverifiable`, focus untouched); independent disk read confirmed the saved file = typed prefix + original;
- default MCP: `apps {}` listed Mousepad; `cua-driver mcp --pid <pid>` exposes only `computer`, whose `{}` observation returned text + image.

`scripts/cua_eval.py` reproduces this; the raw output of the recorded run is not included here. **Not done:** DSH registration / side-by-side composition, live WSLg actions, browser test, CUA Cloud/Spaces/Lume/CUA-S1/Cua Bench, benchmark validation. CUA remains an optional evaluation/integration path, not a dependency.

**Side-by-side MCP handoff is verified too** (`scripts/cua_compose_eval.py`): CUA legacy MCP read the real tree + PNG of Mousepad → `hybrid_ui` `ui_act set_text` edited it (`text_confirmed:true`) → CUA re-read saw the new text/old text gone → `hybrid_ui` invoked File→Save (disk matched buffer) → CUA final read saw the saved text. Both stdio servers stayed independent on the same isolated window with sequential one-writer ownership. **Still not registered together in DSH**, no live WSLg actions, no browser/benchmark claim.

### Extension prototype — `hybrid-verify` (MCP sidecar, from our learnings)

`extensions/cua_hybrid_verify/` adds a companion MCP server that **does not fork CUA**: CUA remains the actuator; the sidecar only proves or refutes postconditions. Tools: `verify_file` (sha256/bytes/text), `verify_image_transform` (GIMP pixel oracle), `verify_ui_text` (fresh AT-SPI readback), `upgrade_cua_receipt` (merge + conflict guard), `hybrid_info`.

- Loads the **real archived CUA 0.85.0 Mousepad receipt** (`effect:"unverifiable"`, `route:"accessibility"`, background) and the actual saved text, then returns `effect:"confirmed"`, `upgraded:true`, driver fields preserved, oracle file checks true. Evidence: `extensions/cua_hybrid_verify/evidence/demo-receipt.json`.
- GIMP oracle: real exported PNG → MAE **2.332**, edge energy **44.25 → 17.182**; identity image correctly refuted.
- `selftest.py`: **17 PASS**, including MCP stdio initialize/tools/list/tools-call round-trip.
- Original explainer SVG/PNG: `cua-hybrid-extension.svg` / `.png`. Limits: no desktop input, no fork, no live-CUA call inside the server; demo uses archived CUA evidence. This is a prototype, not registered in DSH.

### Licence caution

Most of CUA (SDK/CLI, Cua Driver, Lume, CUA-S1 source) is MIT. **Cua Spaces and Cua Driver Bench are FSL-1.1-MIT** (source-available, commercial hosted-service restrictions, converts to MIT two years after release). The optional `cua-perception` extension and `cua-som` are **AGPL** with third-party model terms; do not treat the whole repo as MIT. Details and sources are in the research note.

### Sources

- <https://github.com/trycua/cua> at `77757a6f3962cbbe50284bfba3312dab7781f71a`
- `repo/cua/libs/cua-driver/README.md`, `docs/mcp-protocol-and-skills.md`, `docs/action-support.md`, `LICENSE.md`, `legal/`
- <https://cua.ai/docs>
