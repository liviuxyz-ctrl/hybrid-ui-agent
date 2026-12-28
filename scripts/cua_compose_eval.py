#!/usr/bin/env python3
"""Side-by-side MCP handoff: hybrid_ui edits, CUA Driver verifies, hybrid saves.

Both MCP servers run independently against the SAME real Mousepad on an
isolated Xvfb display. Ownership is sequential (no simultaneous writes):
  1. CUA get_window_state reads real AT-SPI tree + PNG
  2. hybrid_ui ui_snapshot / ui_act set_text changes the buffer
  3. CUA get_window_state re-reads and sees the new text
  4. hybrid_ui invokes File > Save and verifies disk == buffer
  5. CUA get_window_state confirms final state
Nothing is registered in DSH; no live desktop/WSLg target.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from hybrid_ui_agent.atspi_observer import AtspiObserver  # noqa: E402

OUT = ROOT / "artifacts" / "cua-evidence"
NEW_TEXT = "HYBRID UI + CUA HANDOFF\n\nCUA observes this real change.\n"


class JsonClient:
    def __init__(self, cmd: list[str], env: dict[str, str], log_path: Path):
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log_path.open("wb"), text=True, bufsize=1, env=env)
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.proc.stdout, selectors.EVENT_READ)
        self.i = 0

    def req(self, method: str, params: dict[str, Any] | None = None, timeout: float = 50.0) -> dict[str, Any]:
        self.i += 1
        rid = self.i
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.sel.select(max(0.1, deadline - time.time())):
                raise TimeoutError(method)
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("MCP closed unexpectedly")
            r = json.loads(line)
            if r.get("id") == rid:
                return r
        raise TimeoutError(method)

    def init(self) -> dict[str, Any]:
        r = self.req("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "cua-compose-eval", "version": "1"}})
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.proc.stdin.flush()
        return r

    def call(self, name: str, args: dict[str, Any], timeout: float = 55.0) -> tuple[dict[str, Any], dict[str, Any]]:
        r = self.req("tools/call", {"name": name, "arguments": args}, timeout=timeout)
        res = r.get("result", {})
        txt = ((res.get("content") or [{}])[0]).get("text", "")
        try:
            payload = json.loads(txt)
        except Exception:
            payload = {}
        return payload, r

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def save_image(r: dict[str, Any], dest: Path) -> bool:
    imgs = [c for c in r.get("result", {}).get("content", []) if c.get("type") == "image"]
    if not imgs:
        return False
    dest.write_bytes(base64.b64decode(imgs[0]["data"]))
    return True


def menu_node(nodes: list[dict[str, Any]], name: str, roles: tuple[str, ...]) -> dict[str, Any]:
    matches = [n for n in nodes if n.get("role") in roles and (n.get("name") or "").strip() == name]
    if len(matches) != 1:
        raise RuntimeError(f"expected one {roles} node named {name!r}, got {len(matches)}")
    return matches[0]


def main() -> int:
    driver = shutil.which("cua-driver") or str(Path.home() / ".local/bin/cua-driver")
    if not Path(driver).exists():
        raise SystemExit("cua-driver not installed")
    OUT.mkdir(parents=True, exist_ok=True)
    display_num = next(n for n in range(80, 100) if not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}"))
    client_display = f"127.0.0.1:{display_num}"
    xvfb = subprocess.Popen(["Xvfb", f":{display_num}", "-screen", "0", "1400x900x24", "-listen", "tcp", "-nolisten", "local", "-ac"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    work = Path(tempfile.mkdtemp(prefix="cua-compose-"))
    doc = work / "handoff.md"
    original = "CUA HANDOFF\n\nOriginal text.\n"
    doc.write_text(original, encoding="utf-8")
    clients: list[JsonClient] = []
    mp = None
    results: dict[str, Any] = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "isolation": f"private Xvfb {client_display} 1400x900 + real Mousepad; no WSLg", "goal": "CUA Driver and hybrid_ui MCP observe the same real window; sequential handoff: CUA read -> hybrid edit -> CUA re-read -> hybrid File>Save -> CUA final read", "ownership": "sequential, one writer at a time; no simultaneous input"}
    try:
        for _ in range(60):
            if subprocess.run(["xdpyinfo", "-display", client_display], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2).returncode == 0:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Xvfb not ready")
        app_env = os.environ.copy()
        app_env.update({"DISPLAY": client_display, "GDK_BACKEND": "x11", "HOME": str(work / "mp-home"), "GTK_MODULES": "gail:atk-bridge"})
        (work / "mp-home").mkdir()
        app_env.pop("WAYLAND_DISPLAY", None)
        app_env.pop("NO_AT_BRIDGE", None)
        mp = subprocess.Popen(["mousepad", str(doc)], env=app_env, stdout=(work / "mousepad.log").open("wb"), stderr=subprocess.STDOUT, start_new_session=True)
        obs = AtspiObserver(max_nodes=1000)
        for _ in range(60):
            try:
                if any(a["name"] == "mousepad" for a in obs.list_apps()):
                    break
            except Exception:
                pass
            time.sleep(0.4)
        else:
            raise RuntimeError("Mousepad not on AT-SPI bus")
        time.sleep(2.0)

        cua_env = os.environ.copy()
        cua_env.update({"DISPLAY": client_display, "CUA_DRIVER_RS_HOME": str(work / "cua-home"), "CUA_DRIVER_RS_TELEMETRY_ENABLED": "0", "CUA_TELEMETRY_ENABLED": "0"})
        cua_env.pop("WAYLAND_DISPLAY", None)
        cua = JsonClient([driver, "mcp", "--legacy-mcp"], cua_env, OUT / "compose-cua.log")
        clients.append(cua)
        cua.init()

        ours_env = os.environ.copy()
        ours_env.update({"DISPLAY": client_display, "PYTHONPATH": str(ROOT / "src"), "HYBRID_MCP_ALLOWED_APPS": "mousepad", "HYBRID_MCP_ALLOW_PIXEL": "0", "HYBRID_MCP_DISPLAY_BACKEND": "x11"})
        ours_env.pop("WAYLAND_DISPLAY", None)
        ours = JsonClient([sys.executable, "-m", "hybrid_ui_agent.mcp_server"], ours_env, OUT / "compose-hybrid.log")
        clients.append(ours)
        ours.init()

        # 1) CUA reads window
        ra = cua.req("tools/call", {"name": "list_windows", "arguments": {"app": "mousepad", "session": "handoff"}})
        wins = (ra.get("result", {}).get("structuredContent") or {}).get("windows") or []
        if not wins:
            raise RuntimeError("CUA found no Mousepad window")
        pid, wid = wins[0]["pid"], wins[0]["window_id"]
        results["window"] = {"pid": pid, "window_id": wid, "title": wins[0]["title"]}
        c0 = cua.req("tools/call", {"name": "get_window_state", "arguments": {"pid": pid, "window_id": wid, "session": "handoff", "include_screenshot": True, "max_elements": 300}})
        c0sc = c0.get("result", {}).get("structuredContent") or {}
        save_image(c0, OUT / "compose-01-cua-before.png")
        results["cua_before"] = {"elements": c0sc.get("total_element_count"), "snapshot_id": c0sc.get("snapshot_id"), "has_original": "Original text." in c0sc.get("tree_markdown", ""), "screenshot": "compose-01-cua-before.png"}

        # 2) hybrid_ui snapshot + set_text
        snap, _ = ours.call("ui_snapshot", {"app_name": "mousepad", "app_pid": pid, "screenshot": False, "max_nodes": 500})
        text_node = next((n for n in snap.get("nodes", []) if n.get("role") == "text" and n.get("editable")), None)
        if not text_node:
            raise RuntimeError("hybrid_ui found no editable text node")
        results["hybrid_snapshot"] = {"nodes_returned": snap.get("returned_nodes"), "text_node": text_node["id"], "focused": snap.get("focused_node_id"), "backend": snap.get("backend")}
        acted, _ = ours.call("ui_act", {"kind": "set_text", "node_id": text_node["id"], "text": NEW_TEXT})
        results["hybrid_edit"] = {"ok": acted.get("ok"), "verification": acted.get("verification"), "snapshot_id": (acted.get("snapshot") or {}).get("snapshot_id")}
        if not acted.get("ok"):
            raise RuntimeError("hybrid_ui set_text failed: " + json.dumps(acted)[:800])
        after_nodes = (acted.get("snapshot") or {}).get("nodes", [])

        # 3) CUA re-read sees the change
        c1 = cua.req("tools/call", {"name": "get_window_state", "arguments": {"pid": pid, "window_id": wid, "session": "handoff", "include_screenshot": True, "max_elements": 300}})
        c1sc = c1.get("result", {}).get("structuredContent") or {}
        c1md = c1sc.get("tree_markdown", "")
        save_image(c1, OUT / "compose-02-cua-after-hybrid-edit.png")
        results["cua_after_hybrid_edit"] = {"elements": c1sc.get("total_element_count"), "snapshot_id": c1sc.get("snapshot_id"), "sees_new_text": "HYBRID UI + CUA HANDOFF" in c1md, "old_text_gone": "Original text." not in c1md, "screenshot": "compose-02-cua-after-hybrid-edit.png"}

        # 4) hybrid_ui opens File menu and invokes Save
        fnode = menu_node(after_nodes, "File", ("menu",))
        r_open, _ = ours.call("ui_act", {"kind": "invoke", "node_id": fnode["id"]})
        if not r_open.get("ok"):
            raise RuntimeError("hybrid_ui invoke File failed: " + json.dumps(r_open)[:800])
        open_nodes = (r_open.get("snapshot") or {}).get("nodes", [])
        snode = menu_node(open_nodes, "Save", ("menu item",))
        r_save, _ = ours.call("ui_act", {"kind": "invoke", "node_id": snode["id"]})
        if not r_save.get("ok"):
            raise RuntimeError("hybrid_ui invoke Save failed: " + json.dumps(r_save)[:800])
        txt = doc.read_text(encoding="utf-8")
        results["hybrid_save"] = {"ok": r_save.get("ok"), "verification": r_save.get("verification"), "disk_matches_new_text": txt == NEW_TEXT, "disk_sha256": hashlib.sha256(doc.read_bytes()).hexdigest()}

        # 5) CUA final read confirms saved state
        c2 = cua.req("tools/call", {"name": "get_window_state", "arguments": {"pid": pid, "window_id": wid, "session": "handoff", "include_screenshot": True, "max_elements": 300}})
        c2sc = c2.get("result", {}).get("structuredContent") or {}
        c2md = c2sc.get("tree_markdown", "")
        save_image(c2, OUT / "compose-03-cua-final.png")
        results["cua_final"] = {"elements": c2sc.get("total_element_count"), "snapshot_id": c2sc.get("snapshot_id"), "sees_saved_text": "HYBRID UI + CUA HANDOFF" in c2md, "title": (c2md.splitlines()[0] if c2md else ""), "screenshot": "compose-03-cua-final.png"}

        results["verification"] = {
            "cua_read_real_tree_and_png": bool(results["cua_before"]["elements"] and results["cua_before"]["has_original"] and results["cua_before"]["screenshot"]),
            "hybrid_edit_ok": bool(results["hybrid_edit"]["ok"]),
            "cua_observed_hybrid_edit": bool(results["cua_after_hybrid_edit"]["sees_new_text"] and results["cua_after_hybrid_edit"]["old_text_gone"]),
            "hybrid_save_disk_verified": bool(results["hybrid_save"]["ok"] and results["hybrid_save"]["disk_matches_new_text"]),
            "cua_sees_saved_text": bool(results["cua_final"]["sees_saved_text"]),
        }
        results["ok"] = all(results["verification"].values())
        results["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        (OUT / "composition.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"ok": results["ok"], "verification": results["verification"], "window": results["window"], "hybrid_edit": results["hybrid_edit"], "hybrid_save": results["hybrid_save"], "cua_after_hybrid_edit": results["cua_after_hybrid_edit"], "out": str(OUT / "composition.json")}, ensure_ascii=False, indent=2))
        return 0 if results["ok"] else 1
    finally:
        for c in clients:
            c.close()
        if mp is not None:
            try:
                os.killpg(os.getpgid(mp.pid), signal.SIGTERM)
            except Exception:
                pass
            try:
                mp.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(mp.pid), signal.SIGKILL)
                except Exception:
                    pass
        xvfb.terminate()
        try:
            xvfb.wait(timeout=5)
        except subprocess.TimeoutExpired:
            xvfb.kill()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
