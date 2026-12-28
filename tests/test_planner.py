from __future__ import annotations

import io
import json
import urllib.request

import pytest

from hybrid_ui_agent.models import Action, Snapshot
from hybrid_ui_agent.planner import (
    OpenAICompatiblePlanner,
    PlanDecision,
    ScriptedPlanner,
    compact_snapshot,
)


def test_scripted_planner_resolves_by_name_and_role(sample_snapshot: Snapshot):
    planner = ScriptedPlanner(
        [
            {"kind": "invoke", "target_name": "Press me", "target_role": "push button"},
            {"kind": "set_text", "target_name": "Your name", "text": "Grace"},
        ]
    )
    decision = planner.next_action("demo", sample_snapshot, [])
    assert decision.action == Action("invoke", target_id="n0002")
    decision = planner.next_action("demo", sample_snapshot, [])
    assert decision.action == Action("set_text", target_id="n0004", text="Grace")
    decision = planner.next_action("demo", sample_snapshot, [])
    assert decision.done and decision.action is None


def test_scripted_planner_reports_missing_and_ambiguous(sample_snapshot: Snapshot):
    missing = ScriptedPlanner([{"kind": "invoke", "target_name": "Nope"}]).next_action("x", sample_snapshot, [])
    assert missing.action is None and "not found" in missing.note
    doubled = Snapshot.from_dict(sample_snapshot.to_dict())
    doubled.nodes.append(
        type(doubled.nodes[0])(
            id="n0009",
            parent_id="n0001",
            role="push button",
            name="Press me",
            showing=True,
            enabled=True,
            bounds=sample_snapshot.nodes[2].bounds,
            actions=["click"],
            states=["enabled", "showing"],
        )
    )
    ambiguous = ScriptedPlanner([{"kind": "invoke", "target_name": "Press me", "target_role": "button"}]).next_action("x", doubled, [])
    assert ambiguous.action is None and "ambiguous" in ambiguous.note


def test_scripted_planner_accepts_raw_action(sample_snapshot: Snapshot):
    planner = ScriptedPlanner([Action("wait", ms=5)])
    decision = planner.next_action("x", sample_snapshot, [])
    assert decision.action == Action("wait", ms=5)


def test_scripted_planner_resolves_click_to_fresh_hitbox_center(sample_snapshot: Snapshot):
    decision = ScriptedPlanner([{"kind": "click", "target_name": "Press me", "target_role": "push button"}]).next_action("x", sample_snapshot, [])
    assert decision.action == Action("click", x=65, y=45)


def test_scripted_planner_rejects_click_target_without_hitbox(sample_snapshot: Snapshot):
    sample_snapshot.get("n0002").bounds = None
    decision = ScriptedPlanner([{"kind": "click", "target_name": "Press me"}]).next_action("x", sample_snapshot, [])
    assert decision.action is None and "no valid hitbox" in decision.note


def test_compact_snapshot_redacts_and_caps(sample_snapshot: Snapshot):
    compact = compact_snapshot(sample_snapshot)
    assert compact["id"] == "snap-test"
    nodes = {n["id"]: n for n in compact["nodes"]}
    # Password node is included for role/name context, but value is absent and flagged redacted.
    assert "value" not in nodes["n0005"]
    assert nodes["n0005"].get("redacted") is True
    # Application/filler nodes are omitted from model-facing projection.
    assert "n0000" not in nodes
    assert len(compact["nodes"]) <= 180


class _FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_openai_compatible_planner_parses_action_and_sends_snapshot(sample_snapshot: Snapshot):
    captured: dict = {}

    def transport(req: urllib.request.Request, timeout: float):
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        captured["headers"] = dict(req.header_items())
        captured["body"] = json.loads(req.data.decode())
        return _FakeResponse(
            {"choices": [{"message": {"content": "```json\n{\"done\": false, \"reason\": \"press it\", \"action\": {\"kind\": \"invoke\", \"target_id\": \"n0002\"}}\n```"}}]}
        )

    planner = OpenAICompatiblePlanner(
        model="local-vlm",
        base_url="http://127.0.0.1:9/v1",
        api_key="test-key",
        transport=transport,
        timeout_s=3.5,
    )
    decision = planner.next_action("Press the button", sample_snapshot, [{"step": 1, "ok": True}])
    assert decision.action == Action("invoke", target_id="n0002")
    assert not decision.done
    assert captured["url"] == "http://127.0.0.1:9/v1/chat/completions"
    assert captured["timeout"] == 3.5
    assert captured["headers"]["Authorization"] == "Bearer test-key"
    assert captured["body"]["model"] == "local-vlm"
    user = json.loads(captured["body"]["messages"][1]["content"])
    assert user["goal"] == "Press the button"
    assert user["snapshot"]["id"] == "snap-test"
    password_projection = next(n for n in user["snapshot"]["nodes"] if n["id"] == "n0005")
    assert password_projection.get("redacted") is True and "value" not in password_projection
    assert user["recent_results"] == [{"step": 1, "ok": True}]


def test_openai_compatible_planner_done_and_invalid(sample_snapshot: Snapshot):
    def transport_done(req, timeout):
        return _FakeResponse({"choices": [{"message": {"content": "{\"done\": true, \"reason\": \"label confirms success\"}"}}]})

    planner = OpenAICompatiblePlanner(model="m", transport=transport_done)
    decision = planner.next_action("done?", sample_snapshot, [])
    assert decision == PlanDecision(done=True, note="label confirms success")

    def transport_bad(req, timeout):
        return _FakeResponse({"choices": [{"message": {"content": "sorry, no json"}}]})

    with pytest.raises(ValueError, match="invalid|no JSON"):
        OpenAICompatiblePlanner(model="m", transport=transport_bad).next_action("x", sample_snapshot, [])

    def transport_action_bad(req, timeout):
        return _FakeResponse({"choices": [{"message": {"content": "{\"action\": {\"kind\": \"teleport\"}}"}}]})

    with pytest.raises(ValueError, match="unsupported action"):
        OpenAICompatiblePlanner(model="m", transport=transport_action_bad).next_action("x", sample_snapshot, [])
