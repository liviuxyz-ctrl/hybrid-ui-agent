#!/usr/bin/env python3
"""hybrid-verify — an MCP sidecar that upgrades CUA Driver claims with evidence.

CUA Driver is honest when a background menu action is only *sent*:
`invoke_menu ["File","Save"]` returns `effect: "unverifiable"`. It does not read
the disk or compare pixels. This companion MCP server adds independent
postcondition oracles from hybrid-ui-agent:

  verify_file            sha256 / bytes / changed / expected text
  verify_image_transform Pillow oracle for invert -> mirror -> Gaussian blur
  verify_ui_text         fresh AT-SPI readback of real app text
  upgrade_cua_receipt    merge a CUA receipt + oracle -> confirmed/refuted/unverifiable
  hybrid_info            extension metadata

It does not fork CUA, does not call the network and never acts on a desktop.
Run `python server.py` as an MCP stdio server (JSON-RPC 2.0, line-delimited).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

VERSION = "0.1.0"
NAME = "hybrid-verify"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2026-07-28"}
INSTRUCTIONS = (
    "Companion MCP server for CUA Driver. Use verify_file / verify_image_transform / verify_ui_text "
    "to check a real postcondition independently, then upgrade_cua_receipt to merge CUA's receipt "
    "(including effect:'unverifiable') with the oracle result. A receipt only becomes 'confirmed' "
    "when an oracle proves it. This server never inputs to a desktop."
)


def _log(*a: Any) -> None:
    print("[hybrid-verify]", *a, file=sys.stderr, flush=True)


def _tool_defs() -> list[dict[str, Any]]:
    return [
        {
            "name": "verify_file",
            "description": "Independently verify a real file postcondition: sha256, byte size, changed vs previous sha, or exact text. Returns effect confirmed/refuted/unverifiable plus evidence.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "previous_sha256": {"type": "string"},
                    "expected_sha256": {"type": "string"},
                    "expected_text": {"type": "string"},
                    "expect_changed": {"type": "boolean"},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
        {
            "name": "verify_image_transform",
            "description": "Independent Pillow oracle for the GIMP demo transform: inverted + horizontally mirrored + GaussianBlur(radius) vs the exported PNG. Checks dimensions, MAE vs expected and sharp-oracle, edge energy. Returns confirmed/refuted/unverifiable with metrics.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Exported PNG to verify."},
                    "original_path": {"type": "string", "description": "Original PNG before the edit."},
                    "radius": {"type": "number", "default": 1.5},
                    "max_mae": {"type": "number", "default": 4.0},
                },
                "required": ["path", "original_path"],
                "additionalProperties": False,
            },
        },
        {
            "name": "verify_ui_text",
            "description": "Fresh AT-SPI readback of a real app's text: confirm a substring or exact value is present now. Returns confirmed/refuted/unverifiable with matched node/value evidence.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "app_name": {"type": "string"},
                    "contains": {"type": "string"},
                    "expected_value": {"type": "string"},
                },
                "required": ["app_name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "upgrade_cua_receipt",
            "description": "Merge a CUA Driver receipt (e.g. invoke_menu effect:'unverifiable', route:'accessibility') with an independent oracle result. Only upgrades to effect:'confirmed' when an oracle proves the postcondition; returns driver details, oracle evidence, upgraded flag and conflict detection.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cua_receipt": {"description": "CUA structuredContent object, full tool result, or JSON string.", "oneOf": [{"type": "object"}, {"type": "string"}]},
                    "oracle": {
                        "type": "object",
                        "description": "Oracle spec: {kind:'file'|'image_transform'|'ui_text', ...args}",
                        "properties": {"kind": {"type": "string", "enum": ["file", "image_transform", "ui_text"]}},
                        "required": ["kind"],
                    },
                },
                "required": ["cua_receipt", "oracle"],
                "additionalProperties": False,
            },
        },
        {
            "name": "hybrid_info",
            "description": "Return hybrid-verify extension metadata, available tools and limits.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    ]


def verify_file(args: dict[str, Any]) -> dict[str, Any]:
    path = Path(str(args["path"])).expanduser()
    if not path.exists():
        return {"effect": "unverifiable", "ok": False, "error": "file_not_found", "evidence": {"path": str(path)}}
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    checks: dict[str, bool] = {}
    evidence: dict[str, Any] = {"path": str(path), "sha256": sha, "bytes": len(data)}
    if args.get("previous_sha256"):
        checks["changed_vs_previous"] = sha != str(args["previous_sha256"])
        evidence["previous_sha256"] = args["previous_sha256"]
    if args.get("expected_sha256"):
        checks["sha256_matches"] = sha == str(args["expected_sha256"])
        evidence["expected_sha256"] = args["expected_sha256"]
    if args.get("expected_text") is not None:
        text = data.decode("utf-8", "replace")
        checks["text_matches"] = text == str(args["expected_text"])
        evidence["text_chars"] = len(text)
    if args.get("expect_changed") is not None:
        evidence["expect_changed_requested"] = bool(args["expect_changed"])
        if args.get("previous_sha256"):
            checks["changed_vs_previous"] = sha != str(args["previous_sha256"])
    if not checks:
        return {"effect": "unverifiable", "ok": False, "reason": "no_check_requested", "evidence": evidence, "checks": checks}
    effect = "refuted" if not all(checks.values()) else "confirmed"
    return {
        "effect": effect,
        "ok": effect == "confirmed",
        "checks": checks,
        "evidence": evidence,
        "hint": "File postcondition proved." if effect == "confirmed" else "One or more file checks failed; re-read state before retrying.",
    }


def verify_image_transform(args: dict[str, Any]) -> dict[str, Any]:
    try:
        from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat
    except Exception as exc:  # noqa: BLE001
        return {"effect": "unverifiable", "ok": False, "error": f"pillow_unavailable: {exc}"}
    path = Path(str(args["path"])).expanduser()
    original_path = Path(str(args["original_path"])).expanduser()
    if not path.exists() or not original_path.exists():
        return {"effect": "unverifiable", "ok": False, "error": "image_not_found", "evidence": {"path": str(path), "original_path": str(original_path)}}
    try:
        orig = Image.open(original_path).convert("RGB")
        out = Image.open(path).convert("RGB")
        if orig.size != out.size:
            return {"effect": "refuted", "ok": False, "reason": "dimensions_mismatch", "evidence": {"original_size": list(orig.size), "size": list(out.size)}, "hint": "Dimensions differ from the original."}
        radius = float(args.get("radius", 1.5))
        max_mae = float(args.get("max_mae", 4.0))
        sharp_expected = ImageOps.mirror(ImageOps.invert(orig))
        blurred_expected = sharp_expected.filter(ImageFilter.GaussianBlur(radius=radius))

        def mae(a, b) -> float:
            return round(sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3.0, 3)

        def edge_energy(im) -> float:
            return round(ImageStat.Stat(im.convert("L").filter(ImageFilter.FIND_EDGES)).stddev[0], 3)

        mae_blur = mae(blurred_expected, out)
        mae_sharp = mae(sharp_expected, out)
        metrics = {
            "size": list(out.size),
            "mae_vs_inverted_mirrored_blur": mae_blur,
            "mae_vs_inverted_mirrored_sharp": mae_sharp,
            "edge_energy_original": edge_energy(orig),
            "edge_energy_sharp_expected": edge_energy(sharp_expected),
            "edge_energy_final": edge_energy(out),
            "radius": radius,
            "max_mae": max_mae,
        }
        checks = {
            "same_dimensions": orig.size == out.size,
            "blur_oracle_within_threshold": mae_blur <= max_mae,
            "blur_closer_than_sharp": mae_blur < mae_sharp,
            "blur_softens_edges": metrics["edge_energy_final"] < metrics["edge_energy_sharp_expected"],
        }
        effect = "confirmed" if all(checks.values()) else "refuted"
        return {"effect": effect, "ok": effect == "confirmed", "checks": checks, "metrics": metrics, "evidence": {"path": str(path), "original_path": str(original_path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}, "hint": "Pixel oracle proved the expected transform." if effect == "confirmed" else "Pixels do not match the expected transform."}
    except Exception as exc:  # noqa: BLE001
        return {"effect": "unverifiable", "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def verify_ui_text(args: dict[str, Any]) -> dict[str, Any]:
    try:
        from hybrid_ui_agent.atspi_observer import AtspiObserver
    except Exception as exc:  # noqa: BLE001
        return {"effect": "unverifiable", "ok": False, "error": f"atspi_unavailable: {exc}"}
    app = str(args.get("app_name") or "")
    contains = args.get("contains")
    expected = args.get("expected_value")
    if contains is None and expected is None:
        return {"effect": "unverifiable", "ok": False, "reason": "no_check_requested", "hint": "Pass contains or expected_value."}
    try:
        snap = AtspiObserver(max_nodes=3000, max_value_chars=8192).snapshot(app_name=app, include_hidden=False)
    except Exception as exc:  # noqa: BLE001
        return {"effect": "unverifiable", "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if app not in getattr(snap, "app_names", []):
        return {"effect": "unverifiable", "ok": False, "reason": "app_not_found", "warnings": snap.warnings}
    texts = [n for n in snap.nodes if n.showing and n.value is not None and n.role in {"text", "entry", "text entry", "editable text", "paragraph"}]
    if expected is not None:
        matches = [n for n in texts if n.value == str(expected)]
    else:
        matches = [n for n in texts if str(contains) in (n.value or "")]
    effect = "confirmed" if matches else "refuted"
    evidence = {
        "app_name": app,
        "text_nodes_seen": len(texts),
        "matched_nodes": [{"id": n.id, "role": n.role, "value_chars": len(n.value or ""), "value_excerpt": (n.value or "")[:160]} for n in matches[:3]],
        "check": "exact_value" if expected is not None else "contains",
        "snapshot_id": snap.id,
        "backend": snap.backend,
    }
    return {"effect": effect, "ok": effect == "confirmed", "evidence": evidence, "hint": "Fresh AT-SPI readback matched." if effect == "confirmed" else "No matching text in fresh snapshot."}


def _normalize_receipt(receipt: Any) -> dict[str, Any]:
    if isinstance(receipt, str):
        try:
            receipt = json.loads(receipt)
        except Exception:
            return {"raw": receipt}
    if not isinstance(receipt, dict):
        return {"raw": receipt}
    if "structuredContent" in receipt and isinstance(receipt["structuredContent"], dict):
        return receipt["structuredContent"]
    if "result" in receipt and isinstance(receipt["result"], dict):
        res = receipt["result"]
        if isinstance(res.get("structuredContent"), dict):
            return res["structuredContent"]
        try:
            return json.loads((res.get("content") or [{}])[0].get("text", "{}"))
        except Exception:
            return {"raw": res}
    return receipt


def upgrade_cua_receipt(args: dict[str, Any]) -> dict[str, Any]:
    receipt = _normalize_receipt(args.get("cua_receipt"))
    oracle = args.get("oracle") or {}
    kind = oracle.get("kind")
    oargs = {k: v for k, v in oracle.items() if k != "kind"}
    if kind == "file":
        ores = verify_file(oargs)
    elif kind == "image_transform":
        ores = verify_image_transform(oargs)
    elif kind == "ui_text":
        ores = verify_ui_text(oargs)
    else:
        return {"ok": False, "effect": "unverifiable", "error": f"unknown oracle kind: {kind!r}"}
    driver_effect = str(receipt.get("effect") or receipt.get("status") or "unknown")
    driver_refused = driver_effect in {"refused", "suspected_noop", "error"}
    oracle_effect = ores.get("effect")
    upgraded = False
    conflict = False
    if oracle_effect == "confirmed":
        if driver_refused:
            final = driver_effect
            conflict = True
            hint = "Oracle saw the effect but the driver reported refusal/no-op; do not retry blindly — inspect state."
        else:
            final = "confirmed"
            upgraded = driver_effect != "confirmed"
            hint = "Postcondition independently proved; driver receipt upgraded."
    elif oracle_effect == "refuted":
        final = "refuted"
        hint = "Oracle refuted the postcondition; the action did not achieve the claimed effect."
    else:
        final = "unverifiable" if driver_effect == "unknown" else driver_effect
        hint = "Oracle could not decide; receipt remains as reported by the driver."
    return {
        "ok": final == "confirmed",
        "effect": final,
        "upgraded": upgraded,
        "conflict": conflict,
        "driver": {
            "effect": driver_effect,
            "route": receipt.get("route"),
            "delivery": receipt.get("delivery"),
            "summary": receipt.get("summary"),
            "hint": receipt.get("hint"),
            "next_call": receipt.get("next_call"),
        },
        "oracle": {"kind": kind, "result": ores},
        "basis": f"driver reported {driver_effect!r}; independent {kind} oracle reported {oracle_effect!r}",
        "hint": hint,
    }


def hybrid_info(_args: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "name": NAME,
        "version": VERSION,
        "kind": "MCP sidecar / postcondition oracle extension for CUA Driver",
        "tools": [t["name"] for t in _tool_defs()],
        "learnings": [
            "CUA's effect:'unverifiable' is honest, not a failure; a caller must verify outside the driver.",
            "Only upgrade a receipt when an independent oracle proves the postcondition.",
            "File sha256/text, GIMP pixel-transform oracle and fresh AT-SPI readback are cheap real ground truth.",
            "Snapshot/element tokens are snapshot-bound; pixel capture binding is one-use; verification is a separate layer.",
        ],
        "limits": [
            "No desktop input; this server only reads files/AT-SPI and computes image oracles.",
            "File access is local to the process user; do not point it at secrets, and never return secret contents in evidence (only hashes/lengths).",
            "Not registered in DSH by default; run as a companion MCP server next to cua-driver mcp.",
            "The demo uses archived CUA evidence (results.json); it does not claim a live CUA call from within this server.",
        ],
        "provenance": {"cua_driver": "0.85.0 (isolated evaluation)", "hybrid_ui_agent": "postcondition oracles from our runtime"},
    }


HANDLERS = {
    "verify_file": verify_file,
    "verify_image_transform": verify_image_transform,
    "verify_ui_text": verify_ui_text,
    "upgrade_cua_receipt": upgrade_cua_receipt,
    "hybrid_info": hybrid_info,
}


class Server:
    def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        has_id = "id" in msg
        mid = msg.get("id")
        if not isinstance(method, str):
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32600, "message": "Invalid Request"}} if has_id else None
        if method == "initialize":
            req = (msg.get("params") or {}).get("protocolVersion")
            ver = req if req in SUPPORTED_PROTOCOLS else "2024-11-05"
            return {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": NAME, "version": VERSION}, "instructions": INSTRUCTIONS}} if has_id else None
        if method.startswith("notifications/"):
            return None
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}} if has_id else None
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": _tool_defs()}} if has_id else None
        if method == "tools/call":
            p = msg.get("params") or {}
            name = p.get("name")
            args = p.get("arguments") or {}
            if name not in HANDLERS or not isinstance(args, dict):
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool: {name}"}} if has_id else None
            try:
                out = HANDLERS[name](args)
                is_err = (name != "hybrid_info" and out.get("effect") == "unverifiable" and out.get("error")) or (name == "upgrade_cua_receipt" and out.get("error"))
                content = [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}]
                res = {"content": content}
                if is_err:
                    res["isError"] = True
                return {"jsonrpc": "2.0", "id": mid, "result": res} if has_id else None
            except Exception as exc:  # noqa: BLE001
                _log(traceback.format_exc())
                return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})}], "isError": True}} if has_id else None
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}} if has_id else None

    def serve(self) -> int:
        for raw in sys.stdin.buffer:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception as exc:
                self._send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
                continue
            try:
                resp = self.handle(msg) if isinstance(msg, dict) else {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
            except Exception as exc:  # noqa: BLE001
                _log(traceback.format_exc())
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": str(exc)}} if isinstance(msg, dict) and "id" in msg else None
            if resp is not None:
                self._send(resp)
        return 0

    @staticmethod
    def _send(msg: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()


def main() -> int:
    ap = argparse.ArgumentParser(description="hybrid-verify MCP sidecar for CUA Driver")
    ap.parse_args()
    return Server().serve()


if __name__ == "__main__":
    raise SystemExit(main())
