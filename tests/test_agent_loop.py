from __future__ import annotations

from typing import Any

from hybrid_ui_agent.agent import HybridAgent
from hybrid_ui_agent.models import Action, Snapshot
from hybrid_ui_agent.planner import ScriptedPlanner
from hybrid_ui_agent.policy import SafetyPolicy, SEMANTIC_ACTIONS


def _clone(snapshot: Snapshot) -> Snapshot:
    return Snapshot.from_dict(snapshot.to_dict())


class FakeObserver:
    """In-memory AT-SPI stand-in with real state mutation and resnapshot."""

    def __init__(self, snapshot: Snapshot):
        self.base = _clone(snapshot)
        self.max_value_chars = 512
        self.calls: list[tuple] = []
        self.focus_target: str | None = None

    def snapshot(self, **kwargs: Any) -> Snapshot:
        self.calls.append(("snapshot", kwargs))
        s = _clone(self.base)
        s.id = f"snap-{len(self.calls):04d}"
        s.focused_node_id = self.focus_target
        return s

    def do_action(self, node_id: str, requested_action: str | None = None) -> tuple[bool, str]:
        self.calls.append(("do_action", node_id, requested_action))
        if node_id == "n0002":
            self.base.get("n0008").name = "Status: pressed"
            return True, "click"
        return False, ""

    def set_text(self, node_id: str, text: str) -> bool:
        self.calls.append(("set_text", node_id, text))
        if node_id == "n0004":
            self.base.get("n0004").value = text
            return True
        return False

    def focus(self, node_id: str) -> bool:
        self.calls.append(("focus", node_id))
        if node_id == "n0004":
            self.focus_target = node_id
            return True
        return False


class FakeBackend:
    name = "x11"

    def __init__(self, snapshot_out: Snapshot | None = None):
        self.calls: list[tuple] = []

    def click(self, x: int, y: int, button: str = "left", **kwargs: Any) -> None:
        self.calls.append(("click", x, y, button))

    def type_text(self, text: str, **kwargs: Any) -> None:
        self.calls.append(("type_text", text))

    def key(self, keys: str, **kwargs: Any) -> None:
        self.calls.append(("key", keys))


def test_semantic_agent_loop_reobserves_and_verifies(sample_snapshot: Snapshot):
    observer = FakeObserver(sample_snapshot)
    agent = HybridAgent(observer=observer, settle_s=0.0)
    result = agent.run(
        "press the button and change the name",
        ScriptedPlanner(
            [
                {"kind": "invoke", "target_name": "Press me", "target_role": "push button"},
                {"kind": "set_text", "target_name": "Your name", "target_role": "text", "text": "Grace Hopper"},
            ]
        ),
        max_steps=5,
    )
    assert result.success is True and result.done is True
    assert len(result.steps) == 2
    step1, step2 = result.steps
    assert step1["ok"] is True and step1["verification"]["native_return"] is True
    assert "n0008" in step1["verification"]["changed_node_ids"]
    assert step1["verification"]["name_after"] == "Press me"  # invoke target itself unchanged
    assert step2["ok"] is True
    assert step2["verification"]["text_confirmed"] is True
    assert step2["verification"]["value_before"] == "Ada"
    assert step2["verification"]["value_after"] == "Grace Hopper"
    assert result.final_snapshot.get("n0004").value == "Grace Hopper"
    # One observation before the first step + one after each executed action.
    assert len([c for c in observer.calls if c[0] == "snapshot"]) == 3


def test_semantic_agent_loop_refuses_pixel_action_without_side_effect(sample_snapshot: Snapshot):
    observer = FakeObserver(sample_snapshot)
    agent = HybridAgent(observer=observer, settle_s=0.0)
    result = agent.run("click the button", ScriptedPlanner([{"kind": "click", "x": 40, "y": 40}]), max_steps=2)
    assert result.success is False and result.done is False
    assert result.steps[0]["ok"] is False and result.steps[0]["executed"] is False
    assert "allow_pixel_input" in result.steps[0]["error"]
    assert not any(c[0] == "do_action" for c in observer.calls)


def test_pixel_agent_loop_uses_backend_only_when_policy_opted_in(sample_snapshot: Snapshot):
    observer = FakeObserver(sample_snapshot)
    backend = FakeBackend()
    policy = SafetyPolicy.with_pixel_fallback(allowed_apps=("Demo",))
    agent = HybridAgent(observer=observer, backend=backend, policy=policy, settle_s=0.0)
    result = agent.run("pixel click", ScriptedPlanner([{"kind": "click", "x": 40, "y": 40}]), max_steps=1)
    # One explicit click executed, then the scripted plan ends without a done action.
    assert result.success is False and result.done is False and "exhausted" in result.reason
    assert backend.calls == [("click", 40, 40, "left")]
    assert result.steps[0]["ok"] is True
    assert result.steps[0]["verification"]["policy"]["target_name"] == "Press me"


def test_planner_target_ambiguity_is_reported(sample_snapshot: Snapshot):
    clone = _clone(sample_snapshot)
    duplicate = _clone(sample_snapshot).get("n0002")
    duplicate.id = "n0009"
    clone.nodes.append(duplicate)
    result = HybridAgent(observer=FakeObserver(clone), settle_s=0.0).run(
        "x", ScriptedPlanner([{"kind": "invoke", "target_name": "Press me"}]), max_steps=2
    )
    assert result.success is False and "ambiguous" in result.reason
    assert result.steps == []


def test_agent_text_verification_fails_if_value_unchanged(sample_snapshot: Snapshot):
    class NoopTextObserver(FakeObserver):
        def set_text(self, node_id: str, text: str) -> bool:
            self.calls.append(("set_text", node_id, text))
            return True

    result = HybridAgent(observer=NoopTextObserver(sample_snapshot), settle_s=0.0).run(
        "edit", ScriptedPlanner([{"kind": "set_text", "target_name": "Your name", "text": "Grace"}]), max_steps=2
    )
    assert result.success is False
    assert result.steps[0]["ok"] is False
    assert result.steps[0]["verification"]["text_confirmed"] is False
