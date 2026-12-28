"""End-to-end tests against a REAL GTK3 window over AT-SPI on X11 and Wayland.

Run inside Ubuntu WSLg:
    PYTHONPATH=src python3 -m pytest tests/test_integration_wsl.py -v
Skipped automatically where a Linux GUI/AT-SPI session is not available.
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


def _linux_gui_available() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


if not _linux_gui_available():
    pytest.skip("requires a Linux graphical session with AT-SPI", allow_module_level=True)

if os.environ.get("AGENT_INTERACTIVE_DESKTOP_TESTS") != "1":
    # These tests deliberately open visible GTK windows on the user's WSLg
    # desktop. They are kept as opt-in acceptance evidence, because the user
    # asked that normal automation never share or steal their keyboard/focus.
    # Default runs use isolated Xvfb + headless Sway instead.
    pytest.skip(
        "visible WSLg tests are opt-in; set AGENT_INTERACTIVE_DESKTOP_TESTS=1 (isolated GUI tests run by default)",
        allow_module_level=True,
    )

from hybrid_ui_agent.agent import HybridAgent  # noqa: E402
from hybrid_ui_agent.atspi_observer import AtspiObserver  # noqa: E402
from hybrid_ui_agent.backends import WaylandBackend, X11Backend  # noqa: E402
from hybrid_ui_agent.planner import ScriptedPlanner  # noqa: E402
from hybrid_ui_agent.policy import SafetyPolicy  # noqa: E402


class Harness:
    def __init__(self, backend: str, rundir: Path):
        self.backend = backend
        self.rundir = rundir
        self.app_name = f"hybrid-agent-test-{backend}"
        self.title = f"Hybrid Agent Test {backend.upper()}"
        self.state_path = rundir / f"state-{backend}.json"
        self.ready_path = rundir / f"ready-{backend}.json"
        self.pid = -1

    def state(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def make_agent(self, *, pixel: bool = False, backend_obj=None, observer=None, settle_s: float = 0.25) -> HybridAgent:
        if backend_obj is None:
            backend_obj = X11Backend() if self.backend == "x11" else WaylandBackend()
        policy = (
            SafetyPolicy.with_pixel_fallback(allowed_apps=(self.app_name,))
            if pixel
            else SafetyPolicy()
        )
        return HybridAgent(observer=observer or AtspiObserver(), backend=backend_obj, policy=policy, settle_s=settle_s)


@contextlib.contextmanager
def running_harness(backend: str) -> Iterator[Harness]:
    rundir = Path(tempfile.mkdtemp(prefix=f"hybrid-agent-test-{backend}-"))
    harness = Harness(backend, rundir)
    script = ROOT / "tests" / "run_gtk_harness.sh"
    run = subprocess.run(["bash", str(script), backend, str(rundir)], cwd=ROOT, capture_output=True, text=True, timeout=25)
    if run.returncode != 0 or "HARNESS_READY" not in run.stdout:
        shutil.rmtree(rundir, ignore_errors=True)
        raise RuntimeError(f"harness failed ({run.returncode}): {run.stdout[-1000:]} {run.stderr[-1000:]}")
    ready = json.loads(harness.ready_path.read_text(encoding="utf-8"))
    harness.pid = int(ready["pid"])
    try:
        yield harness
    finally:
        stop = ROOT / "tests" / "stop_gtk_harness.sh"
        subprocess.run(["bash", str(stop), str(rundir)], cwd=ROOT, capture_output=True, text=True, timeout=10)
        shutil.rmtree(rundir, ignore_errors=True)


@pytest.mark.parametrize("backend", ["x11", "wayland"])
def test_real_semantic_agent_loop_on_both_backends(backend: str) -> None:
    with running_harness(backend) as h:
        agent = h.make_agent()
        result = agent.run(
            "Press the button; set Your name to Grace Hopper; enable the feature; focus the entry.",
            ScriptedPlanner(
                [
                    {"kind": "invoke", "target_name": "Press me", "target_role": "push button"},
                    {"kind": "set_text", "target_name": "Your name", "target_role": "text", "text": "Grace Hopper"},
                    {"kind": "invoke", "target_name": "Enable feature", "target_role": "check box"},
                    {"kind": "focus", "target_name": "Your name", "target_role": "text"},
                ]
            ),
            app_name=h.app_name,
            max_steps=6,
        )
        assert result.success and result.done, result.reason
        assert len(result.steps) == 4
        assert all(step["ok"] and step["executed"] for step in result.steps)
        # Ground truth from the app's own signal handlers, not just AT-SPI return codes.
        state = h.state()
        assert state["clicks"] == 1
        assert state["name"] == "Grace Hopper"
        assert state["enabled"] is True
        assert state["status"] == "Status: pressed 1"
        assert state["pid"] == h.pid
        steps = result.steps
        assert steps[0]["verification"]["native_return"] is True
        assert steps[0]["verification"]["changed_count"] >= 1
        assert steps[1]["verification"]["text_confirmed"] is True
        assert steps[1]["verification"]["value_before"] == "Ada"
        assert steps[1]["verification"]["value_after"] == "Grace Hopper"
        assert steps[3]["verification"]["focus_confirmed"] is True
        final = result.final_snapshot
        assert final is not None
        assert final.backend == f"atspi+{backend}"
        assert final.coverage == "accessibility_tree"
        entry = final.find(name="Your name", role="text")[0]
        assert entry.name_source == "labelled_by"
        assert entry.editable and entry.value == "Grace Hopper"
        assert entry.bounds is not None and entry.bounds.valid_hitbox
        assert final.process_ids == [h.pid]
        assert final.app_names == [h.app_name]
        if backend == "x11":
            assert final.coordinate_space == "atspi_x11_screen_coords"
        else:
            assert final.coordinate_space == "atspi_wayland_window_relative_unverified"


def test_real_x11_screenshot_fallback_and_hitbox_mapping() -> None:
    with running_harness("x11") as h:
        agent = h.make_agent()
        snapshot = agent.observe(app_name=h.app_name, screenshot=True)
        shot = snapshot.screenshot
        assert shot is not None, snapshot.warnings
        assert shot.width == 480 and shot.height == 340
        assert "xwd" in shot.source and "WSLg" in shot.source
        assert shot.origin_x is not None and shot.origin_y is not None
        assert Path(shot.path).exists() and Path(shot.path).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert snapshot.coverage == "accessibility_tree+video_fallback"
        assert not snapshot.warnings
        # The screenshot is real pixels, not a blank placeholder.
        from PIL import Image, ImageStat

        with Image.open(shot.path) as image:
            assert image.size == (shot.width, shot.height)
            variance = ImageStat.Stat(image.convert("L")).var[0]
            assert variance > 20, f"unexpectedly flat screenshot (variance {variance})"
        button = snapshot.find(name="Press me", role="push button")[0]
        assert button.bounds is not None
        cx, cy = button.bounds.center
        rel_x, rel_y = cx - shot.origin_x, cy - shot.origin_y
        assert 0 <= rel_x < shot.width and 0 <= rel_y < shot.height
        # AT-SPI widget extents in this WSLg X11 session align with xwd's
        # outer-window origin (x=726,y=397), not xdotool's CSD client origin.
        assert 0 < rel_x < shot.width and 0 < rel_y < shot.height


def test_real_x11_pixel_click_from_hitbox() -> None:
    with running_harness("x11") as h:
        agent = h.make_agent(pixel=True, settle_s=0.4)
        snapshot = agent.observe(app_name=h.app_name, screenshot=True)
        button = snapshot.find(name="Press me", role="push button")[0]
        assert button.bounds is not None
        x, y = button.bounds.center
        result = agent.run(
            "Click the visible Press me button using its reported hitbox center.",
            ScriptedPlanner([{"kind": "click", "x": x, "y": y}]),
            app_name=h.app_name,
            max_steps=2,
        )
        assert result.success, result.reason
        assert result.steps[0]["ok"] is True
        verification = result.steps[0]["verification"]
        assert verification["policy"]["target_name"] == "Press me"
        assert verification["observed_change"] is True
        state = h.state()
        assert state["clicks"] == 1 and state["status"] == "Status: pressed 1"


def test_real_x11_pixel_typing_and_key_fallback() -> None:
    with running_harness("x11") as h:
        agent = h.make_agent(pixel=True, settle_s=0.35)
        plan = ScriptedPlanner(
            [
                {"kind": "set_text", "target_name": "Your name", "target_role": "text", "text": ""},
                {"kind": "focus", "target_name": "Your name", "target_role": "text"},
                {"kind": "type_text", "text": "hello"},
                {"kind": "key", "keys": "BackSpace"},
            ]
        )
        result = agent.run("Clear the name, focus it, type hello, then delete the last character.", plan, app_name=h.app_name, max_steps=7)
        assert result.success, result.reason
        assert len(result.steps) == 4
        assert all(step["ok"] for step in result.steps)
        assert h.state()["name"] == "hell"


def test_real_wayland_reports_capture_gap_and_fails_closed_for_pixel_click() -> None:
    if not Path("/mnt/wslg").exists():
        pytest.skip("WSLg-specific compositor capability test")
    with running_harness("wayland") as h:
        # Native Wayland works semantically, but WSLg's Weston has neither
        # wlr-screencopy nor an input helper installed: be honest and fail closed.
        agent = h.make_agent(pixel=True)
        snapshot = agent.observe(app_name=h.app_name, screenshot=True)
        assert snapshot.coverage == "accessibility_tree"
        assert snapshot.screenshot is None
        assert any("screenshot unavailable" in w and "screencopy" in w for w in snapshot.warnings)
        assert snapshot.coordinate_space.endswith("window_relative_unverified")
        button = snapshot.find(name="Press me", role="push button")[0]
        assert button.bounds is not None and button.bounds.valid_hitbox
        x, y = button.bounds.center
        result = agent.run(
            "Attempt a Wayland pixel click; must fail closed.",
            ScriptedPlanner([{"kind": "click", "x": x, "y": y}]),
            app_name=h.app_name,
            max_steps=1,
        )
        assert result.success is False
        assert "Wayland coordinate click" in result.steps[0]["error"]
        assert result.steps[0]["executed"] is False
        state = h.state()
        assert state["clicks"] == 0 and state["name"] == "Ada"
