"""Real installed-app integration tests: Mousepad 0.6.1 on isolated X11 and Sway.

Uses the same showcase runner that produced the published evidence frames. The
assertions are about the real app: AT-SPI buffer value, window title modified
flag, saved file bytes on disk, and exact expected text.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integration

if not sys.platform.startswith("linux") or not shutil.which("mousepad"):
    pytest.skip("requires Linux with the real Mousepad desktop app", allow_module_level=True)


def _load_showcase() -> ModuleType:
    spec = importlib.util.spec_from_file_location("showcase_real_app_test_module", ROOT / "scripts" / "showcase_real_app.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_real_mousepad_x11_edit_menu_click_and_save(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    if not shutil.which("Xvfb") or not shutil.which("xdotool") or not shutil.which("xdpyinfo"):
        pytest.skip("requires Xvfb/xdotool/xdpyinfo")
    module = _load_showcase()
    monkeypatch.setattr(module, "RAW", tmp_path / "raw")
    trace = module.run_x11()
    assert "Mousepad" in trace["app"]
    assert trace["state_initial"]["buffer_text"] == module.DRAFT
    assert trace["state_initial"]["title_modified"] is False
    assert len(trace["steps"]) == 7
    assert [s["action"]["kind"] for s in trace["steps"]] == ["focus", "set_text", "key", "key", "type_text", "click", "invoke"]
    # The File menu was opened by a real hitbox click and Save by AT-SPI action.
    assert trace["steps"][5]["target"]["role"] == "menu"
    assert trace["steps"][5]["target"]["name"].strip() == "File"
    assert trace["steps"][6]["target"]["name"].strip() == "Save"
    # The real GTK title showed the modified asterisk until Save cleared it.
    assert trace["steps"][1]["state_after"]["title_modified"] is True
    assert trace["steps"][6]["state_after"]["title_modified"] is False
    assert trace["state_final"]["buffer_text"] == module.FINAL_X11
    assert trace["state_final"]["disk_text"] == module.FINAL_X11
    assert trace["state_final"]["buffer_matches_disk"] is True
    assert trace["final_disk_matches_expected"] is True
    assert trace["buffer_matches_expected"] is True
    assert "MISSION_CONTROL.md" in trace["steps"][6]["state_after"]["window_title"]
    assert (tmp_path / "raw" / "mousepad-x11" / "final-on-disk.md").read_text(encoding="utf-8") == module.FINAL_X11


def test_real_mousepad_sway_typing_menu_invoke_and_save(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    if not all(shutil.which(t) for t in ("sway", "grim", "wtype")):
        pytest.skip("requires sway/grim/wtype")
    module = _load_showcase()
    monkeypatch.setattr(module, "RAW", tmp_path / "raw")
    trace = module.run_sway()
    assert "Mousepad" in trace["app"]
    assert trace["frame_width"] == 1280 and trace["frame_height"] == 720
    assert len(trace["steps"]) == 5
    assert [s["action"]["kind"] for s in trace["steps"]] == ["set_text", "focus", "type_text", "invoke", "invoke"]
    assert trace["steps"][3]["target"]["role"] == "menu"
    assert trace["steps"][3]["target"]["name"].strip() == "File"
    assert trace["steps"][4]["target"]["name"].strip() == "Save"
    assert trace["steps"][2]["state_after"]["title_modified"] is True
    assert trace["steps"][4]["state_after"]["title_modified"] is False
    # The whole 731-character document was actually typed via wtype.
    assert trace["state_final"]["buffer_text"] == module.FINAL_WAYLAND
    assert trace["state_final"]["disk_text"] == module.FINAL_WAYLAND
    assert trace["final_disk_matches_expected"] is True
    assert trace["buffer_matches_expected"] is True
    assert trace["state_final"]["buffer_lines"] > 15
    assert (tmp_path / "raw" / "mousepad-wayland-sway" / "final-on-disk.md").read_text(encoding="utf-8") == module.FINAL_WAYLAND
