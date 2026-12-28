#!/usr/bin/env python3
"""Probe synthetic input against the running probe app: X11 (xdotool) vs native Wayland.

X11 steps: window lookup, activate/focus, mouse click on 'Run Action', click+type into
the entry, ctrl+a + retype, click the checkbox. Verified against the app's state JSON and
AT-SPI text, not just exit codes.

Wayland steps: show xdotool does NOT see the window; try xdotool type/click anyway (it
cannot reach a native Wayland surface), and try `wtype` (zwp_virtual_keyboard, if the
compositor supports it). All outcomes recorded.

Usage: probe_input.py --backend x11|wayland [--out evidence/input-x11.json]
"""
import argparse
import json
import os
import subprocess
import sys
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

RESEARCH_DIR = os.path.dirname(os.path.abspath(__file__))


def run(cmd, timeout=15, env=None):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return {"cmd": cmd, "rc": p.returncode, "out": p.stdout.strip()[-600:],
                "err": p.stderr.strip()[-600:], "sec": round(time.time() - t0, 2)}
    except Exception as exc:
        return {"cmd": cmd, "error": repr(exc), "sec": round(time.time() - t0, 2)}


def read_state(path):
    try:
        with open(path, encoding="utf-8") as fh:
            s = json.load(fh)
        return {k: s.get(k) for k in ("event", "clicks", "secondary_clicks", "checkbox", "switch_on",
                                      "entry_text", "entry_get_text", "textview_text", "status_label", "ts")}
    except Exception:
        return None


def walk(node, depth=0, max_depth=25):
    yield node, depth
    if depth >= max_depth:
        return
    for i in range(node.get_child_count() or 0):
        try:
            ch = node.get_child_at_index(i)
        except Exception:
            continue
        if ch is not None:
            yield from walk(ch, depth + 1, max_depth)


def text_of(node):
    try:
        n = Atspi.Text.get_character_count(node)
        if n < 0:
            return None
        return Atspi.Text.get_text(node, 0, n)
    except Exception:
        return None


def find_app(match):
    d = Atspi.get_desktop(0)
    for i in range(d.get_child_count()):
        a = d.get_child_at_index(i)
        if a is not None and match.lower() in (a.get_name() or "").lower():
            return a
    return None


class UI:
    def __init__(self, match):
        self.match = match
        self.app = find_app(match)
        if self.app is None:
            raise SystemExit("probe app %r not found in AT-SPI" % match)

    def node(self, role, name=None):
        for n, _d in walk(self.app):
            if n.get_role_name() == role and (name is None or n.get_name() == name):
                return n
        return None

    def center(self, role, name=None):
        n = self.node(role, name)
        if n is None:
            raise LookupError("no %s %r" % (role, name))
        e = n.get_extents(Atspi.CoordType.SCREEN)
        if isinstance(e, (tuple, list)):
            x, y, w, h = e
        else:
            x, y, w, h = e.x, e.y, e.width, e.height
        return int(x + w / 2), int(y + h / 2), (int(x), int(y), int(w), int(h))

    def entry_text(self):
        texts = [n for n, _d in walk(self.app) if n.get_role_name() == "text"]
        return text_of(texts[0]) if texts else None

    def status(self):
        for n, _d in walk(self.app):
            if n.get_role_name() == "label" and (n.get_name() or "").startswith("clicks="):
                return n.get_name()
        return None

    def focused(self):
        out = []
        for n, _d in walk(self.app):
            try:
                if n.get_state_set().contains(Atspi.StateType.FOCUSED):
                    out.append((n.get_role_name(), n.get_name()))
            except Exception:
                pass
        return out


def snapshot(ui, state_path):
    return {"state": read_state(state_path), "atspi_status": ui.status(), "atspi_entry_text": ui.entry_text(),
            "atspi_focused": ui.focused()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="x11", choices=["x11", "wayland"])
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    out = args.out or os.path.join(RESEARCH_DIR, "evidence", "input-%s.json" % args.backend)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    state_path = "/tmp/hybrid-probe/state-%s.json" % args.backend
    title = "Hybrid Probe " + args.backend.upper()
    match = "hybrid-probe-" + args.backend
    rep = {"backend": args.backend, "title": title, "state_path": state_path, "steps": []}
    ui = UI(match)
    rep["pid"] = ui.app.get_process_id()

    def step(name, **kw):
        kw["step"] = name
        rep["steps"].append(kw)
        print("STEP", json.dumps(kw, ensure_ascii=False)[:500])

    if args.backend == "x11":
        s = run(["xdotool", "search", "--name", "^%s$" % title])
        step("xdotool.search", result=s)
        ids = [ln.strip() for ln in s.get("out", "").splitlines() if ln.strip()]
        wid = None
        for cand in ids:
            g = run(["xdotool", "getwindowgeometry", "--shell", cand])
            parsed = {}
            for ln in g.get("out", "").splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    parsed[k] = v
            if parsed.get("WIDTH") == "560":
                wid = cand
                step("chosen window", id=cand, geometry=parsed)
                break
        if wid is None and ids:
            wid = ids[-1]
            step("chosen window (fallback)", id=wid)
        rep["window_id"] = wid
        rep["before"] = snapshot(ui, state_path)
        step("windowactivate", result=run(["xdotool", "windowactivate", "--sync", wid], timeout=8))
        step("windowfocus", result=run(["xdotool", "windowfocus", wid]))
        step("windowraise", result=run(["xdotool", "windowraise", wid]))
        step("getactivewindow", result=run(["xdotool", "getactivewindow", "getwindowname"]))
        step("getwindowfocus", result=run(["xdotool", "getwindowfocus", "getwindowname"]))
        time.sleep(0.4)

        # 1. mouse click on Run Action
        cx, cy, ext = ui.center("push button", "Run Action")
        step("click Run Action", coords=[cx, cy], extents=ext,
             result=run(["xdotool", "mousemove", "--sync", str(cx), str(cy), "click", "1"]))
        time.sleep(0.6)
        step("after click Run Action", **snapshot(ui, state_path))

        # 2. click entry, type
        ex, ey, eext = ui.center("text", None)
        # first text role is the entry
        step("click entry", coords=[ex, ey], extents=eext,
             result=run(["xdotool", "mousemove", "--sync", str(ex), str(ey), "click", "1"]))
        time.sleep(0.4)
        step("type into entry", result=run(["xdotool", "type", "--delay", "25", "typed via xdotool"]))
        time.sleep(0.6)
        step("after type", **snapshot(ui, state_path))

        # 3. ctrl+a then replace
        step("key ctrl+a", result=run(["xdotool", "key", "--clearmodifiers", "ctrl+a"]))
        time.sleep(0.2)
        step("type replacement", result=run(["xdotool", "type", "--delay", "25", "replaced via xdotool"]))
        time.sleep(0.6)
        step("after ctrl+a type", **snapshot(ui, state_path))

        # 4. click checkbox
        bx, by, bext = ui.center("check box", "Enable feature")
        step("click checkbox", coords=[bx, by], extents=bext,
             result=run(["xdotool", "mousemove", "--sync", str(bx), str(by), "click", "1"]))
        time.sleep(0.6)
        step("after click checkbox", **snapshot(ui, state_path))

    else:
        # Wayland
        rep["before"] = snapshot(ui, state_path)
        step("xdotool.search (expect none: native Wayland window is not an X window)",
             result=run(["xdotool", "search", "--name", "^%s$" % title]))
        step("xdotool.search broad", result=run(["xdotool", "search", "--name", "Hybrid Probe"]))
        step("getactivewindow", result=run(["xdotool", "getactivewindow", "getwindowname"]))
        step("getwindowfocus", result=run(["xdotool", "getwindowfocus", "getwindowname"]))

        # xdotool type while the Wayland app has keyboard focus (entry is focused per AT-SPI)
        step("xdotool type (expect no effect on Wayland surface)",
             result=run(["xdotool", "type", "--delay", "25", "xdo-wayland"]))
        time.sleep(0.6)
        step("after xdotool type", **snapshot(ui, state_path))

        # wtype: virtual-keyboard protocol
        step("wtype", result=run(["wtype", "wtype-wayland"]))
        time.sleep(0.6)
        step("after wtype", **snapshot(ui, state_path))

        # xdotool click at the Wayland window's on-screen position (taken from the
        # Windows host enumeration: 149,488) + entry center => 507,607. If XTEST only
        # drives Xwayland, this cannot reach the native Wayland surface.
        step("xdotool click at Wayland window desktop coords",
             result=run(["xdotool", "mousemove", "--sync", "507", "607", "click", "1"]))
        time.sleep(0.4)
        step("xdotool type after click", result=run(["xdotool", "type", "--delay", "25", "xdo-wayland-2"]))
        time.sleep(0.6)
        step("after xdotool click+type", **snapshot(ui, state_path))

        # Try wtype after xdotool's click; entry may or may not still be focused.
        step("wtype again", result=run(["wtype", "-k", "End"]))
        time.sleep(0.3)
        step("wtype text after click", result=run(["wtype", "wtype2"]))
        time.sleep(0.6)
        step("after wtype again", **snapshot(ui, state_path))

    rep["after"] = snapshot(ui, state_path)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(rep, fh, indent=1, ensure_ascii=False)
    print("WROTE", out)
    print("FINAL", json.dumps(rep["after"], ensure_ascii=False)[:500])


if __name__ == "__main__":
    main()
