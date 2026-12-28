#!/usr/bin/env python3
"""Self-test + archived CUA receipt upgrade demo for hybrid-verify."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import server  # noqa: E402


def check(name: str, cond: bool, detail: object = "") -> None:
    print(("PASS" if cond else "FAIL"), name, detail if not cond else "")
    if not cond:
        raise AssertionError(name)


def main() -> int:
    ev = HERE / "evidence"
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "doc.txt"
        p.write_text("hello", encoding="utf-8")
        h0 = hashlib.sha256(p.read_bytes()).hexdigest()
        r = server.verify_file({"path": str(p), "expected_text": "hello"})
        check("verify_file exact", r["effect"] == "confirmed" and r["ok"])
        r = server.verify_file({"path": str(p), "previous_sha256": h0})
        check("verify_file unchanged refuted when expecting?", "changed_vs_previous" in r["checks"] and r["checks"]["changed_vs_previous"] is False and r["effect"] == "refuted")
        p.write_text("hello world", encoding="utf-8")
        r = server.verify_file({"path": str(p), "previous_sha256": h0, "expected_text": "hello world"})
        check("verify_file changed + exact", r["effect"] == "confirmed")
        r = server.verify_file({"path": str(Path(td) / "missing"), "expected_text": "x"})
        check("verify_file missing unverifiable", r["effect"] == "unverifiable" and r["error"] == "file_not_found")
        r = server.verify_file({"path": str(p)})
        check("verify_file no check unverifiable", r["effect"] == "unverifiable")

    gimp = ROOT / "docs" / "showcase" / "gimp" / "raw"
    r = server.verify_image_transform({"path": str(gimp / "source-final.png"), "original_path": str(gimp / "source-original.png")})
    check("gimp pixel oracle confirmed", r["effect"] == "confirmed" and r["checks"]["blur_oracle_within_threshold"], r.get("metrics"))
    check("gimp oracle metric ~2.33", abs(r["metrics"]["mae_vs_inverted_mirrored_blur"] - 2.332) < 0.02)
    r_bad = server.verify_image_transform({"path": str(gimp / "source-original.png"), "original_path": str(gimp / "source-original.png")})
    check("gimp pixel oracle refutes identity", r_bad["effect"] == "refuted")

    # Archived CUA receipt and the text it saved. Read-only: the self-test never rewrites evidence.
    receipt = json.loads((ev / "cua-receipt.json").read_text(encoding="utf-8"))
    saved = ev / "cua-typed-save.md"
    disk_text = saved.read_bytes().decode("utf-8")
    up = server.upgrade_cua_receipt({"cua_receipt": receipt, "oracle": {"kind": "file", "path": str(saved), "expected_text": disk_text, "previous_sha256": hashlib.sha256(b"").hexdigest()}})
    check("upgrade real receipt confirmed", up["effect"] == "confirmed" and up["upgraded"] is True and up["ok"])
    archived = json.loads((ev / "demo-receipt.json").read_text(encoding="utf-8"))["receipt"]
    same = {k: up[k] for k in ("effect", "upgraded", "conflict", "driver")} == {k: archived[k] for k in ("effect", "upgraded", "conflict", "driver")}
    check("driver effect preserved unverifiable", same and up["driver"]["effect"] == "unverifiable" and up["driver"]["route"] == "accessibility")
    tampered = server.upgrade_cua_receipt({"cua_receipt": receipt, "oracle": {"kind": "file", "path": str(saved), "expected_text": "not the saved text"}})
    check("upgrade rejects tampered expectation", tampered["effect"] == "refuted" and not tampered["ok"])

    img_up = server.upgrade_cua_receipt({"cua_receipt": {"effect": "unverifiable", "route": "accessibility", "delivery": {"mode": "background"}}, "oracle": {"kind": "image_transform", "path": str(gimp / "source-final.png"), "original_path": str(gimp / "source-original.png")}})
    check("upgrade synthetic receipt via gimp oracle", img_up["effect"] == "confirmed" and img_up["upgraded"] is True)

    # ---- MCP stdio protocol round trip ----
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "selftest", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hybrid_info", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "upgrade_cua_receipt", "arguments": {"cua_receipt": receipt, "oracle": {"kind": "file", "path": str(saved), "expected_text": disk_text}}}},
    ]
    proc = subprocess.run([sys.executable, str(HERE / "server.py")], input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True, text=True, timeout=30)
    check("MCP server exit 0", proc.returncode == 0, proc.stderr)
    rows = [json.loads(x) for x in proc.stdout.splitlines() if x.strip()]
    by_id = {r.get("id"): r for r in rows}
    check("MCP initialize", by_id[1]["result"]["serverInfo"]["name"] == "hybrid-verify")
    names = [t["name"] for t in by_id[2]["result"]["tools"]]
    check("MCP tools", names == ["verify_file", "verify_image_transform", "verify_ui_text", "upgrade_cua_receipt", "hybrid_info"], names)
    info = json.loads(by_id[3]["result"]["content"][0]["text"])
    check("hybrid_info", info["name"] == "hybrid-verify" and info["version"] == server.VERSION)
    up_mcp = json.loads(by_id[4]["result"]["content"][0]["text"])
    check("MCP upgrade over stdio", up_mcp["effect"] == "confirmed" and up_mcp["upgraded"] is True)
    print("ALL SELFTESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
