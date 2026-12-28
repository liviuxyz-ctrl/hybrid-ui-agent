"""Small, dependency-free data model shared by observers, planners and actions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Rect:
    """Axis-aligned rectangle in the observer's reported screen coordinates."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    @property
    def valid_hitbox(self) -> bool:
        return self.width > 0 and self.height > 0

    def contains(self, x: int, y: int) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "w": self.width, "h": self.height}

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "Rect | None":
        if not value:
            return None
        return cls(int(value["x"]), int(value["y"]), int(value["w"]), int(value["h"]))


@dataclass(slots=True)
class UINode:
    """One normalized accessibility node from a single snapshot."""

    id: str
    parent_id: str | None
    role: str
    name: str = ""
    description: str = ""
    value: str | None = None
    bounds: Rect | None = None
    states: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    depth: int = 0
    app_name: str = ""
    process_id: int | None = None
    enabled: bool = True
    showing: bool = False
    focused: bool = False
    editable: bool = False
    redacted: bool = False
    truncated: bool = False
    name_source: str = "native"

    @property
    def hitbox_center(self) -> tuple[int, int] | None:
        if self.bounds is None or not self.bounds.valid_hitbox:
            return None
        return self.bounds.center

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "parent_id": self.parent_id,
            "role": self.role,
            "name": self.name,
            "description": self.description,
            "value": self.value,
            "bounds": self.bounds.to_dict() if self.bounds else None,
            "states": list(self.states),
            "actions": list(self.actions),
            "children": list(self.children),
            "depth": self.depth,
            "app": self.app_name,
            "pid": self.process_id,
            "enabled": self.enabled,
            "showing": self.showing,
            "focused": self.focused,
            "editable": self.editable,
            "redacted": self.redacted,
            "truncated": self.truncated,
            "name_source": self.name_source,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "UINode":
        return cls(
            id=value["id"],
            parent_id=value.get("parent_id"),
            role=value["role"],
            name=value.get("name", ""),
            description=value.get("description", ""),
            value=value.get("value"),
            bounds=Rect.from_dict(value.get("bounds")),
            states=list(value.get("states", [])),
            actions=list(value.get("actions", [])),
            children=list(value.get("children", [])),
            depth=int(value.get("depth", 0)),
            app_name=value.get("app", ""),
            process_id=value.get("pid"),
            enabled=bool(value.get("enabled", True)),
            showing=bool(value.get("showing", False)),
            focused=bool(value.get("focused", False)),
            editable=bool(value.get("editable", False)),
            redacted=bool(value.get("redacted", False)),
            truncated=bool(value.get("truncated", False)),
            name_source=value.get("name_source", "native"),
        )


@dataclass(slots=True)
class Screenshot:
    """Metadata for a screenshot saved outside the JSON snapshot."""

    id: str
    path: str
    width: int
    height: int
    sha256: str
    format: str = "png"
    source: str = ""
    is_primary: bool = False
    # Screen-space origin of the top-left pixel, when the capture mechanism
    # reports it. Lets a vision planner crop/map AT-SPI hitboxes into the image.
    origin_x: int | None = None
    origin_y: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "path": self.path,
            "width": self.width,
            "height": self.height,
            "sha256": self.sha256,
            "format": self.format,
            "source": self.source,
            "is_primary": self.is_primary,
            "origin_x": self.origin_x,
            "origin_y": self.origin_y,
        }


@dataclass(slots=True)
class Snapshot:
    """Immutable-in-use view of the UI at one point in time."""

    id: str
    captured_at_ms: int
    backend: str
    coordinate_space: str
    nodes: list[UINode] = field(default_factory=list)
    active_window_id: str | None = None
    focused_node_id: str | None = None
    screen: Rect | None = None
    screenshot: Screenshot | None = None
    warnings: list[str] = field(default_factory=list)
    truncated: bool = False
    app_names: list[str] = field(default_factory=list)
    process_ids: list[int] = field(default_factory=list)
    coverage: str = "accessibility_only"

    def get(self, node_id: str) -> UINode | None:
        return next((node for node in self.nodes if node.id == node_id), None)

    def find(
        self,
        *,
        name: str | None = None,
        role: str | None = None,
        containing: str | None = None,
        showing_only: bool = True,
        limit: int | None = None,
    ) -> list[UINode]:
        """Small deterministic lookup used by scripted plans and tests."""
        # Menu items and some native apps pad accessible names with trailing
        # whitespace; exact matching should ignore that layout padding.
        name_l = name.strip().casefold() if name is not None else None
        contains_l = containing.casefold() if containing is not None else None
        role_l = role.casefold() if role is not None else None
        out: list[UINode] = []
        for node in self.nodes:
            if showing_only and not node.showing:
                continue
            if role_l is not None and role_l not in node.role.casefold():
                continue
            if name_l is not None and node.name.strip().casefold() != name_l:
                continue
            if contains_l is not None and contains_l not in node.name.casefold():
                continue
            out.append(node)
            if limit is not None and len(out) >= limit:
                break
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "ui.snapshot",
            "version": 1,
            "id": self.id,
            "captured_at_ms": self.captured_at_ms,
            "backend": self.backend,
            "coordinate_space": self.coordinate_space,
            "coverage": self.coverage,
            "screen": self.screen.to_dict() if self.screen else None,
            "active_window_id": self.active_window_id,
            "focused_node_id": self.focused_node_id,
            "app_names": list(self.app_names),
            "process_ids": list(self.process_ids),
            "nodes": [node.to_dict() for node in self.nodes],
            "screenshot": self.screenshot.to_dict() if self.screenshot else None,
            "warnings": list(self.warnings),
            "truncated": self.truncated,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Snapshot":
        return cls(
            id=value["id"],
            captured_at_ms=int(value["captured_at_ms"]),
            backend=value["backend"],
            coordinate_space=value["coordinate_space"],
            nodes=[UINode.from_dict(node) for node in value.get("nodes", [])],
            active_window_id=value.get("active_window_id"),
            focused_node_id=value.get("focused_node_id"),
            screen=Rect.from_dict(value.get("screen")),
            screenshot=Screenshot(**value["screenshot"]) if value.get("screenshot") else None,
            warnings=list(value.get("warnings", [])),
            truncated=bool(value.get("truncated", False)),
            app_names=list(value.get("app_names", [])),
            process_ids=list(value.get("process_ids", [])),
            coverage=value.get("coverage", "accessibility_only"),
        )


ACTION_KINDS = frozenset({"invoke", "set_text", "click", "type_text", "key", "focus", "wait"})


@dataclass(frozen=True, slots=True)
class Action:
    kind: str
    target_id: str | None = None
    text: str | None = None
    x: int | None = None
    y: int | None = None
    button: str = "left"
    keys: str | None = None
    ms: int = 0
    native_action: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ACTION_KINDS:
            raise ValueError(f"unsupported action kind: {self.kind!r}")
        if self.kind in {"invoke", "set_text", "focus"} and not self.target_id:
            raise ValueError(f"{self.kind} requires target_id")
        if self.kind == "set_text" and self.text is None:
            raise ValueError("set_text requires text")
        if self.kind == "click" and (self.x is None or self.y is None):
            raise ValueError("click requires x and y")
        if self.kind == "type_text" and self.text is None:
            raise ValueError("type_text requires text")
        if self.kind == "key" and not self.keys:
            raise ValueError("key requires keys")

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Action":
        return cls(**{key: value[key] for key in cls.__dataclass_fields__ if key in value})

    def to_dict(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in self.__dataclass_fields__ if getattr(self, key) is not None}


@dataclass(slots=True)
class ActionResult:
    ok: bool
    executed: bool
    action: Action
    message: str
    verification: dict[str, Any] = field(default_factory=dict)
    snapshot: Snapshot | None = None

    def to_dict(self, include_snapshot: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": self.ok,
            "executed": self.executed,
            "action": self.action.to_dict(),
            "message": self.message,
            "verification": dict(self.verification),
        }
        if include_snapshot and self.snapshot is not None:
            result["snapshot"] = self.snapshot.to_dict()
        return result
