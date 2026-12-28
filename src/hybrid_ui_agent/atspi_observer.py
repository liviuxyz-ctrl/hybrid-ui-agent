"""Real AT-SPI2 accessibility observer for Linux X11 and Wayland applications.

AT-SPI is a D-Bus accessibility protocol and does not depend on X11; the same
observer can read GTK/Qt apps whether their windows are served by Xorg, XWayland
or a native Wayland compositor (coverage depends on the toolkit's bridge).
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from .models import Rect, Screenshot, Snapshot, UINode


class AtspiUnavailable(RuntimeError):
    """pyatspi or the AT-SPI bus is unavailable in this Python environment."""


class AtspiActionError(RuntimeError):
    """A semantic action could not be performed through the AT-SPI object."""


_STATE_INTEREST = (
    "active",
    "armed",
    "busy",
    "checked",
    "collapsed",
    "defunct",
    "editable",
    "enabled",
    "expandable",
    "expanded",
    "focusable",
    "focused",
    "has-tooltip",
    "horizontal",
    "iconified",
    "indeterminate",
    "invalid-entry",
    "modal",
    "multi-line",
    "multiselectable",
    "opaque",
    "pressed",
    "read-only",
    "required",
    "resizable",
    "selected",
    "sensitive",
    "showing",
    "single-line",
    "stale",
    "transient",
    "truncated",
    "vertical",
    "visible",
)


def _safe(obj: Any, attr: str, default: Any = None) -> Any:
    """Read a property or call a zero-argument getter, never swallowing our bug."""
    try:
        value = getattr(obj, attr)
        return value() if callable(value) else value
    except Exception:
        return default


def _child(acc: Any, index: int) -> Any:
    try:
        return acc.getChildAtIndex(index)
    except Exception:
        return None


class AtspiObserver:
    def __init__(self, *, max_nodes: int = 2500, max_value_chars: int = 512) -> None:
        self.max_nodes = max_nodes
        self.max_value_chars = max_value_chars
        self._native: dict[str, Any] = {}
        self._last_snapshot: Snapshot | None = None
        try:
            import pyatspi  # type: ignore
        except Exception as exc:  # pragma: no cover - environment-specific
            raise AtspiUnavailable(f"python3-pyatspi is not importable: {exc}") from exc
        self._pyatspi = pyatspi

    def list_apps(self) -> list[dict[str, Any]]:
        """List applications currently registered on the AT-SPI desktop."""
        desktop = self._pyatspi.Registry.getDesktop(0)
        apps: list[dict[str, Any]] = []
        try:
            count = int(_safe(desktop, "childCount", 0) or 0)
        except Exception:
            count = 0
        for i in range(count):
            app = _child(desktop, i)
            if app is None:
                continue
            try:
                pid = app.get_process_id()
            except Exception:
                pid = None
            apps.append(
                {
                    "name": str(_safe(app, "name", "") or ""),
                    "pid": int(pid) if pid not in (None, -1) else None,
                    "role": str(_safe(app, "getRoleName", "application")),
                }
            )
        return apps

    # ------------------------------------------------------------------ read
    def _states(self, accessible: Any) -> list[str]:
        py = self._pyatspi
        try:
            state_set = accessible.getState()
        except Exception:
            return []
        names: list[str] = []
        try:
            raw_states = state_set.getStates()
        except Exception:
            raw_states = []
        for raw in raw_states:
            try:
                name = py.stateToString(raw)
            except Exception:
                name = str(raw)
            if isinstance(name, str):
                name = name.lower().replace("_", "-")
                if name in _STATE_INTEREST or name not in names:
                    names.append(name)
        return names

    def _extents(self, accessible: Any) -> Rect | None:
        try:
            component = accessible.queryComponent()
            ext = component.getExtents(self._pyatspi.DESKTOP_COORDS)
            x, y, w, h = (int(v) for v in ext)
        except Exception:
            return None
        # Some containers expose zero/negative extents. They are not hitboxes.
        if w <= 0 or h <= 0 or x < -32000 or y < -32000:
            return None
        return Rect(x, y, w, h)

    def _inferred_label(self, accessible: Any) -> str:
        """Use AT-SPI LABELLED_BY when a form control has no native name."""
        try:
            relations = accessible.getRelationSet()
        except Exception:
            return ""
        wanted = self._pyatspi.RELATION_LABELLED_BY
        for relation in relations:
            try:
                if relation.getRelationType() != wanted:
                    continue
                count = int(relation.getNTargets())
                for i in range(count):
                    label = relation.getTarget(i)
                    text = str(getattr(label, "name", "") or "")
                    # GTK exposes mnemonic underscores and often a trailing colon.
                    text = text.replace("_", "").strip()
                    if text.endswith(":"):
                        text = text[:-1].rstrip()
                    if text:
                        return text[:1000]
            except Exception:
                continue
        return ""

    def _actions(self, accessible: Any) -> list[str]:
        try:
            action = accessible.queryAction()
            count = int(_safe(action, "nActions", 0) or 0)
            names: list[str] = []
            for i in range(count):
                try:
                    names.append(str(action.getName(i)))
                except Exception:
                    continue
            return names
        except Exception:
            return []

    def _value(self, accessible: Any, role: str, states: list[str]) -> tuple[str | None, bool, bool]:
        """Return (text or numeric value, editable, redacted)."""
        role_l = role.casefold()
        redacted = "password" in role_l or "secret" in role_l
        if redacted:
            return None, False, True
        editable = False
        value: str | None = None
        try:
            editable_text = accessible.queryEditableText()
            editable = editable_text is not None
        except Exception:
            pass
        try:
            text = accessible.queryText()
            count = int(_safe(text, "characterCount", 0) or 0)
            value = ""
            if count > 0:
                shown_chars = min(count, self.max_value_chars)
                value = str(text.getText(0, shown_chars))
        except Exception:
            pass
        if value is None:
            try:
                numeric = accessible.queryValue()
                numeric_value = float(_safe(numeric, "currentValue", "nan"))
                if numeric_value == numeric_value:  # not NaN
                    value = str(numeric_value)
            except Exception:
                pass
        return value, editable, False

    def snapshot(
        self,
        *,
        app_pid: int | None = None,
        app_name: str | None = None,
        include_hidden: bool = False,
        backend_label: str = "atspi",
        screenshot: Screenshot | None = None,
    ) -> Snapshot:
        py = self._pyatspi
        desktop = py.Registry.getDesktop(0)
        nodes: list[UINode] = []
        native: dict[str, Any] = {}
        warnings: list[str] = []
        truncated = False
        app_names: list[str] = []
        process_ids: list[int] = []
        focused_id: str | None = None
        active_window_id: str | None = None

        def add_node(acc: Any, parent: UINode | None, depth: int, current_app: str, current_pid: int | None) -> UINode | None:
            nonlocal truncated
            if len(nodes) >= self.max_nodes:
                truncated = True
                return None
            states = self._states(acc)
            if "defunct" in states or "stale" in states:
                return None
            try:
                role = str(acc.getRoleName())
            except Exception:
                role = "unknown"
            showing = "showing" in states or "visible" in states
            # Avoid recursing into known-hidden panels in big desktops, while
            # keeping application roots and their top-level windows for context.
            if depth >= 2 and not include_hidden and not showing:
                return None
            name = str(_safe(acc, "name", "") or "")
            desc = str(_safe(acc, "description", "") or "")
            name_source = "native"
            if not name:
                inferred = self._inferred_label(acc)
                if inferred:
                    name = inferred
                    name_source = "labelled_by"
            value, editable, redacted = self._value(acc, role, states)
            node = UINode(
                id=f"n{len(nodes):04d}",
                parent_id=parent.id if parent else None,
                role=role,
                name=name[:1000],
                description=desc[:1000],
                value=value,
                bounds=self._extents(acc),
                states=states,
                actions=self._actions(acc),
                depth=depth,
                app_name=current_app,
                process_id=current_pid,
                enabled=("enabled" in states or "sensitive" in states or not states),
                showing=showing,
                focused="focused" in states,
                editable=editable,
                redacted=redacted,
                truncated=(value is not None and len(value) >= self.max_value_chars),
                name_source=name_source,
            )
            nodes.append(node)
            native[node.id] = acc
            if parent is not None:
                parent.children.append(node.id)
            if node.focused and focused_id is None:
                nonlocal_vars["focused_id"] = node.id
            if active_window_id is None and "active" in states and depth <= 2:
                nonlocal_vars["active_window_id"] = node.id
            try:
                count = int(_safe(acc, "childCount", 0) or 0)
            except Exception:
                count = 0
            for idx in range(count):
                child = _child(acc, idx)
                if child is None:
                    continue
                add_node(child, node, depth + 1, current_app, current_pid)
                if truncated and len(nodes) >= self.max_nodes:
                    break
            return node

        # Python closures need mutable holders for these two first-match values.
        nonlocal_vars: dict[str, str | None] = {"focused_id": None, "active_window_id": None}
        try:
            app_count = int(_safe(desktop, "childCount", 0) or 0)
        except Exception as exc:
            raise AtspiUnavailable(f"cannot enumerate AT-SPI desktop: {exc}") from exc
        for ai in range(app_count):
            app = _child(desktop, ai)
            if app is None:
                continue
            name = str(_safe(app, "name", "") or "")
            try:
                pid = app.get_process_id()
            except Exception:
                pid = None
            try:
                pid = int(pid) if pid not in (None, -1) else None
            except Exception:
                pid = None
            if app_pid is not None and pid != app_pid:
                continue
            if app_name is not None and name.casefold() != app_name.casefold():
                continue
            app_names.append(name)
            if pid is not None:
                process_ids.append(pid)
            add_node(app, None, 0, name, pid)
            if truncated:
                break

        focused_id = nonlocal_vars["focused_id"]
        active_window_id = nonlocal_vars["active_window_id"]
        # If no window reports ACTIVE, a focused node's nearest top window is the
        # most useful deterministic fallback.
        if active_window_id is None and focused_id is not None:
            by_id = {n.id: n for n in nodes}
            cur = by_id.get(focused_id)
            while cur is not None and cur.depth > 1 and cur.parent_id is not None:
                cur = by_id.get(cur.parent_id)
            if cur is not None and cur.depth <= 2:
                active_window_id = cur.id
        if not app_names:
            warnings.append("no AT-SPI applications matched the requested filter")
        if truncated:
            warnings.append(f"node limit reached ({self.max_nodes})")
        label = backend_label.lower()
        if "wayland" in label:
            coordinate_space = "atspi_wayland_window_relative_unverified"
        elif "x11" in label:
            coordinate_space = "atspi_x11_screen_coords"
        else:
            coordinate_space = "atspi_unknown_coordinate_space"
        snapshot = Snapshot(
            id="snap-" + uuid.uuid4().hex[:12],
            captured_at_ms=int(time.time() * 1000),
            backend=backend_label,
            coordinate_space=coordinate_space,
            nodes=nodes,
            active_window_id=active_window_id,
            focused_node_id=focused_id,
            screenshot=screenshot,
            warnings=warnings,
            truncated=truncated,
            app_names=app_names,
            process_ids=process_ids,
            coverage="accessibility_tree" if nodes else "empty",
        )
        self._native = native
        self._last_snapshot = snapshot
        return snapshot

    # ------------------------------------------------------------- semantic
    def _native_for(self, node_id: str) -> Any:
        if self._last_snapshot is None or self._last_snapshot.get(node_id) is None:
            raise AtspiActionError(f"node {node_id!r} is not in the most recent snapshot")
        native = self._native.get(node_id)
        if native is None:
            raise AtspiActionError(f"native accessible for {node_id!r} is gone; refresh snapshot")
        return native

    def do_action(self, node_id: str, requested_action: str | None = None) -> tuple[bool, str]:
        acc = self._native_for(node_id)
        node = self._last_snapshot.get(node_id)  # type: ignore[union-attr]
        if node is None or not node.actions:
            raise AtspiActionError("target exposes no AT-SPI actions")
        action = acc.queryAction()
        names = [str(action.getName(i)) for i in range(int(action.nActions))]
        choice: int | None = None
        if requested_action:
            wanted = requested_action.casefold()
            choice = next((i for i, n in enumerate(names) if n.casefold() == wanted), None)
        else:
            preferred = ("press", "click", "activate", "toggle", "open", "invoke")
            choice = next((i for name in preferred for i, n in enumerate(names) if n.casefold() == name), None)
            if choice is None:
                choice = 0
        if choice is None:
            raise AtspiActionError(f"action {requested_action!r} not available; choices={names}")
        ok = bool(action.doAction(choice))
        return ok, names[choice]

    def set_text(self, node_id: str, text: str) -> bool:
        acc = self._native_for(node_id)
        try:
            editable = acc.queryEditableText()
            return bool(editable.setTextContents(text))
        except Exception as first_exc:
            try:
                text_iface = acc.queryText()
                if hasattr(text_iface, "setTextContents"):
                    return bool(text_iface.setTextContents(text))
            except Exception:
                pass
            raise AtspiActionError(f"editable-text action failed: {first_exc}") from first_exc

    def focus(self, node_id: str) -> bool:
        acc = self._native_for(node_id)
        try:
            return bool(acc.queryComponent().grabFocus())
        except Exception as exc:
            raise AtspiActionError(f"grabFocus failed: {exc}") from exc
