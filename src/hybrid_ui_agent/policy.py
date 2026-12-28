"""Deterministic safety boundary applied before any real action is executed."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import Action, Snapshot, UINode


class PolicyViolation(PermissionError):
    """Raised when a proposed action is outside the allowed surface."""


SEMANTIC_ACTIONS = frozenset({"invoke", "set_text", "focus", "wait"})
PIXEL_ACTIONS = frozenset({"click", "type_text", "key"})
STRUCTURAL_ROLES = frozenset(
    {"application", "frame", "window", "dialog", "filler", "panel", "root pane", "scroll pane", "viewport", "internal frame"}
)


@dataclass(frozen=True, slots=True)
class SafetyPolicy:
    """Default-deny policy.

    The default allows only AT-SPI semantic actions on non-sensitive, showing
    controls. Pixel/input fallback must be opted into explicitly.
    """

    allowed_actions: frozenset[str] = field(default_factory=lambda: SEMANTIC_ACTIONS)
    allowed_apps: frozenset[str] = frozenset()  # empty = any app name
    allow_pixel_input: bool = False
    allow_sensitive_controls: bool = False
    max_text_length: int = 2000
    require_hitbox_for_click: bool = True

    @classmethod
    def with_pixel_fallback(
        cls,
        *,
        allowed_apps: tuple[str, ...] = (),
        allow_sensitive_controls: bool = False,
        max_text_length: int = 2000,
    ) -> "SafetyPolicy":
        """Opt into coordinate/keyboard fallback for an explicitly scoped test."""
        return cls(
            allowed_actions=SEMANTIC_ACTIONS | PIXEL_ACTIONS,
            allowed_apps=frozenset(allowed_apps),
            allow_pixel_input=True,
            allow_sensitive_controls=allow_sensitive_controls,
            max_text_length=max_text_length,
        )

    def _check_app(self, app_name: str) -> None:
        if self.allowed_apps and app_name not in self.allowed_apps:
            raise PolicyViolation(f"app {app_name!r} is outside allowed_apps")

    def target_for_click(self, snapshot: Snapshot, x: int, y: int) -> UINode | None:
        """Return the smallest eligible showing node whose reported hitbox contains x,y."""
        candidates: list[UINode] = []
        for node in snapshot.nodes:
            if not node.showing or not node.enabled or node.bounds is None or not node.bounds.valid_hitbox:
                continue
            if node.role.casefold() in STRUCTURAL_ROLES:
                continue
            if node.redacted and not self.allow_sensitive_controls:
                continue
            if node.bounds.contains(x, y):
                candidates.append(node)
        if not candidates:
            return None
        return min(candidates, key=lambda n: n.bounds.width * n.bounds.height)  # type: ignore[union-attr]

    def validate(self, action: Action, snapshot: Snapshot | None) -> dict[str, Any]:
        """Raise PolicyViolation or return a small audit record."""
        if action.kind not in self.allowed_actions:
            if action.kind in PIXEL_ACTIONS:
                raise PolicyViolation(f"{action.kind} requires allow_pixel_input=True (disabled by default policy)")
            raise PolicyViolation(f"action {action.kind!r} is disabled by policy")
        if action.text is not None and len(action.text) > self.max_text_length:
            raise PolicyViolation("text payload exceeds max_text_length")
        if action.kind == "wait":
            return {"decision": "allow", "reason": "wait has no UI side effect"}
        if snapshot is None:
            raise PolicyViolation("a fresh snapshot is required before acting")
        if action.kind == "click":
            if not self.allow_pixel_input:
                raise PolicyViolation("coordinate click requires allow_pixel_input=True")
            if self.require_hitbox_for_click:
                target = self.target_for_click(snapshot, action.x or 0, action.y or 0)
                if target is None:
                    raise PolicyViolation("click point is not inside any trusted showing hitbox")
                self._check_app(target.app_name)
                return {
                    "decision": "allow",
                    "reason": "pixel fallback inside visible non-sensitive hitbox",
                    "target_id": target.id,
                    "target_role": target.role,
                    "target_name": target.name,
                    "target_pid": target.process_id,
                    "target_app": target.app_name,
                }
            return {"decision": "allow", "reason": "coordinate click explicitly enabled"}
        if action.kind in {"type_text", "key"}:
            if not self.allow_pixel_input:
                raise PolicyViolation(f"{action.kind} requires allow_pixel_input=True")
            return {"decision": "allow", "reason": "pixel/keyboard fallback explicitly enabled"}

        node = snapshot.get(action.target_id or "")
        if node is None:
            raise PolicyViolation(f"target {action.target_id!r} is not in the current snapshot")
        self._check_app(node.app_name)
        if not node.showing:
            raise PolicyViolation(f"target {node.id} is not showing")
        if not node.enabled:
            raise PolicyViolation(f"target {node.id} is disabled")
        if node.redacted and not self.allow_sensitive_controls:
            raise PolicyViolation(f"target {node.id} is a sensitive control; blocked by default")
        if action.kind == "invoke" and not node.actions:
            raise PolicyViolation(f"target {node.id} exposes no AT-SPI actions")
        if action.kind == "focus" and "focusable" not in node.states and "focused" not in node.states:
            raise PolicyViolation(f"target {node.id} does not report focusable/focused state")
        if action.kind == "set_text":
            if not node.editable:
                raise PolicyViolation(f"target {node.id} does not expose editable text")
            if node.redacted and not self.allow_sensitive_controls:
                raise PolicyViolation("sensitive text fields are blocked")
        return {
            "decision": "allow",
            "reason": "semantic action on current non-sensitive showing node",
            "target_id": node.id,
            "target_role": node.role,
            "target_name": node.name,
        }
