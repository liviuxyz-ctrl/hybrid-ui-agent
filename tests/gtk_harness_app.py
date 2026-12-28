#!/usr/bin/env python3
"""Tiny real GTK3 application used for end-to-end agent tests.

Widget mutations are mirrored to a JSON state file so tests can verify that an
AT-SPI action had a real effect, not merely that a method returned True.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", default="Hybrid Agent Test")
    parser.add_argument("--prgname", default=None)
    parser.add_argument("--state", default=os.environ.get("TEST_STATE", "/tmp/hybrid-agent-test/state.json"))
    parser.add_argument("--ready", default=os.environ.get("TEST_READY", "/tmp/hybrid-agent-test/ready.json"))
    args = parser.parse_args()
    if args.prgname:
        GLib.set_prgname(args.prgname)
    os.makedirs(os.path.dirname(args.state), exist_ok=True)
    os.makedirs(os.path.dirname(args.ready), exist_ok=True)

    class Harness(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(title=args.title)
            self.set_default_size(480, 340)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.set_border_width(14)
            self.clicks = 0
            self.name_value = "Ada"
            self.enabled = False

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            self.add(box)
            heading = Gtk.Label()
            heading.set_markup("<b>Hybrid Agent Test Harness</b>")
            heading.set_xalign(0.0)
            box.pack_start(heading, False, False, 0)

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            name_label = Gtk.Label(label="Your _name:")
            self.entry = Gtk.Entry()
            self.entry.set_name("agent-name-entry")
            self.entry.set_text(self.name_value)
            self.entry.set_hexpand(True)
            name_label.set_mnemonic_widget(self.entry)
            self.entry.connect("changed", self.on_entry_changed)
            row.pack_start(name_label, False, False, 0)
            row.pack_start(self.entry, True, True, 0)
            box.pack_start(row, False, False, 0)

            self.check = Gtk.CheckButton(label="Enable feature")
            self.check.set_name("agent-enable-check")
            self.check.connect("toggled", self.on_check_toggled)
            box.pack_start(self.check, False, False, 0)

            self.status = Gtk.Label(label="Status: idle")
            self.status.set_name("agent-status")
            self.status.set_xalign(0.0)
            box.pack_start(self.status, False, False, 0)

            buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.press = Gtk.Button(label="Press me")
            self.press.set_name("agent-press-button")
            self.press.connect("clicked", self.on_press)
            self.quit = Gtk.Button(label="Quit")
            self.quit.set_name("agent-quit-button")
            self.quit.connect("clicked", lambda *_: self.close())
            buttons.pack_start(self.press, False, False, 0)
            buttons.pack_end(self.quit, False, False, 0)
            box.pack_start(buttons, False, False, 0)

            self.connect("destroy", lambda *_: Gtk.main_quit())
            self.show_all()
            GLib.idle_add(self.mark_ready)

        def state_dict(self, event: str) -> dict:
            return {
                "event": event,
                "time": time.time(),
                "pid": os.getpid(),
                "backend": os.environ.get("GDK_BACKEND", "auto"),
                "title": args.title,
                "clicks": self.clicks,
                "name": self.entry.get_text(),
                "enabled": bool(self.check.get_active()),
                "status": self.status.get_text(),
            }

        def write_state(self, event: str) -> None:
            state = self.state_dict(event)
            tmp = args.state + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False)
            os.replace(tmp, args.state)

        def mark_ready(self) -> bool:
            self.write_state("ready")
            with open(args.ready, "w", encoding="utf-8") as fh:
                json.dump(self.state_dict("ready"), fh)
            return False

        def on_entry_changed(self, *_):
            self.write_state("entry-changed")

        def on_check_toggled(self, *_):
            self.write_state("check-toggled")

        def on_press(self, *_):
            self.clicks += 1
            self.status.set_text(f"Status: pressed {self.clicks}")
            self.write_state("pressed")

    window = Harness()
    # Basic X11/Wayland backend diagnostics for test logs only.
    _ = Gdk.Display.get_default()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
