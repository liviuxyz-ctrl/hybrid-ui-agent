from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hybrid_ui_agent.models import Rect, Snapshot, UINode  # noqa: E402


@pytest.fixture
def sample_snapshot() -> Snapshot:
    snapshot = Snapshot(
        id="snap-test",
        captured_at_ms=1,
        backend="test",
        coordinate_space="test",
        nodes=[
            UINode(id="n0000", parent_id=None, role="application", name="Demo", showing=True, enabled=True, bounds=Rect(0, 0, 500, 400)),
            UINode(id="n0001", parent_id="n0000", role="frame", name="Hybrid Test", showing=True, enabled=True, bounds=Rect(0, 0, 500, 400), actions=[], states=["active"]),
            UINode(id="n0002", parent_id="n0001", role="push button", name="Press me", showing=True, enabled=True, bounds=Rect(20, 30, 90, 30), actions=["click"], states=["enabled", "showing"]),
            UINode(id="n0003", parent_id="n0001", role="push button", name="Big background", showing=True, enabled=True, bounds=Rect(10, 10, 200, 100), actions=["click"], states=["enabled", "showing"]),
            UINode(id="n0004", parent_id="n0001", role="text", name="Your name", showing=True, enabled=True, bounds=Rect(20, 80, 180, 30), value="Ada", actions=[], states=["editable", "enabled", "showing"], editable=True),
            UINode(id="n0005", parent_id="n0001", role="password text", name="Password", showing=True, enabled=True, bounds=Rect(20, 120, 180, 30), value=None, states=["editable", "enabled", "showing"], editable=True, redacted=True),
            UINode(id="n0006", parent_id="n0001", role="push button", name="Disabled", showing=True, enabled=False, bounds=Rect(20, 160, 100, 30), actions=["click"], states=["enabled"]),
            UINode(id="n0007", parent_id="n0001", role="push button", name="Hidden", showing=False, enabled=True, bounds=Rect(20, 200, 100, 30), actions=["click"], states=["enabled"]),
            UINode(id="n0008", parent_id="n0001", role="label", name="Status: idle", showing=True, enabled=True, bounds=Rect(20, 240, 200, 24), states=["enabled", "showing"]),
        ],
    )
    for node in snapshot.nodes:
        node.app_name = "Demo"
    return snapshot
