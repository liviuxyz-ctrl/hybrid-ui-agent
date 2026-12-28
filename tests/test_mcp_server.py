"""MCP stdio protocol and real-app demo tests (agent-agnostic interface)."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _run_batch(messages: list[dict[str, Any]], env_extra: dict[str, str] | None = None, timeout: float = 120.0) -> list[dict[str, Any]]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env["HYBRID_MCP_DISPLAY_BACKEND"] = "none"
    if env_extra:
        env.update(env_extra)
    data = "\n".join(json.dumps(m) for m in messages) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "hybrid_ui_agent.mcp_server"],
        cwd=ROOT,
        env=env,
        input=data,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise AssertionError(f"MCP server exited {proc.returncode}\nSTDOUT={proc.stdout[-2000:]}\nSTDERR={proc.stderr[-2000:]}")
    out = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return out


def _tool_response(outputs: list[dict[str, Any]], msg_id: int) -> dict[str, Any]:
    return next(o["result"] for o in outputs if o.get("id") == msg_id)


def test_mcp_initialize_tool_discovery_and_unknown_tool():
    outputs = _run_batch(
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-client", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "not_a_tool", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "ping"},
        ]
    )
    init = _tool_response(outputs, 1)
    assert init["protocolVersion"] == "2024-11-05"
    assert init["serverInfo"]["name"] == "hybrid-ui-agent"
    assert init["capabilities"]["tools"] == {"listChanged": False}
    tools = next(o["result"]["tools"] for o in outputs if o.get("id") == 2)
    names = [t["name"] for t in tools]
    assert names == ["ui_list_apps", "ui_snapshot", "ui_act", "ui_demo_mousepad", "ui_demo_gimp", "ui_doctor"]
    assert all(t["description"] and t["inputSchema"]["type"] == "object" for t in tools)
    unknown = next(o for o in outputs if o.get("id") == 3)
    assert unknown["error"]["code"] == -32602
    assert next(o["result"] for o in outputs if o.get("id") == 4) == {}
    # Notifications must not produce a response.
    assert len(outputs) == 4


def test_mcp_tools_call_doctor_and_list_apps():
    outputs = _run_batch(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ui_doctor", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ui_list_apps", "arguments": {}}},
        ]
    )
    assert _tool_response(outputs, 1)["protocolVersion"] == "2025-03-26"
    doctor = json.loads(_tool_response(outputs, 2)["content"][0]["text"])
    assert doctor["ok"] is True
    assert doctor["server"] == {"name": "hybrid-ui-agent", "version": "0.1.0"}
    assert doctor["policy"]["allow_pixel_input"] is False
    apps_result = _tool_response(outputs, 3)
    if importlib.util.find_spec("pyatspi") is None:
        # Headless CI runners have no AT-SPI bindings. The server must fail
        # visibly rather than pretending there are no apps.
        assert apps_result.get("isError") is True
        apps_error = json.loads(apps_result["content"][0]["text"])
        assert apps_error["ok"] is False and "AtspiUnavailable" in apps_error["error"]
    else:
        apps = json.loads(apps_result["content"][0]["text"])
        assert apps["ok"] is True and isinstance(apps["apps"], list)
        assert "count" in apps


@pytest.mark.integration
def test_mcp_demo_mousepad_x11_returns_real_disk_proof_and_image():
    if not sys.platform.startswith("linux") or not all(shutil.which(t) for t in ("mousepad", "Xvfb", "xdotool", "xdpyinfo")):
        pytest.skip("requires Linux with Mousepad/Xvfb/xdotool")
    outputs = _run_batch(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ui_demo_mousepad", "arguments": {"backend": "x11", "include_image": True}}},
        ],
        timeout=100,
    )
    result = _tool_response(outputs, 2)
    assert not result.get("isError")
    payload = json.loads(result["content"][0]["text"])
    assert payload["ok"] is True
    assert "Mousepad" in payload["app"]
    assert payload["backend"] == "x11"
    assert payload["steps_total"] == 7
    assert payload["final"]["final_disk_matches_expected"] is True
    assert payload["final"]["buffer_matches_disk"] is True
    assert payload["final"]["buffer_chars"] == 786
    assert payload["steps"][-2]["action"] == "click"
    assert payload["steps"][-2]["target"] == "File"
    assert payload["steps"][-1]["action"] == "invoke"
    assert payload["steps"][-1]["target"] == "Save"
    images = [c for c in result["content"] if c["type"] == "image"]
    assert len(images) == 1
    png = base64.b64decode(images[0]["data"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 2000
    assert payload["screenshot"]["width"] == 900


@pytest.mark.integration
def test_mcp_demo_mousepad_wayland_sway_returns_real_proof():
    if not sys.platform.startswith("linux") or not all(shutil.which(t) for t in ("mousepad", "sway", "grim", "wtype")):
        pytest.skip("requires Linux with Mousepad/Sway/grim/wtype")
    outputs = _run_batch(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ui_demo_mousepad", "arguments": {"backend": "wayland-sway", "include_image": False}}},
        ],
        timeout=100,
    )
    result = _tool_response(outputs, 2)
    assert not result.get("isError")
    payload = json.loads(result["content"][0]["text"])
    assert payload["ok"] is True
    assert payload["backend"] == "wayland"
    assert payload["steps_total"] == 5
    assert payload["final"]["final_disk_matches_expected"] is True
    assert payload["final"]["buffer_chars"] == 731
    assert [s["action"] for s in payload["steps"]] == ["set_text", "focus", "type_text", "invoke", "invoke"]
    assert payload["steps"][-2]["target"] == "File"
    # include_image=False means no binary image block.
    assert all(c["type"] == "text" for c in result["content"])


@pytest.mark.integration
def test_mcp_demo_gimp_returns_real_edit_dialog_export_proof():
    if not sys.platform.startswith("linux") or not all(shutil.which(t) for t in ("gimp", "Xvfb", "xdpyinfo", "xdotool", "xwd")):
        pytest.skip("requires Linux with GIMP/Xvfb/xdotool/xwd")
    outputs = _run_batch(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ui_demo_gimp", "arguments": {"include_image": True}}},
        ],
        timeout=160,
    )
    result = _tool_response(outputs, 2)
    assert not result.get("isError"), result
    payload = json.loads(result["content"][0]["text"])
    assert payload["ok"] is True
    assert "GIMP 2.10.36" in payload["app"]
    assert payload["backend"] == "x11"
    assert payload["all_actions_semantic"] is True
    assert payload["steps_total"] == 5
    assert [s["target"] for s in payload["steps"]] == ["Invert", "Gaussian Blur...", "OK", "Flip Horizontally", "Overwrite source.png"]
    assert [s["action"] for s in payload["steps"]] == ["invoke"] * 5
    assert payload["steps"][2]["native_action"] == "click"
    assert payload["steps"][1]["dialog_open_after"] is True
    assert payload["steps"][2]["dialog_open_after"] is False
    assert payload["dialog"]["name"] == "Gaussian Blur"
    assert set(payload["dialog"]["buttons"]) >= {"OK", "Cancel", "Reset", "Help"}
    assert sorted(str(p["value"]) for p in payload["dialog"]["parameters"]) == ["1.50", "1.50"]
    final = payload["final"]
    assert final["width"] == 960 and final["height"] == 640 and final["bytes"] > 60000
    assert payload["steps"][-1]["file_bytes_after"] == final["bytes"]
    assert payload["steps"][-1]["file_sha256_after"] == final["sha256"]
    assert payload["steps"][0]["file_sha256_after"] != final["sha256"]
    assert final["verification"]["file_changed"] is True
    assert final["verification"]["same_dimensions"] is True
    assert final["verification"]["blur_softens_edges"] is True
    assert final["pixel_metrics"]["mae_inverted_mirrored_blur15_vs_final"] < 5.0
    assert final["pixel_metrics"]["mae_inverted_mirrored_blur15_vs_final"] < final["pixel_metrics"]["mae_inverted_mirrored_sharp_vs_final"]
    images = [c for c in result["content"] if c["type"] == "image"]
    assert len(images) == 2
    import struct
    sizes = []
    for im in images:
        png = base64.b64decode(im["data"])
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        sizes.append(struct.unpack(">II", png[16:24]))
    assert sizes == [(1394, 778), (960, 640)]


class _LiveMcp:
    """Small interactive MCP stdio client for a multi-call agent loop."""

    def __init__(self, env: dict[str, str]):
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hybrid_ui_agent.mcp_server"],
            cwd=ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.next_id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise AssertionError(f"MCP server closed; stderr={self.proc.stderr.read() if self.proc.stderr else ''}")
        response = json.loads(line)
        if "error" in response:
            raise AssertionError(f"MCP error: {response['error']}")
        return response["result"]

    def tool(self, name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        result = self.call("tools/call", {"name": name, "arguments": arguments})
        payload = json.loads(result["content"][0]["text"])
        return payload, result

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def _load_real_app_module():
    spec = importlib.util.spec_from_file_location("showcase_real_app_mcp_test", ROOT / "scripts" / "showcase_real_app.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.integration
def test_mcp_snapshot_and_act_control_real_mousepad_on_xvfb(tmp_path: Path):
    """The actual MCP agent loop: snapshot → set_text → invoke File → invoke Save.

    Validates real app state + saved file, not just the one-call demo.
    """
    if not sys.platform.startswith("linux") or not all(shutil.which(t) for t in ("mousepad", "Xvfb", "xdotool", "xdpyinfo")):
        pytest.skip("requires Linux with Mousepad/Xvfb/xdotool")
    display_num = None
    for n in range(70, 90):
        if not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}"):
            display_num = n
            break
    if display_num is None:
        pytest.skip("no free Xvfb display :70..:89")
    client_display = f"127.0.0.1:{display_num}"
    xvfb = subprocess.Popen(
        ["Xvfb", f":{display_num}", "-screen", "0", "1280x900x24", "-listen", "tcp", "-nolisten", "local", "-ac"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    session = None
    mcp = None
    try:
        for _ in range(60):
            probe = subprocess.run(["xdpyinfo", "-display", client_display], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
            if probe.returncode == 0:
                break
            time.sleep(0.1)
        else:
            pytest.skip("Xvfb did not start")
        app_env = os.environ.copy()
        app_env.update({"DISPLAY": client_display, "GDK_BACKEND": "x11"})
        root_tmp = Path(tempfile.mkdtemp(prefix="hybrid-mcp-live-"))
        module = _load_real_app_module()
        session = module._start_mousepad("x11", app_env, root_tmp)
        server_env = app_env.copy()
        server_env.update(
            {
                "PYTHONPATH": str(ROOT / "src") + os.pathsep + server_env.get("PYTHONPATH", ""),
                "HYBRID_MCP_ALLOWED_APPS": "mousepad",
                "HYBRID_MCP_ALLOW_PIXEL": "0",
                "HYBRID_MCP_DISPLAY_BACKEND": "x11",
            }
        )
        mcp = _LiveMcp(server_env)
        init = mcp.call("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}})
        assert init["serverInfo"]["name"] == "hybrid-ui-agent"
        mcp.call("tools/list")
        snap, _ = mcp.tool("ui_snapshot", {"app_name": "mousepad", "app_pid": session.pid, "screenshot": True, "include_image": False, "max_nodes": 500})
        assert snap["ok"] is True
        assert snap["backend"] == "atspi+x11"
        assert any(n["role"] == "menu" and n["name"].strip() == "File" for n in snap["nodes"])
        text_node = next(n for n in snap["nodes"] if n["role"] == "text" and n["editable"])
        new_text = "MCP live edit\nsecond line\n"
        acted, _ = mcp.tool("ui_act", {"kind": "set_text", "node_id": text_node["id"], "text": new_text})
        assert acted["ok"] is True
        assert acted["verification"]["text_confirmed"] is True
        assert acted["snapshot"]["nodes"]  # fresh IDs returned for chaining
        after_edit = acted["snapshot"]["nodes"]
        file_node = next(n for n in after_edit if n["role"] == "menu" and n["name"].strip() == "File")
        opened, _ = mcp.tool("ui_act", {"kind": "invoke", "node_id": file_node["id"]})
        assert opened["ok"] is True
        open_nodes = opened["snapshot"]["nodes"]
        save_node = next(n for n in open_nodes if n["role"] == "menu item" and n["name"].strip() == "Save" and "click" in n["actions"])
        saved, _ = mcp.tool("ui_act", {"kind": "invoke", "node_id": save_node["id"]})
        assert saved["ok"] is True
        # Real ground truth: the GTK buffer and the file on disk both changed
        # because of actions issued only through MCP.
        assert session.doc_path.read_text(encoding="utf-8") == new_text
        final_snap, _ = mcp.tool("ui_snapshot", {"app_name": "mousepad", "app_pid": session.pid, "screenshot": False, "max_nodes": 500})
        final_text = next(n for n in final_snap["nodes"] if n["role"] == "text" and n["editable"])
        assert final_text["value"] == new_text
    finally:
        if mcp is not None:
            mcp.close()
        if session is not None:
            session.proc.terminate()
            try:
                session.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                session.proc.kill()
        xvfb.terminate()
        try:
            xvfb.wait(timeout=5)
        except subprocess.TimeoutExpired:
            xvfb.kill()
