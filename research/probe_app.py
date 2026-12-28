#!/usr/bin/env python3
"""Small real GTK3 app used to probe AT-SPI / X11 / Wayland in WSLg.

Run under either backend:
    GDK_BACKEND=x11   GTK_MODULES=atk-bridge python3 probe_app.py --title "Hybrid Probe X11"
    GDK_BACKEND=wayland GTK_MODULES=atk-bridge python3 probe_app.py --title "Hybrid Probe Wayland"

Every mutation of a widget is mirrored to a JSON state file (PROBE_STATE, default
/tmp/hybrid-probe/state.json) and printed to stdout as a line starting with EVENT.
That file is ground truth for verifying semantic AT-SPI actions and synthetic input.
"""
import argparse
import json
import os
import signal
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

STATE_PATH = os.environ.get("PROBE_STATE", "/tmp/hybrid-probe/state.json")
READY_PATH = os.environ.get("PROBE_READY", "/tmp/hybrid-probe/ready.json")


def log_state(event, **kw):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    state = dict(
        event=event,
        ts=time.time(),
        pid=os.getpid(),
        backend=os.environ.get("GDK_BACKEND", "auto"),
        **kw,
    )
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False)
    os.replace(tmp, STATE_PATH)
    print("EVENT " + json.dumps({k: v for k, v in state.items() if k != "ts"}), flush=True)


class ProbeWindow(Gtk.Window):
    def __init__(self, title, backend_label):
        super().__init__(title=title)
        self.set_default_size(560, 420)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_border_width(14)
        self.backend_label = backend_label
        self.clicks = 0
        self.secondary_clicks = 0
        self.entry_text = "initial"
        self.checkbox = False
        self.switch_on = False
        self.textview_text = "line one\nline two"

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(box)

        heading = Gtk.Label(label="Hybrid UI Probe — %s" % backend_label)
        heading.set_name("probe-heading")
        heading.set_xalign(0.0)
        heading.set_markup("<b>Hybrid UI Probe — %s</b>" % backend_label)
        box.pack_start(heading, False, False, 0)

        # Entry + its visible label
        entry_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        entry_label = Gtk.Label(label="Probe _entry:")
        self.entry = Gtk.Entry()
        self.entry.set_name("probe-entry")
        self.entry.set_text("initial")
        self.entry.set_placeholder_text("type here")
        self.entry.set_hexpand(True)
        entry_label.set_mnemonic_widget(self.entry)
        self.entry.connect("changed", self.on_entry_changed)
        entry_row.pack_start(entry_label, False, False, 0)
        entry_row.pack_start(self.entry, True, True, 0)
        box.pack_start(entry_row, False, False, 0)

        # Multi-line text view
        self.textview = Gtk.TextView()
        self.textview.set_name("probe-textview")
        self.textview.set_size_request(-1, 70)
        self.textview.get_buffer().set_text("line one\nline two")
        self.textview.get_buffer().connect("changed", self.on_textview_changed)
        tv_scroll = Gtk.ScrolledWindow()
        tv_scroll.set_shadow_type(Gtk.ShadowType.IN)
        tv_scroll.add(self.textview)
        box.pack_start(tv_scroll, False, False, 0)

        # Checkbox and switch
        self.check = Gtk.CheckButton(label="Enable feature")
        self.check.set_name("probe-checkbox")
        self.check.connect("toggled", self.on_check_toggled)
        box.pack_start(self.check, False, False, 0)

        switch_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.switch = Gtk.Switch()
        self.switch.set_name("probe-switch")
        self.switch.connect("notify::active", self.on_switch_toggled)
        switch_row.pack_start(Gtk.Label(label="Dark mode"), False, False, 0)
        switch_row.pack_start(self.switch, False, False, 0)
        box.pack_start(switch_row, False, False, 0)

        # Buttons
        button_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.button = Gtk.Button(label="Run Action")
        self.button.set_name("probe-button")
        self.button.connect("clicked", self.on_button_clicked)
        self.button2 = Gtk.Button(label="Secondary Action")
        self.button2.set_name("probe-button2")
        self.button2.connect("clicked", self.on_button2_clicked)
        self.quit_button = Gtk.Button(label="Quit")
        self.quit_button.set_name("probe-quit")
        self.quit_button.connect("clicked", lambda *_: self.close())
        button_row.pack_start(self.button, False, False, 0)
        button_row.pack_start(self.button2, False, False, 0)
        button_row.pack_end(self.quit_button, False, False, 0)
        box.pack_start(button_row, False, False, 0)

        # Status line that we expect to change after actions
        self.status = Gtk.Label(label=self.status_text())
        self.status.set_name("probe-status")
        self.status.set_xalign(0.0)
        self.status.set_selectable(False)
        box.pack_start(self.status, False, False, 0)

        self.connect("destroy", Gtk.main_quit)
        self.connect("map-event", self.on_mapped)

    def status_text(self):
        return "clicks=%d secondary=%d checkbox=%s switch=%s entry=%r" % (
            self.clicks, self.secondary_clicks, self.checkbox, self.switch_on, self.entry_text)

    def snapshot(self, event):
        log_state(
            event,
            clicks=self.clicks,
            secondary_clicks=self.secondary_clicks,
            checkbox=self.checkbox,
            switch_on=self.switch_on,
            entry_text=self.entry_text,
            entry_get_text=self.entry.get_text(),
            textview_text=self.textview.get_buffer().get_text(
                self.textview.get_buffer().get_start_iter(),
                self.textview.get_buffer().get_end_iter(), False),
            status_label=self.status.get_text(),
        )

    def on_entry_changed(self, widget):
        self.entry_text = widget.get_text()
        self.status.set_text(self.status_text())
        self.snapshot("entry-changed")

    def on_textview_changed(self, buffer):
        self.snapshot("textview-changed")

    def on_check_toggled(self, widget):
        self.checkbox = widget.get_active()
        self.status.set_text(self.status_text())
        self.snapshot("checkbox-toggled")

    def on_switch_toggled(self, widget, pspec):
        self.switch_on = widget.get_active()
        self.status.set_text(self.status_text())
        self.snapshot("switch-toggled")

    def on_button_clicked(self, widget):
        self.clicks += 1
        self.status.set_text(self.status_text())
        self.snapshot("button-clicked")

    def on_button2_clicked(self, widget):
        self.secondary_clicks += 1
        self.status.set_text(self.status_text())
        self.snapshot("button2-clicked")

    def on_mapped(self, widget, event):
        # Record real window geometry (X11 gives position; Wayland does not).
        alloc = self.get_allocation()
        try:
            x, y = self.get_position()
        except Exception:
            x = y = None
        try:
            scale = self.get_scale_factor()
        except Exception:
            scale = None
        info = dict(pid=os.getpid(), title=self.get_title(), backend=os.environ.get("GDK_BACKEND", "auto"),
                    allocated_w=alloc.width, allocated_h=alloc.height, x=x, y=y, scale=scale,
                    gdk_display=Gdk.Display.get_default().get_name() if Gdk.Display.get_default() else None,
                    prgname=GLib.get_prgname(), application_name=GLib.get_application_name())
        os.makedirs(os.path.dirname(READY_PATH), exist_ok=True)
        with open(READY_PATH, "w", encoding="utf-8") as fh:
            json.dump(info, fh)
        print("READY " + json.dumps(info), flush=True)
        self.snapshot("mapped-first")
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", default="Hybrid Probe")
    ap.add_argument("--label", default=None)
    ap.add_argument("--prgname", default=None)
    args = ap.parse_args()

    # Deterministic process/application names so AT-SPI app lookup is unambiguous.
    prg = args.prgname or ("hybrid-probe-" + (args.label or "app").lower())
    GLib.set_prgname(prg)
    GLib.set_application_name("Hybrid Probe")
    Gdk.set_program_class(prg)

    # SIGTERM/SIGINT cleanly quit the GTK loop so nothing is left behind.
    def _stop(*_a):
        GLib.idle_add(Gtk.main_quit)
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    win = ProbeWindow(args.title, args.label or args.title)
    win.show_all()
    # Give the first snapshot a status reflecting initial state.
    win.snapshot("started")
    Gtk.main()


if __name__ == "__main__":
    main()
