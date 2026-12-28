#!/usr/bin/env python3
"""Diagnose how to read text/name/role from GTK text widgets through the gi Atspi binding."""
import sys

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi


def walk(node, depth=0):
    yield node, depth
    for i in range(node.get_child_count() or 0):
        ch = node.get_child_at_index(i)
        if ch is not None:
            yield from walk(ch, depth + 1)


def main():
    match = sys.argv[1] if len(sys.argv) > 1 else "hybrid-probe"
    desktop = Atspi.get_desktop(0)
    app = None
    for i in range(desktop.get_child_count()):
        a = desktop.get_child_at_index(i)
        if a and match in (a.get_name() or ""):
            app = a
            break
    if app is None:
        print("app not found")
        sys.exit(2)
    for n, d in walk(app):
        if n.get_role_name() == "text":
            print("=== text node", repr(n.get_name()), "interfaces=", n.get_interfaces())
            for label, fn in [
                ("node.get_character_count()", lambda: n.get_character_count()),
                ("Atspi.Text.get_character_count(node)", lambda: Atspi.Text.get_character_count(n)),
                ("node.get_text(0,-1)", lambda: n.get_text(0, -1)),
                ("node.get_text(0,1000)", lambda: n.get_text(0, 1000)),
                ("Atspi.Text.get_text(node,0,-1)", lambda: Atspi.Text.get_text(n, 0, -1)),
                ("Atspi.Text.get_text(node,0,1000)", lambda: Atspi.Text.get_text(n, 0, 1000)),
                ("node.get_text_iface()", lambda: n.get_text_iface()),
                ("n.get_text_attributes()", lambda: (n.get_text_attributes() or [])[:4]),
                ("n.get_attributes()", lambda: n.get_attributes()),
            ]:
                try:
                    r = fn()
                    print("  %-42s -> %r" % (label, r))
                except Exception as exc:
                    print("  %-42s -> EXC %r" % (label, exc))
            break


if __name__ == "__main__":
    main()
