#!/usr/bin/env python3
"""Reproducible CUA Driver evaluation on an isolated Xvfb + real Mousepad.

Installs nothing. Requires CUA Driver already installed (tested 0.85.0) plus
Xvfb/Mousepad. Runs:
  - legacy MCP: list_apps, list_windows, get_window_state (real AT-SPI tree + PNG)
  - targeted AT-SPI edit: type_text into the text element token
  - background File>Save through invoke_menu, verified against the real file
  - default MCP: `apps {}` selection hint + `--pid` / `computer` observation

Artifacts/results default to artifacts/cua-evidence/ (git-ignored).
No live desktop or WSLg window is used.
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

DEFAULT_OUT = ROOT / "artifacts" / "cua-evidence"


class McpClient:
    def __init__(self, driver: str, args: list[str], env: dict[str, str], log_path: Path):
        self.proc = subprocess.Popen([driver, "mcp", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log_path.open("wb"), text=True, bufsize=1, env=env)
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.proc.stdout, selectors.EVENT_READ)
        self.i = 0

    def req(self, method: str, params: dict[str, Any] | None = None, timeout: float = 50.0) -> dict[str, Any]:
        self.i += 1
        rid = self.i
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.sel.select(max(0.1, deadline - time.time())):
                raise TimeoutError(method)
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("CUA MCP closed unexpectedly")
            response = json.loads(line)
            if response.get("id") == rid:
                return response
        raise TimeoutError(method)

    def init(self) -> dict[str, Any]:
        r = self.req("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "cua-eval", "version": "1"}})
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.proc.stdin.flush()
        return r

    def tool(self, name: str, args: dict[str, Any], timeout: float = 55.0) -> dict[str, Any]:
        return self.req("tools/call", {"name": name, "arguments": args}, timeout=timeout)

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def result_info(r: dict[str, Any]) -> dict[str, Any]:
    res = r.get("result", {})
    return {
        "isError": bool(res.get("isError")),
        "text": ((res.get("content") or [{}])[0]).get("text", ""),
        "structured": res.get("structuredContent"),
        "error": r.get("error"),
        "content_types": [c.get("type") for c in res.get("content", [])],
    }


def write_png(r: dict[str, Any], dest: Path) -> bool:
    imgs = [c for c in r.get("result", {}).get("content", []) if c.get("type") == "image"]
    if not imgs:
        return False
    dest.write_bytes(base64.b64decode(imgs[0]["data"]))
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--driver", default=shutil.which("cua-driver") or str(Path.home() / ".local/bin/cua-driver"))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    args = ap.parse_args(argv)
    driver = str(Path(args.driver).expanduser())
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if not Path(driver).exists():
        raise SystemExit(f"cua-driver not found at {driver}")
    driver_real = Path(driver).resolve()
    version = subprocess.run([driver, "--version"], capture_output=True, text=True, timeout=15).stdout.strip()
    driver_sha = hashlib.sha256(driver_real.read_bytes()).hexdigest()
    if not all(shutil.which(t) for t in ("Xvfb", "xdpyinfo", "mousepad")):
        raise SystemExit("Xvfb, xdpyinfo and mousepad are required")

    display_num = next(n for n in range(80, 100) if not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}"))
    client = f"127.0.0.1:{display_num}"
    xvfb = subprocess.Popen(["Xvfb", f":{display_num}", "-screen", "0", "1400x900x24", "-listen", "tcp", "-nolisten", "local", "-ac"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    work = Path(tempfile.mkdtemp(prefix="cua-eval-"))
    doc = work / "doc.md"
    original = "CUA ACTION PROBE\n\nOriginal line.\n"
    suffix = "\nCUA Driver typed this line via AT-SPI.\n"
    doc.write_text(original, encoding="utf-8")
    mp = None
    clients: list[McpClient] = []
    results: dict[str, Any] = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "driver": {"path": driver, "resolved": str(driver_real), "version": version, "sha256": driver_sha}, "isolation": f"private Xvfb 127.0.0.1:{display_num} 1400x900; real Mousepad; no WSLg or live desktop input"}
    try:
        for _ in range(60):
            if subprocess.run(["xdpyinfo", "-display", client], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2).returncode == 0:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Xvfb did not start")
        app_env = os.environ.copy()
        app_env.update({"DISPLAY": client, "GDK_BACKEND": "x11", "HOME": str(work / "mousepad-home"), "GTK_MODULES": "gail:atk-bridge"})
        (work / "mousepad-home").mkdir()
        app_env.pop("WAYLAND_DISPLAY", None)
        app_env.pop("NO_AT_BRIDGE", None)
        (work / "mousepad-home").mkdir(exist_ok=True)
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
            raise RuntimeError("Mousepad did not appear on the AT-SPI bus")
        time.sleep(2.0)
        cua_env = os.environ.copy()
        cua_env.update({"DISPLAY": client, "CUA_DRIVER_RS_HOME": str(work / "cua-home"), "CUA_DRIVER_RS_TELEMETRY_ENABLED": "0", "CUA_TELEMETRY_ENABLED": "0"})
        cua_env.pop("WAYLAND_DISPLAY", None)

        # --- legacy full MCP: read + targeted edit + background menu Save ---
        legacy = McpClient(driver, ["--legacy-mcp"], cua_env, out / "mcp-legacy.log")
        clients.append(legacy)
        init = legacy.init()
        results["initialize"] = {"protocolVersion": init.get("result", {}).get("protocolVersion"), "serverInfo": init.get("result", {}).get("serverInfo"), "capabilities": sorted((init.get("result", {}).get("capabilities") or {}).keys())}
        tl = legacy.req("tools/list")
        legacy_tools = [t["name"] for t in tl["result"]["tools"]]
        results["legacy_tool_count"] = len(legacy_tools)
        la = legacy.tool("list_apps", {"session": "eval"})
        lw = legacy.tool("list_windows", {"app": "mousepad", "session": "eval"})
        wins = ((lw.get("result", {}).get("structuredContent") or {}).get("windows") or [])
        results["legacy_readonly"] = {"list_apps_ok": not result_info(la)["isError"], "list_apps_count": len(((la.get("result", {}).get("structuredContent") or {}).get("apps") or [])), "list_windows": wins}
        if not wins:
            raise RuntimeError("CUA list_windows did not find Mousepad")
        pid, wid = wins[0]["pid"], wins[0]["window_id"]
        state = legacy.tool("get_window_state", {"pid": pid, "window_id": wid, "session": "eval", "include_screenshot": True, "max_elements": 300})
        sc = state.get("result", {}).get("structuredContent") or {}
        md = sc.get("tree_markdown", "")
        (out / "tree-before.md").write_text(md, encoding="utf-8")
        write_png(state, out / "cua-before.png")
        mtext = re.search(r"- \[(\d+)\] text ", md)
        if not mtext:
            raise RuntimeError("CUA tree had no text row")
        token = f"{sc['snapshot_id']}:{mtext.group(1)}"
        results["get_window_state"] = {"ok": not result_info(state)["isError"], "elements": sc.get("total_element_count"), "snapshot_id": sc.get("snapshot_id"), "screenshot_width": sc.get("screenshot_width"), "screenshot_height": sc.get("screenshot_height"), "target_token": token}

        edit = legacy.tool("type_text", {"element_token": token, "text": suffix, "literal": True, "session": "eval", "delivery_mode": "background"})
        edit_info = result_info(edit)
        results["edit"] = {"ok": not edit_info["isError"], "text": edit_info["text"], "method": "targeted AT-SPI element_token"}
        time.sleep(1.2)
        after_state = legacy.tool("get_window_state", {"pid": pid, "window_id": wid, "session": "eval", "include_screenshot": True, "max_elements": 300})
        asc = after_state.get("result", {}).get("structuredContent") or {}
        after_md = asc.get("tree_markdown", "")
        (out / "tree-after-edit.md").write_text(after_md, encoding="utf-8")
        write_png(after_state, out / "cua-after-edit.png")
        results["edit"]["tree_contains_suffix"] = "CUA Driver typed this line" in after_md
        results["edit"]["disk_before_save_unchanged"] = doc.read_text(encoding="utf-8") == original

        save = legacy.tool("invoke_menu", {"pid": pid, "window_id": wid, "path": ["File", "Save"], "session": "eval", "delivery_mode": "background"})
        save_info = result_info(save)
        save_sc = save_info.get("structured") or {}
        for _ in range(24):
            txt = doc.read_text(encoding="utf-8")
            if txt != original:
                break
            time.sleep(0.25)
        txt = doc.read_text(encoding="utf-8")
        results["save"] = {"ok": not save_info["isError"], "text": save_info["text"], "structured": {k: save_sc.get(k) for k in ("delivery", "effect", "route", "summary", "hint") if k in save_sc}, "disk_changed": txt != original, "disk_contains_typed_line": "CUA Driver typed this line" in txt, "disk_contains_original": "Original line." in txt, "disk_text": txt, "matched_buffer_expectation": txt == suffix + original, "note": "caret was at start, so type_text inserted before original text"}

        config = legacy.tool("get_config", {})
        results["get_config"] = {"ok": not result_info(config)["isError"], "platform": (config.get("result", {}).get("structuredContent") or {}).get("platform")}
        legacy.close()
        clients.remove(legacy)

        # --- default modern-ish MCP: known 0.85.0 apps issue + --pid computer ---
        modern = McpClient(driver, [], cua_env, out / "mcp-default.log")
        clients.append(modern)
        modern.init()
        names = [t["name"] for t in modern.req("tools/list")["result"]["tools"]]
        apps_r = modern.tool("apps", {})
        ai = result_info(apps_r)
        results["default_mcp"] = {"tools": names, "apps_ok": (not ai["isError"]) and "Mousepad" in ai["text"], "apps_text": ai["text"], "apps_structured": ai["structured"]}
        modern.close()
        clients.remove(modern)

        pid_mcp = McpClient(driver, ["--pid", str(pid)], cua_env, out / "mcp-pid.log")
        clients.append(pid_mcp)
        pid_mcp.init()
        names2 = [t["name"] for t in pid_mcp.req("tools/list")["result"]["tools"]]
        comp = pid_mcp.tool("computer", {})
        ci = result_info(comp)
        results["pid_computer"] = {"tools": names2, "ok": not ci["isError"], "text": ci["text"][:1000], "content_types": ci["content_types"]}
        pid_mcp.close()
        clients.remove(pid_mcp)

        results["verification"] = {
            "legacy_readonly_ok": results["legacy_readonly"]["list_apps_ok"] and bool(wins),
            "real_tree_and_screenshot": bool(results["get_window_state"]["ok"] and results["get_window_state"]["elements"] and (out / "cua-before.png").exists() and (out / "cua-after-edit.png").exists()),
            "targeted_atspi_edit_ok": results["edit"]["ok"] and results["edit"]["tree_contains_suffix"],
            "background_save_ok": results["save"]["ok"] and results["save"]["disk_changed"] and results["save"]["disk_contains_typed_line"] and results["save"]["disk_contains_original"],
            "default_pid_computer_ok": results["pid_computer"]["ok"] and names2 == ["computer"],
            "default_apps_ok": bool(results["default_mcp"]["apps_ok"]),
        }
        results["ok"] = all(results["verification"][k] for k in ("legacy_readonly_ok", "real_tree_and_screenshot", "targeted_atspi_edit_ok", "background_save_ok", "default_apps_ok", "default_pid_computer_ok"))
        results["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"ok": results["ok"], "verification": results["verification"], "driver": results["driver"], "save": {k: results["save"][k] for k in ("ok", "disk_changed", "matched_buffer_expectation", "structured")}, "default_mcp": {k: results["default_mcp"][k] for k in ("tools", "apps_ok", "apps_text")}, "out": str(out)}, ensure_ascii=False, indent=2))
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
