"""Real Wayland validation on a headless wlroots compositor (Sway).

This complements WSLg's Weston: here grim can screenshot the Wayland output and
wtype's virtual-keyboard protocol is supported. Skipped when Sway/grim/wtype
are not installed.
"""

from __future__ import annotations

import contextlib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterator

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integration

if not sys.platform.startswith("linux") or not all(shutil.which(t) for t in ("sway", "grim", "wtype")):
    pytest.skip("requires Linux with sway, grim and wtype installed", allow_module_level=True)

from hybrid_ui_agent.agent import HybridAgent  # noqa: E402
from hybrid_ui_agent.backends import WaylandBackend  # noqa: E402
from hybrid_ui_agent.planner import ScriptedPlanner  # noqa: E402
from hybrid_ui_agent.policy import SafetyPolicy  # noqa: E402


class SwayHarness:
    def __init__(self, rundir: Path, backend: str = "wayland"):
        self.rundir = rundir
        self.backend = backend
        self.app_name = f"hybrid-agent-test-{backend}"
        self.state_path = rundir / f"state-{backend}.json"
        self.ready_path = rundir / f"ready-{backend}.json"

    def state(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8"))


@contextlib.contextmanager
def running_sway_harness(monkeypatch: pytest.MonkeyPatch) -> Iterator[SwayHarness]:
    start_script = ROOT / "tests" / "start_sway_headless.sh"
    start = subprocess.run(["bash", str(start_script)], cwd=ROOT, capture_output=True, text=True, timeout=25)
    if start.returncode != 0 or "SWAY_READY" not in start.stdout:
        pytest.skip(f"headless Sway could not start: {start.stdout[-500:]} {start.stderr[-500:]}")
    match = re.search(r"runtime=(\S+) display=(\S+)", start.stdout)
    assert match, start.stdout
    runtime, display = match.group(1), match.group(2)
    socks = glob.glob(f"{runtime}/sway-ipc.*.sock")
    assert socks, f"no Sway IPC socket in {runtime}"
    monkeypatch.setenv("XDG_RUNTIME_DIR", runtime)
    monkeypatch.setenv("WAYLAND_DISPLAY", display)
    monkeypatch.setenv("SWAYSOCK", socks[0])

    rundir = Path(tempfile.mkdtemp(prefix="hybrid-agent-wlroots-"))
    harness = SwayHarness(rundir)
    run_env = os.environ.copy()
    run_env.update({"XDG_RUNTIME_DIR": runtime, "WAYLAND_DISPLAY": display, "SWAYSOCK": socks[0]})
    try:
        run = subprocess.run(
            ["bash", str(ROOT / "tests" / "run_gtk_harness.sh"), "wayland", str(rundir)],
            cwd=ROOT,
            env=run_env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        if run.returncode != 0 or "HARNESS_READY" not in run.stdout:
            raise RuntimeError(f"harness failed under Sway: {run.stdout[-1000:]} {run.stderr[-1000:]}")
        yield harness
    finally:
        subprocess.run(["bash", str(ROOT / "tests" / "stop_gtk_harness.sh"), str(rundir)], cwd=ROOT, capture_output=True, text=True, timeout=10)
        subprocess.run(["bash", str(ROOT / "tests" / "stop_sway_headless.sh")], cwd=ROOT, capture_output=True, text=True, timeout=10)
        shutil.rmtree(rundir, ignore_errors=True)


def test_real_wlroots_wayland_screenshot_and_virtual_keyboard_typing(monkeypatch: pytest.MonkeyPatch) -> None:
    with running_sway_harness(monkeypatch) as h:
        agent = HybridAgent(
            backend=WaylandBackend(),
            policy=SafetyPolicy.with_pixel_fallback(allowed_apps=(h.app_name,)),
            settle_s=0.5,
        )
        snapshot = agent.observe(app_name=h.app_name, screenshot=True)
        shot = snapshot.screenshot
        assert shot is not None, snapshot.warnings
        assert (shot.width, shot.height) == (1280, 720)
        assert shot.source.startswith("grim (Wayland)")
        assert Path(shot.path).exists() and Path(shot.path).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert shot.origin_x is None and shot.origin_y is None
        assert snapshot.coverage == "accessibility_tree+video_fallback"
        assert snapshot.coordinate_space == "atspi_wayland_window_relative_unverified"
        assert not snapshot.warnings
        # The harness fills this headless output, so its window-local hitboxes
        # are usable directly against the screenshot in this controlled case.
        button = snapshot.find(name="Press me", role="push button")[0]
        assert button.bounds is not None
        assert 0 <= button.bounds.center[0] < shot.width and 0 <= button.bounds.center[1] < shot.height

        plan = ScriptedPlanner(
            [
                {"kind": "invoke", "target_name": "Press me", "target_role": "push button"},
                {"kind": "set_text", "target_name": "Your name", "target_role": "text", "text": ""},
                {"kind": "focus", "target_name": "Your name", "target_role": "text"},
                {"kind": "type_text", "text": "Grace Hopper on Wayland"},
                {"kind": "invoke", "target_name": "Enable feature", "target_role": "check box"},
            ]
        )
        result = agent.run("Press, name Grace Hopper on Wayland, then enable the feature", plan, app_name=h.app_name, max_steps=9)
        assert result.success, result.reason
        assert len(result.steps) == 5
        assert [step["action"]["kind"] for step in result.steps] == ["invoke", "set_text", "focus", "type_text", "invoke"]
        assert all(step["ok"] for step in result.steps)
        # Ground truth from the GTK widgets' signal handlers.
        state = h.state()
        assert state["name"] == "Grace Hopper on Wayland"
        assert state["clicks"] == 1
        assert state["enabled"] is True
        assert state["status"] == "Status: pressed 1"
        assert state["event"] == "check-toggled"
        # A second observation now reports focus that AT-SPI initially omitted.
        assert result.final_snapshot is not None
        assert result.final_snapshot.find(name="Your name", role="text")[0].value == "Grace Hopper on Wayland"
