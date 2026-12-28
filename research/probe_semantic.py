#!/usr/bin/env python3
"""Exercise semantic AT-SPI actions on the probe app and verify real state changes.

For a running probe_app.py (X11 or Wayland), performs and records:
  * push button  -> Action.do_action(0)
  * check box    -> Action.do_action(0) (click)
  * toggle switch-> Action.do_action(0) (toggle)
  * Gtk.Entry    -> EditableText.set_text_contents()
  * Gtk.TextView -> EditableText.set_text_contents()
  * Component.grab_focus on the entry
After each step it reads the app's own JSON state file (widget signals) and re-reads the
AT-SPI tree, so success is confirmed by the widget, not just by the AT-SPI return value.

Usage:
  probe_semantic.py --backend x11 --out evidence/semantic-x11.json
  probe_semantic.py --pid 1234 --state /tmp/hybrid-probe/state-x11.json --out ...
"""
import argparse
import json
import os
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

RESEARCH_DIR = os.path.dirname(os.path.abspath(__file__))


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def state_norm(path):
    s = read_json(path)
    if not s:
        return None
    return {k: s.get(k) for k in ("event", "clicks", "secondary_clicks", "checkbox", "switch_on",
                                  "entry_text", "entry_get_text", "textview_text", "status_label", "ts")}


def walk(node, depth=0, max_depth=25):
    yield node, depth
    if depth >= max_depth:
        return
    try:
        n = node.get_child_count()
    except Exception:
        return
    for i in range(n or 0):
        try:
            ch = node.get_child_at_index(i)
        except Exception:
            continue
        if ch is not None:
            yield from walk(ch, depth + 1, max_depth)


def text_of(node):
    # Use the static Text interface calls: node.get_text is the wrong (attribute) overload.
    try:
        n = Atspi.Text.get_character_count(node)
        if n < 0:
            return None
        return Atspi.Text.get_text(node, 0, n)
    except Exception:
        return None


def find_app(match=None, pid=None):
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        a = desktop.get_child_at_index(i)
        if a is None:
            continue
        try:
            apid = a.get_process_id()
        except Exception:
            apid = None
        if (pid is not None and apid == pid) or (pid is None and match and match.lower() in (a.get_name() or "").lower()):
            return a
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--match", default="hybrid-probe")
    ap.add_argument("--pid", type=int, default=None)
    ap.add_argument("--state", default=None, help="probe_app state JSON path")
    ap.add_argument("--backend", default=None, help="x11|wayland (used for defaults/report)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-wait-visible", action="store_true")
    args = ap.parse_args()

    backend = args.backend or "x11"
    state_path = args.state or ("/tmp/hybrid-probe/state-%s.json" % backend)
    out_path = args.out or os.path.join(RESEARCH_DIR, "evidence", "semantic-%s.json" % backend)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    app = find_app(args.match, args.pid)
    if app is None:
        print("APP NOT FOUND")
        raise SystemExit(2)

    report = {
        "backend": backend,
        "app_name": app.get_name(),
        "app_pid": app.get_process_id(),
        "state_path": state_path,
        "steps": [],
    }

    # Give the window a moment to be mapped and painted.
    time.sleep(0.6)
    nodes = list(walk(app))

    def pick(pred, what):
        for node, _d in nodes:
            try:
                if pred(node):
                    return node
            except Exception:
                continue
        raise LookupError("could not find %s" % what)

    def rec(name, node, act, **extra):
        step = {"step": name, "role": node.get_role_name(), "name": node.get_name(), "action": act,
                "ts": time.time(), **extra}
        report["steps"].append(step)
        print("STEP", json.dumps(step, ensure_ascii=False)[:400])

    def refresh():
        return list(walk(app))

    def after(step_name, node, act, before_state):
        time.sleep(0.5)
        st = state_norm(state_path)
        # Re-read via AT-SPI too.
        fresh = list(walk(app))
        current = {}
        for n, _d in fresh:
            tm = None
            try:
                rn = n.get_role_name()
            except Exception:
                rn = None
            if rn == "label" and (n.get_name() or "").startswith("clicks="):
                current["status_label"] = n.get_name()
            if rn in ("text",):
                current.setdefault("texts", []).append(text_of(n))
            if rn == "check box":
                try:
                    current["checkbox_checked"] = n.get_state_set().contains(Atspi.StateType.CHECKED)
                except Exception:
                    pass
            if rn == "toggle button":
                try:
                    current["switch_checked"] = n.get_state_set().contains(Atspi.StateType.CHECKED)
                except Exception:
                    pass
        rec(step_name, node, act, before=before_state, after_state=st, after_atspi=current)

    # --- 1. push button: do_action(0) -------------------------------------
    btn = pick(lambda n: n.get_role_name() == "push button" and n.get_name() == "Run Action", "Run Action button")
    before = state_norm(state_path)
    ret = None
    err = None
    try:
        ret = Atspi.Action.do_action(btn, 0)
    except Exception as exc:
        err = repr(exc)
    after("button.do_action(0)", btn, {"return": ret, "error": err}, before)

    # --- 2. check box: do_action(0) ---------------------------------------
    chk = pick(lambda n: n.get_role_name() == "check box" and n.get_name() == "Enable feature", "Enable feature checkbox")
    before = state_norm(state_path)
    ret = err = None
    try:
        ret = Atspi.Action.do_action(chk, 0)
    except Exception as exc:
        err = repr(exc)
    after("checkbox.do_action(0)", chk, {"return": ret, "error": err}, before)

    # --- 3. toggle switch: do_action(0) -----------------------------------
    sw = pick(lambda n: n.get_role_name() == "toggle button", "Dark mode switch")
    before = state_norm(state_path)
    ret = err = None
    try:
        ret = Atspi.Action.do_action(sw, 0)
    except Exception as exc:
        err = repr(exc)
    after("switch.do_action(0)", sw, {"return": ret, "error": err}, before)

    # --- 4. entry: EditableText.set_text_contents -------------------------
    texts = [n for n, _d in nodes if n.get_role_name() == "text"]
    if len(texts) < 2:
        raise SystemExit("expected 2 text widgets, found %d" % len(texts))
    entry, textview = texts[0], texts[1]
    before = state_norm(state_path)
    entry_before = text_of(entry)
    ret = err = None
    try:
        ret = Atspi.EditableText.set_text_contents(entry, "set-by-atspi")
    except Exception as exc:
        err = repr(exc)
    time.sleep(0.4)
    entry_after = text_of(entry)
    fresh = list(walk(app))
    st_now = state_norm(state_path)
    rec("entry.EditableText.set_text_contents", entry, {"return": ret, "error": err,
         "text_before": entry_before, "text_after": entry_after, "state_after": st_now},
        before=before)

    # --- 5. text view: EditableText.set_text_contents ---------------------
    tv_before = text_of(textview)
    ret = err = None
    try:
        ret = Atspi.EditableText.set_text_contents(textview, "replaced via AT-SPI")
    except Exception as exc:
        err = repr(exc)
    time.sleep(0.4)
    tv_after = text_of(textview)
    rec("textview.EditableText.set_text_contents", textview, {"return": ret, "error": err,
         "text_before": tv_before, "text_after": tv_after, "state_after": state_norm(state_path)})

    # --- 6. keyboard-ish text insertion: insert_text into entry -----------
    # Put caret at end then insert; verifies insert_text path too.
    ret = err = None
    try:
        Atspi.Text.set_caret_offset(entry, Atspi.Text.get_character_count(entry))
        ret = Atspi.EditableText.insert_text(entry, Atspi.Text.get_character_count(entry), " +insert", 8)
    except Exception as exc:
        err = repr(exc)
    time.sleep(0.4)
    rec("entry.EditableText.insert_text", entry, {"return": ret, "error": err,
         "text_after": text_of(entry), "state_after": state_norm(state_path)})

    # --- 7. grab_focus on entry -------------------------------------------
    ret = err = None
    try:
        ret = Atspi.Component.grab_focus(entry)
    except Exception as exc:
        err = repr(exc)
    time.sleep(0.3)
    focus_states = []
    try:
        focus_states = [n for n, _d in walk(app) if n.get_state_set().contains(Atspi.StateType.FOCUSED)]
    except Exception:
        pass
    rec("entry.Component.grab_focus", entry, {"return": ret, "error": err,
         "focused_roles": [n.get_role_name() for n in focus_states]})

    report["final_state"] = state_norm(state_path)
    report["final_texts"] = [text_of(n) for n, _d in walk(app) if n.get_role_name() == "text"]
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, ensure_ascii=False)
    print("WROTE", out_path)
    print("FINAL_STATE", json.dumps(report["final_state"], ensure_ascii=False))


if __name__ == "__main__":
    main()
