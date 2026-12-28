# hybrid-verify — a custom evidence layer for CUA Driver

**An MCP sidecar built from our learnings. No CUA fork, no desktop input, no network.**

![CUA does. We prove. — hybrid-verify extension](cua-hybrid-extension.png)

[Open the SVG source](cua-hybrid-extension.svg)

## What it adds

CUA Driver 0.85.0 is honest: a background `invoke_menu ["File","Save"]` returns
`effect: "unverifiable"` because "AT-SPI accepted the action" does not prove the
file changed. CUA intentionally leaves that postcondition to the caller.

`hybrid-verify` is the missing **independent proof layer**:

| MCP tool | What it proves |
|---|---|
| `verify_file` | real file sha256/bytes/text; `changed_vs_previous`, `sha256_matches`, `text_matches` → `confirmed` / `refuted` / `unverifiable` |
| `verify_image_transform` | Pillow oracle for the GIMP demo: inverted + mirrored + GaussianBlur(1.5), MAE vs blur/sharp oracles, edge energy; rejects wrong dimensions / identity |
| `verify_ui_text` | fresh AT-SPI snapshot of a real app; confirms a substring or exact value and returns the matched node |
| `upgrade_cua_receipt` | merges a CUA receipt + oracle result; **only upgrades `unverifiable → confirmed` when the oracle proves it**, preserves the driver's original effect/route/delivery in the audit trail, and flags conflicts if a driver said refused while the oracle saw an effect |
| `hybrid_info` | metadata, limits and provenance |

Unlike CUA's own receipts, every result keeps the **driver report and the
independent oracle separate** (`driver.effect: "unverifiable"`, `oracle.result.effect: "confirmed"`,
`effect: "confirmed"`, `upgraded: true`, `basis: …`). Nothing is overwritten or hidden.

## Proven on real CUA evidence

`selftest.py` loads the **actual archived CUA Driver 0.85.0 receipt** from our isolated
Mousepad run (`evidence/cua-receipt.json`) — where
CUA reported `effect:unverifiable`, `route:accessibility`, `delivery:{mode:background}` —
and verifies the reconstructed saved text with `verify_file`:

```json
{
  "effect": "confirmed",
  "upgraded": true,
  "driver": { "effect": "unverifiable", "route": "accessibility", "delivery": {"mode": "background"} },
  "oracle": { "kind": "file", "result": { "effect": "confirmed", "checks": {"changed_vs_previous": true, "text_matches": true} } },
  "basis": "driver reported 'unverifiable'; independent file oracle reported 'confirmed'"
}
```

Full output: [evidence/demo-receipt.json](evidence/demo-receipt.json) ·
[evidence/cua-typed-save.md](evidence/cua-typed-save.md) (73 chars of real saved text from the CUA run).

The GIMP pixel oracle is tested against the actual exported PNG: `MAE 2.332`, edge energy `44.25 → 17.182`;
the identity image is correctly `refuted`.

## Self-test

```bash
cd "/path/to/hybrid-ui-agent"
PYTHONPATH=src python3 extensions/cua_hybrid_verify/selftest.py
# 17 PASS, ALL SELFTESTS PASSED
```

This is a standalone extension self-test (not part of the 41 default pytest tests; it needs no CUA daemon/display).

## Use as an MCP companion to CUA Driver

Run `cua-driver mcp --legacy-mcp` (or default) for actions, and add `hybrid-verify` beside it:

```json
{
  "mcpServers": {
    "cua-driver": { "command": "cua-driver", "args": ["mcp", "--legacy-mcp"] },
    "hybrid_verify": {
      "command": "C:\\Windows\\System32\\wsl.exe",
      "args": [
        "-d", "Ubuntu-24.04", "--", "bash", "-lc",
        "cd '/path/to/hybrid-ui-agent' && PYTHONPATH=src exec python3 extensions/cua_hybrid_verify/server.py"
      ]
    }
  }
}
```

Typical handoff:
1. CUA does the action; keep its receipt (`effect:unverifiable`, route/delivery/hint).
2. Agent calls `hybrid_verify.upgrade_cua_receipt` with that receipt + an oracle spec:
   ```json
   {"cua_receipt": { "...CUA structuredContent..." },
    "oracle": {"kind": "file", "path": "/tmp/saved.md", "expected_text": "…", "previous_sha256": "…"}}
   ```
3. If the file text/hash or pixels match → `effect:confirmed, upgraded:true`; if not → `effect:refuted`; if the oracle can't decide → the receipt stays `unverifiable`.

Example oracle kinds: `{"kind":"file", ...}`, `{"kind":"image_transform","path":...,"original_path":...}`,
`{"kind":"ui_text","app_name":"mousepad","contains":"CUA Driver typed"}`.

## Design & limits (honest)

- **No desktop input.** Only local file reads, Pillow math, and AT-SPI snapshot reads. It cannot click/type/save; CUA remains the actuator. This sidecar never needs a display for `verify_file` or `verify_image_transform`.
- **No fork.** CUA stays on its release cadence. The extension is an MCP server any client can register; upstreaming the contracts is optional.
- **The demo receipt is archived, not live-CUA-inside-server.** `selftest.py` uses the real CUA receipt + saved text in `evidence/`; a live `upgrade_cua_receipt` call works over MCP stdio.
- **Secrets:** `verify_file` hashes/reads the path you pass; evidence only exposes sha256, byte count, length/excerpts. Never point it at secret files.
- **What it does not fix:** CUA's `apps` legacy misclassification, caret-at-start typing, missing foreground/Wayland/browser coverage, or the broad promptless default. Those are upstream or roadmap items.
- **Next extension ideas:** a transparent policy gateway that auto-attaches oracles to `invoke_menu`/`type_text`, one-use `capture_id` binding in our `ui_act`, and a CUA Bench task pack using these oracles as evaluators.

## Files

- `server.py` — stdio MCP server (JSON-RPC 2.0, no deps beyond stdlib + Pillow/AT-SPI for the relevant oracle)
- `selftest.py` — 17 checks + archived receipt demo
- `cua-hybrid-extension.svg` / `.png` — original infographic
- `evidence/demo-receipt.json`, `evidence/cua-typed-save.md` — real archived CUA receipt upgraded by `verify_file`

**From our learnings:** drivers should say what they *sent*; a separate, cheap oracle should say what *happened*. CUA is the broad engine; this is the proof layer.
