from __future__ import annotations

import pytest

from hybrid_ui_agent.models import Action, Rect, Snapshot, UINode
from hybrid_ui_agent.policy import PolicyViolation, SafetyPolicy


def test_rect_geometry():
    rect = Rect(10, 20, 100, 40)
    assert rect.center == (60, 40)
    assert rect.contains(10, 20)
    assert rect.contains(109, 59)
    assert not rect.contains(110, 59)
    assert not rect.contains(9, 20)
    assert rect.valid_hitbox
    assert not Rect(0, 0, 0, 10).valid_hitbox
    assert Rect.from_dict(rect.to_dict()) == rect


def test_action_validation():
    assert Action("invoke", target_id="n1").to_dict() == {"kind": "invoke", "target_id": "n1", "button": "left", "ms": 0}
    assert Action.from_dict({"kind": "click", "x": 1, "y": 2}).kind == "click"
    with pytest.raises(ValueError):
        Action("invoke")
    with pytest.raises(ValueError):
        Action("click", x=1)
    with pytest.raises(ValueError):
        Action("set_text", target_id="n1")
    with pytest.raises(ValueError):
        Action("unknown")


def test_snapshot_find_and_roundtrip(sample_snapshot: Snapshot):
    buttons = sample_snapshot.find(role="push button", showing_only=True)
    assert [n.name for n in buttons] == ["Press me", "Big background", "Disabled"]
    assert [n.name for n in sample_snapshot.find(role="push button", showing_only=False)] == ["Press me", "Big background", "Disabled", "Hidden"]
    assert sample_snapshot.find(name="your name")[0].id == "n0004"
    assert sample_snapshot.find(containing="status")[0].id == "n0008"
    sample_snapshot.get("n0002").name = "Press me      "
    assert sample_snapshot.find(name="Press me")[0].id == "n0002"
    rebuilt = Snapshot.from_dict(sample_snapshot.to_dict())
    assert rebuilt.to_dict() == sample_snapshot.to_dict()
    assert rebuilt.get("n0005").redacted is True


def test_default_policy_allows_semantic_action(sample_snapshot: Snapshot):
    policy = SafetyPolicy()
    audit = policy.validate(Action("invoke", target_id="n0002"), sample_snapshot)
    assert audit["decision"] == "allow"
    audit = policy.validate(Action("set_text", target_id="n0004", text="Grace"), sample_snapshot)
    assert audit["target_name"] == "Your name"
    audit = policy.validate(Action("wait", ms=1), None)
    assert audit["decision"] == "allow"


@pytest.mark.parametrize(
    "action, expected",
    [
        (Action("click", x=40, y=40), "allow_pixel_input"),
        (Action("type_text", text="hello"), "allow_pixel_input"),
        (Action("key", keys="ctrl+s"), "allow_pixel_input"),
    ],
)
def test_default_policy_denies_pixel_actions(sample_snapshot: Snapshot, action: Action, expected: str):
    with pytest.raises(PolicyViolation, match=expected):
        SafetyPolicy().validate(action, sample_snapshot)


@pytest.mark.parametrize(
    "action, match",
    [
        (Action("invoke", target_id="missing"), "not in the current snapshot"),
        (Action("invoke", target_id="n0006"), "disabled"),
        (Action("invoke", target_id="n0007"), "not showing"),
        (Action("invoke", target_id="n0008"), "no AT-SPI actions"),
        (Action("set_text", target_id="n0002", text="x"), "editable"),
        (Action("set_text", target_id="n0005", text="secret"), "sensitive"),
        (Action("invoke", target_id="n0005"), "sensitive"),
    ],
)
def test_default_policy_blocks_unsafe_semantic_targets(sample_snapshot: Snapshot, action: Action, match: str):
    with pytest.raises(PolicyViolation, match=match):
        SafetyPolicy().validate(action, sample_snapshot)


def test_pixel_policy_requires_trusted_hitbox(sample_snapshot: Snapshot):
    policy = SafetyPolicy.with_pixel_fallback(allowed_apps=("Demo",))
    # Shared point (40,40) lies in both the background node and the smaller button;
    # smallest containing non-sensitive hitbox wins.
    audit = policy.validate(Action("click", x=40, y=40), sample_snapshot)
    assert audit["target_id"] == "n0002"
    assert audit["target_name"] == "Press me"
    with pytest.raises(PolicyViolation, match="trusted showing hitbox"):
        policy.validate(Action("click", x=450, y=350), sample_snapshot)
    # Sensitive password field is never considered a click target.
    with pytest.raises(PolicyViolation, match="trusted showing hitbox"):
        SafetyPolicy.with_pixel_fallback().validate(Action("click", x=100, y=130), sample_snapshot)


def test_policy_app_allowlist(sample_snapshot: Snapshot):
    policy = SafetyPolicy(allowed_apps=frozenset({"OtherApp"}))
    with pytest.raises(PolicyViolation, match="allowed_apps"):
        policy.validate(Action("invoke", target_id="n0002"), sample_snapshot)
    with pytest.raises(PolicyViolation, match="allowed_apps"):
        SafetyPolicy.with_pixel_fallback(allowed_apps=("OtherApp",)).validate(Action("click", x=40, y=40), sample_snapshot)


def test_sensitive_override_is_explicit(sample_snapshot: Snapshot):
    policy = SafetyPolicy(allow_sensitive_controls=True)
    audit = policy.validate(Action("set_text", target_id="n0005", text="secret"), sample_snapshot)
    assert audit["target_id"] == "n0005"


def test_max_text_length(sample_snapshot: Snapshot):
    policy = SafetyPolicy(max_text_length=3)
    with pytest.raises(PolicyViolation, match="max_text_length"):
        policy.validate(Action("set_text", target_id="n0004", text="long"), sample_snapshot)
