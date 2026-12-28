#!/usr/bin/env python3
"""Dump the AT-SPI tree for OUR probe app only (filtered by pid / app-name substring).

Usage:
  python3 probe_atspi_dump.py [--match hybrid-probe] [--pid 1234] [--out tree.json] [--max-depth 20]

Read-only: only lists applications and walks the matched application's subtree.
"""
import argparse
import json
import sys

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402


def enum_nick(value):
    try:
        return value.value_nick
    except Exception:
        try:
            return Atspi.StateType(value).value_nick
        except Exception:
            return str(value)


def get_states(node):
    """Return sorted state nicknames. Tries StateSet.get_states(), falls back to contains()."""
    out = set()
    try:
        ss = node.get_state_set()
    except Exception:
        return []
    try:
        vals = ss.get_states()
        for v in vals or []:
            out.add(enum_nick(v))
    except Exception:
        pass
    if not out:
        # Some bindings return nothing from get_states(); probe every StateType.
        for name in dir(Atspi.StateType):
            if name.startswith("_"):
                continue
            val = getattr(Atspi.StateType, name)
            if not isinstance(val, Atspi.StateType):
                continue
            try:
                if ss.contains(val):
                    out.add(val.value_nick)
            except Exception:
                pass
    # Fallback to the old per-state helper when available.
    if not out:
        try:
            for name in dir(Atspi.StateType):
                if name.startswith("_"):
                    continue
                val = getattr(Atspi.StateType, name)
                if isinstance(val, Atspi.StateType) and Atspi.Accessible.get_state_set(node).contains(val):
                    out.add(val.value_nick)
        except Exception:
            pass
    return sorted(out)


def extents(node):
    try:
        e = node.get_extents(Atspi.CoordType.SCREEN)
        if e is None:
            return None
        if isinstance(e, (tuple, list)):
            return {"x": int(e[0]), "y": int(e[1]), "w": int(e[2]), "h": int(e[3])}
        return {"x": int(e.x), "y": int(e.y), "w": int(e.width), "h": int(e.height)}
    except Exception as exc:
        return {"error": repr(exc)}


def get_text(node):
    # NB: on gi.Atk, node.get_text is the *deprecated Accessible.get_text attribute
    # getter*, not Text.get_text(text, start, end). Use the static interface call.
    try:
        n = Atspi.Text.get_character_count(node)
        if n < 0:
            return None
        return Atspi.Text.get_text(node, 0, n)
    except Exception:
        return None


def get_value(node):
    try:
        return node.get_current_value()
    except Exception:
        return None


def actions(node):
    out = []
    try:
        n = node.get_n_actions()
    except Exception:
        return out
    for i in range(n or 0):
        try:
            name = node.get_action_name(i)
        except Exception:
            name = None
        try:
            desc = node.get_action_description(i)
        except Exception:
            desc = None
        out.append({"index": i, "name": name, "description": desc})
    return out


def describe(node, depth, max_depth, counter):
    counter[0] += 1
    info = {
        "role": node.get_role_name(),
        "name": node.get_name(),
        "description": node.get_description(),
    }
    ident = node.get_accessible_id()
    if ident:
        info["id"] = ident
    info["states"] = get_states(node)
    info["extents"] = extents(node)
    try:
        info["interfaces"] = list(node.get_interfaces())
    except Exception:
        info["interfaces"] = []
    # Only ask for actions on nodes that advertise the Action interface; calling
    # GetActions on others makes the GTK atk-bridge print CRITICAL warnings.
    acts = actions(node) if "Action" in info["interfaces"] else []
    if acts:
        info["actions"] = acts
    if "Text" in info["interfaces"]:
        t = get_text(node)
        if t is not None and t != "":
            info["text"] = t
            try:
                info["text_length"] = Atspi.Text.get_character_count(node)
            except Exception:
                pass
    if "Value" in info["interfaces"]:
        v = get_value(node)
        if v is not None:
            info["value"] = v
    if depth < max_depth:
        children = []
        try:
            count = node.get_child_count()
        except Exception:
            count = 0
        for i in range(count or 0):
            try:
                child = node.get_child_at_index(i)
            except Exception as exc:
                children.append({"error": repr(exc)})
                continue
            if child is None:
                continue
            children.append(describe(child, depth + 1, max_depth, counter))
        if children:
            info["children"] = children
    return info


def app_pid(app):
    try:
        return app.get_process_id()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--match", default="hybrid-probe")
    ap.add_argument("--pid", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--max-depth", type=int, default=20)
    ap.add_argument("--list-apps", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    desktop = Atspi.get_desktop(0)
    n_apps = desktop.get_child_count()
    apps = []
    for i in range(n_apps):
        try:
            apps.append(desktop.get_child_at_index(i))
        except Exception:
            pass
    if args.list_apps:
        for a in apps:
            print("APP name=%r pid=%r role=%r children=%s" % (
                a.get_name(), app_pid(a), a.get_role_name(), a.get_child_count()))

    selected = []
    for a in apps:
        name = (a.get_name() or "")
        pid = app_pid(a)
        if args.pid is not None and pid == args.pid:
            selected.append(a)
        elif args.pid is None and args.match.lower() in name.lower():
            selected.append(a)

    if not selected:
        print("NO MATCHING APP (match=%r pid=%r); apps seen: %s" % (
            args.match, args.pid, [(a.get_name(), app_pid(a)) for a in apps]))
        sys.exit(2)

    result = {"queried_at": __import__("time").time(), "desktop_apps": [
        {"name": a.get_name(), "pid": app_pid(a)} for a in apps], "apps": []}
    counter = [0]
    for app in selected:
        tree = describe(app, 0, args.max_depth, counter)
        result["apps"].append(tree)
    result["node_count"] = counter[0]
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1, ensure_ascii=False)
    if not args.quiet:
        def show(node, indent=0):
            pad = "  " * indent
            ext = node.get("extents") or {}
            ext_s = ("@%s,%s %sx%s" % (ext.get("x"), ext.get("y"), ext.get("w"), ext.get("h"))
                     if "x" in ext else "@?")
            flags = ",".join(s for s in node.get("states", [])
                             if s in ("showing", "visible", "enabled", "checked", "focused", "focusable",
                                      "editable", "sensitive", "selected", "active", "pressed", "expandable"))
            acts = "/".join(a["name"] or "?" for a in node.get("actions", []))
            extra = ""
            if "text" in node:
                extra += " text=%r" % node["text"]
            if "value" in node:
                extra += " value=%r" % node["value"]
            print("%s[%s] name=%r %s {%s}%s%s%s" % (
                pad, node["role"], node["name"], ext_s, flags,
                (" actions=" + acts) if acts else "", extra,
                (" id=" + node["id"]) if node.get("id") else ""))
            for ch in node.get("children", []):
                if "role" in ch:
                    show(ch, indent + 1)
        for tree in result["apps"]:
            show(tree)
        print("node_count=%d apps_selected=%d" % (counter[0], len(selected)))


if __name__ == "__main__":
    main()
