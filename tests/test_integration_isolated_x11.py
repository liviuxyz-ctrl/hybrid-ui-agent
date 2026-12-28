"""Isolated real-X11 control scenario on a private Xvfb server.

Visible WSLg desktop tests are opt-in because they share the user's focus/input.
This module proves the full mixed semantic + hitbox-fallback scenario on a real
X11 server with zero connection to the user's display, preserving both control
coverage and non-interference.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterator

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integration

if not sys.platform.startswith("linux") or not shutil.which("Xvfb") or not shutil.which("xdpyinfo") or not shutil.which("xdotool"):
    pytest.skip("requires Linux with Xvfb, xdpyinfo and xdotool", allow_module_level=True)

from hybrid_ui_agent.agent import HybridAgent  # noqa: E402
from hybrid_ui_agent.backends import X11Backend  # noqa: E402
from hybrid_ui_agent.planner import ScriptedPlanner  # noqa: E402
from hybrid_ui_agent.policy import SafetyPolicy  # noqa: E402

APP_NAME = "hybrid-agent-test-x11"


class XvfbHarness:
    def __init__(self, rundir: Path):
        self.rundir = rundir
        self.state_path = rundir / "state-x11.json"
        self.ready_path = rundir / "ready-x11.json"
        self.app_name = APP_NAME

    def state(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8"))


@contextlib.contextmanager
def running_xvfb_harness(monkeypatch: pytest.MonkeyPatch) -> Iterator[XvfbHarness]:
    display = None
    for n in range(90, 120):
        if not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}"):
            display = f":{n}"
            break
    if display is None:
        pytest.skip("no free Xvfb display in :90..:119")
    # WSLg's /tmp/.X11-unix is read-only, so use loopback TCP instead of the
    # UNIX socket path; this remains a normal isolated X11 display.
    client_display = "127.0.0.1" + display
    xvfb = subprocess.Popen(
        ["Xvfb", display, "-screen", "0", "1280x900x24", "-listen", "tcp", "-nolisten", "local", "-ac"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        ready = False
        for _ in range(60):
            try:
                probe = subprocess.run(["xdpyinfo", "-display", client_display], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
            except subprocess.TimeoutExpired:
                probe = None
            if probe is not None and probe.returncode == 0:
                ready = True
                break
            import time

            time.sleep(0.1)
        if not ready:
            pytest.skip(f"Xvfb {display} did not become ready")
        monkeypatch.setenv("DISPLAY", client_display)
        rundir = Path(tempfile.mkdtemp(prefix="hybrid-xvfb-test-"))
        h = XvfbHarness(rundir)
        env = os.environ.copy()
        try:
            run = subprocess.run(
                ["bash", str(ROOT / "tests" / "run_gtk_harness.sh"), "x11", str(rundir)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=25,
            )
            if run.returncode != 0 or "HARNESS_READY" not in run.stdout:
                raise RuntimeError(f"harness failed on Xvfb {display}: {run.stdout[-800:]} {run.stderr[-800:]}")
            yield h
        finally:
            subprocess.run(["bash", str(ROOT / "tests" / "stop_gtk_harness.sh"), str(rundir)], cwd=ROOT, capture_output=True, text=True, timeout=10)
            shutil.rmtree(rundir, ignore_errors=True)
    finally:
        xvfb.terminate()
        try:
            xvfb.wait(timeout=5)
        except subprocess.TimeoutExpired:
            xvfb.kill()


def test_isolated_x11_full_control_scenario(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seven real actions mixing AT-SPI semantics and pixel/key fallback.

    Validates against the GTK app's own signal state and ensures the private
    Xvfb display is not the user's WSLg display.
    """
    with running_xvfb_harness(monkeypatch) as h:
        assert os.environ["DISPLAY"] != ":0", "test must not attach to the user's WSLg display"
        agent = HybridAgent(
            backend=X11Backend(),
            policy=SafetyPolicy.with_pixel_fallback(allowed_apps=(h.app_name,)),
            settle_s=0.45,
        )
        initial = agent.observe(app_name=h.app_name, screenshot=True)
        assert initial.screenshot is not None
        assert initial.screenshot.width == 480 and initial.screenshot.height == 340
        assert initial.screenshot.origin_x is not None and initial.screenshot.origin_y is not None
        assert h.state()["name"] == "Ada" and h.state()["clicks"] == 0

        plan = ScriptedPlanner(
            [
                {"kind": "invoke", "target_name": "Press me", "target_role": "push button"},
                {"kind": "click", "target_name": "Press me", "target_role": "push button"},
                {"kind": "set_text", "target_name": "Your name", "target_role": "text", "text": "Grace Hopper"},
                {"kind": "focus", "target_name": "Your name", "target_role": "text"},
                {"kind": "key", "keys": "End"},
                {"kind": "type_text", "text": " in X11"},
                {"kind": "invoke", "target_name": "Enable feature", "target_role": "check box"},
            ]
        )
        result = agent.run(
            "Press twice, rename Ada to Grace Hopper in X11, enable the feature.",
            plan,
            app_name=h.app_name,
            max_steps=12,
        )
        assert result.success and result.done, result.reason
        assert len(result.steps) == 7
        assert [s["action"]["kind"] for s in result.steps] == ["invoke", "click", "set_text", "focus", "key", "type_text", "invoke"]
        assert all(s["ok"] and s["executed"] for s in result.steps)
        assert result.steps[1]["verification"]["policy"]["target_name"] == "Press me"
        assert result.steps[1]["verification"]["observed_change"] is True
        assert result.steps[2]["verification"]["text_confirmed"] is True
        assert result.steps[5]["verification"]["changed_count"] >= 1
        assert result.steps[6]["verification"]["changed_count"] >= 1
        # Ground truth from GTK signal handlers, not only AT-SPI return values.
        state = h.state()
        assert state["clicks"] == 2
        assert state["name"] == "Grace Hopper in X11"
        assert state["enabled"] is True
        assert state["status"] == "Status: pressed 2"
        assert state["event"] == "check-toggled"
        assert state["pid"] == initial.process_ids[0]
        assert result.final_snapshot is not None
        assert result.final_snapshot.coordinate_space == "atspi_x11_screen_coords"
        assert result.final_snapshot.backend == "atspi+x11"
