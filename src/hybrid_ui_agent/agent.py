"""Observation → decision → action → re-observation loop."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .atspi_observer import AtspiActionError, AtspiObserver
from .backends import BackendUnavailable, CapturedImage, InputBackendError, X11Backend, WaylandBackend, save_capture
from .models import Action, ActionResult, Screenshot, Snapshot
from .planner import Planner, PlanDecision, ScriptedPlanner
from .policy import PolicyViolation, SafetyPolicy


@dataclass(slots=True)
class RunResult:
    goal: str
    success: bool
    done: bool
    reason: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    final_snapshot: Snapshot | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "success": self.success,
            "done": self.done,
            "reason": self.reason,
            "steps": self.steps,
            "final_snapshot": self.final_snapshot.to_dict() if self.final_snapshot else None,
        }


class HybridAgent:
    """Real local runtime.

    Re-observes AT-SPI before every step, asks a pluggable planner for one
    action, validates that action through a default-deny policy, executes it,
    sleeps for UI settling, then re-observes and reports what changed.
    """

    def __init__(
        self,
        *,
        observer: AtspiObserver | None = None,
        backend: X11Backend | WaylandBackend | None = None,
        policy: SafetyPolicy | None = None,
        settle_s: float = 0.35,
        capture_dir: str | None = None,
    ) -> None:
        self.observer = observer or AtspiObserver()
        self.backend = backend
        self.policy = policy or SafetyPolicy()
        self.settle_s = settle_s
        self.capture_dir = capture_dir
        self.last_snapshot: Snapshot | None = None
        self._scope: dict[str, Any] = {}

    @property
    def backend_label(self) -> str:
        return f"atspi+{self.backend.name}" if self.backend is not None else "atspi"

    def observe(
        self,
        *,
        app_pid: int | None = None,
        app_name: str | None = None,
        include_hidden: bool = False,
        screenshot: bool = False,
    ) -> Snapshot:
        self._scope = {"app_pid": app_pid, "app_name": app_name, "include_hidden": include_hidden}
        snapshot = self.observer.snapshot(
            app_pid=app_pid,
            app_name=app_name,
            include_hidden=include_hidden,
            backend_label=self.backend_label,
            screenshot=None,
        )
        if screenshot:
            if self.backend is None:
                snapshot.warnings.append("screenshot requested but no display backend is configured")
            else:
                target = snapshot.get(snapshot.active_window_id or "")
                if target is None:
                    # Some apps (and bare Xvfb without a WM) omit ACTIVE state.
                    # Use the first showing top-level window for per-window capture.
                    target = next(
                        (
                            n
                            for n in snapshot.nodes
                            if n.showing and n.depth <= 2 and n.role.casefold() in {"frame", "window", "dialog"}
                        ),
                        None,
                    )
                window_name = target.name if target is not None and target.name else app_name
                window_pid = target.process_id if target is not None and target.process_id else app_pid
                try:
                    captured = self.backend.capture(window_name=window_name, window_pid=window_pid)
                    snapshot.screenshot = self._save_screenshot(captured)
                except (BackendUnavailable, InputBackendError) as exc:
                    snapshot.warnings.append(f"screenshot unavailable: {exc}")
        if snapshot.screenshot is not None:
            snapshot.coverage = "accessibility_tree+video_fallback"
        self.last_snapshot = snapshot
        return snapshot

    def refresh(self) -> Snapshot:
        return self.observe(**self._scope)

    def _save_screenshot(self, captured: CapturedImage) -> Screenshot:
        if self.capture_dir is None:
            import tempfile

            base = Path(tempfile.gettempdir()) / "hybrid-ui-agent-captures"
        else:
            base = Path(self.capture_dir)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = base / f"screen-{stamp}-{int(time.time() * 1000) % 100000:05d}.png"
        meta = save_capture(captured, str(path))
        return Screenshot(**meta)  # type: ignore[arg-type]

    def _verify_after(self, before: Snapshot, after: Snapshot, target_id: str | None = None) -> dict[str, Any]:
        verification: dict[str, Any] = {
            "snapshot_before": before.id,
            "snapshot_after": after.id,
            "node_count_before": len(before.nodes),
            "node_count_after": len(after.nodes),
            "focused_before": before.focused_node_id,
            "focused_after": after.focused_node_id,
            "warnings_after": list(after.warnings),
        }
        if target_id is not None:
            old = before.get(target_id)
            new = after.get(target_id)
            verification["target_present_after"] = new is not None
            if old is not None and new is not None:
                verification["value_before"] = old.value
                verification["value_after"] = new.value
                verification["states_before"] = list(old.states)
                verification["states_after"] = list(new.states)
                verification["name_before"] = old.name
                verification["name_after"] = new.name
        old_signatures = {n.id: (n.name, n.value, tuple(n.states)) for n in before.nodes}
        changed = [
            n.id
            for n in after.nodes
            if old_signatures.get(n.id) != (n.name, n.value, tuple(n.states))
        ]
        verification["changed_node_ids"] = changed[:40]
        verification["changed_count"] = len(changed)
        return verification

    def execute(self, action: Action, snapshot: Snapshot | None = None) -> ActionResult:
        before = snapshot or self.last_snapshot or self.observe()
        audit = self.policy.validate(action, before)
        if action.kind == "wait":
            ms = max(1, int(action.ms or 250))
            time.sleep(ms / 1000.0)
            after = self.refresh()
            return ActionResult(ok=True, executed=True, action=action, message=f"waited {ms} ms", verification={"policy": audit}, snapshot=after)
        if action.kind in {"click", "type_text", "key"}:
            if self.backend is None:
                raise BackendUnavailable(f"{action.kind} needs a display backend")
            active = before.get(before.active_window_id or "")
            window_name = active.name if active is not None and active.name else None
            window_pid = active.process_id if active is not None else None
            if window_pid is None:
                target_node = before.get(str(audit.get("target_id", "")))
                window_pid = target_node.process_id if target_node is not None else None
            if action.kind == "click":
                self.backend.click(
                    int(action.x or 0),
                    int(action.y or 0),
                    action.button,
                    window_name=window_name,
                    window_pid=window_pid,
                )  # type: ignore[arg-type]
                message = f"clicked {action.button} at ({action.x}, {action.y})"
            elif action.kind == "type_text":
                self.backend.type_text(action.text or "", window_name=window_name, window_pid=window_pid)
                message = f"typed {len(action.text or '')} characters"
            else:
                self.backend.key(action.keys or "", window_name=window_name, window_pid=window_pid)
                message = f"sent key chord {action.keys}"
            time.sleep(self.settle_s)
            after = self.refresh()
            verification = {"policy": audit, **self._verify_after(before, after, audit.get("target_id"))}
            verification["observed_change"] = bool(
                verification.get("changed_count")
                or verification.get("focused_before") != verification.get("focused_after")
                or verification.get("node_count_before") != verification.get("node_count_after")
            )
            return ActionResult(
                ok=True,
                executed=True,
                action=action,
                message=message,
                verification=verification,
                snapshot=after,
            )

        target_id = action.target_id or ""
        before_node = before.get(target_id)
        if action.kind == "invoke":
            returned, used = self.observer.do_action(target_id, action.native_action)
            message = f"invoked AT-SPI action {used!r} on {target_id}"
        elif action.kind == "set_text":
            returned = self.observer.set_text(target_id, action.text or "")
            message = f"set editable text on {target_id} ({len(action.text or '')} chars)"
        elif action.kind == "focus":
            returned = self.observer.focus(target_id)
            message = f"requested AT-SPI focus on {target_id}"
        else:  # pragma: no cover - guarded by Action/Policy
            raise ValueError(f"unsupported action {action.kind}")
        time.sleep(self.settle_s)
        after = self.refresh()
        verification = {"policy": audit, "native_return": bool(returned), **self._verify_after(before, after, target_id)}
        ok = bool(returned)
        if action.kind == "set_text":
            after_node = after.get(target_id)
            expected = (action.text or "")[: self.observer.max_value_chars]
            verification["expected_text_prefix"] = expected
            observed = after_node.value if after_node is not None else None
            verification["text_confirmed"] = observed is not None and (observed == expected or observed.startswith(expected))
            ok = ok and bool(verification["text_confirmed"])
        if action.kind == "focus":
            verification["focus_confirmed"] = after.focused_node_id == target_id
            # Some Wayland/AT-SPI combinations accept grabFocus but do not
            # publish any FOCUSED state afterward. Keep native_return=True as a
            # provisional success only when focus is entirely unreported; if a
            # different node is focused, verification still fails.
            verification["focus_state_reported"] = after.focused_node_id is not None
            ok = ok and (bool(verification["focus_confirmed"]) or after.focused_node_id is None)
        return ActionResult(ok=ok, executed=True, action=action, message=message, verification=verification, snapshot=after)

    def run(
        self,
        goal: str,
        planner: Planner,
        *,
        max_steps: int = 20,
        app_pid: int | None = None,
        app_name: str | None = None,
        include_hidden: bool = False,
        screenshot: bool = False,
        stop_on_error: bool = True,
        trace_path: str | None = None,
    ) -> RunResult:
        history: list[dict[str, Any]] = []
        current_goal = goal
        snapshot = self.observe(app_pid=app_pid, app_name=app_name, include_hidden=include_hidden, screenshot=screenshot)
        for step_no in range(1, max_steps + 1):
            if self.last_snapshot is not snapshot:
                snapshot = self.refresh()
            try:
                decision: PlanDecision = planner.next_action(current_goal, snapshot, history)
            except Exception as exc:
                result = RunResult(goal=goal, success=False, done=False, reason=f"planner error: {type(exc).__name__}: {exc}", steps=history, final_snapshot=snapshot)
                self._write_trace(trace_path, result)
                return result
            if decision.action is None:
                result = RunResult(
                    goal=goal,
                    success=decision.done,
                    done=decision.done,
                    reason=decision.note or ("goal complete" if decision.done else "planner requested stop without an action"),
                    steps=history,
                    final_snapshot=snapshot,
                )
                self._write_trace(trace_path, result)
                return result
            action = decision.action
            try:
                action_result = self.execute(action, snapshot=snapshot)
            except (PolicyViolation, BackendUnavailable, InputBackendError, AtspiActionError, ValueError) as exc:
                record = {
                    "step": step_no,
                    "note": decision.note,
                    "action": action.to_dict(),
                    "ok": False,
                    "executed": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
                history.append(record)
                if stop_on_error:
                    result = RunResult(goal=goal, success=False, done=False, reason=record["error"], steps=history, final_snapshot=self.last_snapshot)
                    self._write_trace(trace_path, result)
                    return result
                snapshot = self.refresh()
                continue
            record = {"step": step_no, "note": decision.note, **action_result.to_dict(include_snapshot=False)}
            history.append(record)
            snapshot = action_result.snapshot or self.last_snapshot or self.refresh()
            if not action_result.ok and stop_on_error:
                result = RunResult(goal=goal, success=False, done=False, reason=action_result.message or "action verification failed", steps=history, final_snapshot=snapshot)
                self._write_trace(trace_path, result)
                return result
        result = RunResult(goal=goal, success=False, done=False, reason=f"max_steps ({max_steps}) exhausted", steps=history, final_snapshot=self.last_snapshot)
        self._write_trace(trace_path, result)
        return result

    def _write_trace(self, trace_path: str | None, result: RunResult) -> None:
        if not trace_path:
            return
        path = Path(trace_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def scripted_planner_from_file(path: str) -> ScriptedPlanner:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("steps", [])
    if not isinstance(raw, list):
        raise ValueError("plan file must be a JSON list or an object with a steps list")
    return ScriptedPlanner(raw)
