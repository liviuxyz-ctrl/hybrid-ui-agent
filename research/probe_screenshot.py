#!/usr/bin/env python3
"""Probe screenshot fallbacks on WSLg for the current probe app.

Methods tried (each isolated; failures reported, never fatal):
  A. Pillow ImageGrab.grab()                (X11/XWayland XGetImage via Pillow)
  B. xwd -root                              (X11 full root) -> PIL XWD decode
  C. xwd -id <probe window>                 (X11 per-window) -> PIL XWD decode
  D. grim                                   (wlr-screencopy; expected unsupported on Weston/WSLg)
  E. weston-screenshooter                   (Weston-specific protocol)
  F. ImageGrab while app is native Wayland  (proves XWayland root does NOT contain it)

Usage: probe_screenshot.py --backend x11|wayland [--outdir research/evidence] [--title "Hybrid Probe X11"]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

from PIL import Image, ImageGrab

RESEARCH_DIR = os.path.dirname(os.path.abspath(__file__))
RUNDIR = "/tmp/hybrid-probe"

sys.path.insert(0, RESEARCH_DIR)
from xwd_to_png import load_xwd  # noqa: E402


def stats(path):
    try:
        im = Image.open(path).convert("RGB")
        w, h = im.size
        small = im.resize((max(1, w // 8), max(1, h // 8)))
        px = list(small.getdata())
        n = len(px)
        mean = tuple(round(sum(p[i] for p in px) / n, 2) for i in range(3))
        nonblack = sum(1 for p in px if max(p) > 12)
        # bounding box of non-near-black pixels (rough "does it contain content")
        mask = im.convert("L").point(lambda v: 255 if v > 12 else 0)
        bbox = mask.getbbox()
        return {"path": path, "size": [w, h], "mean_rgb": mean,
                "nonblack_fraction": round(nonblack / n, 4), "content_bbox": bbox}
    except Exception as exc:
        return {"path": path, "error": repr(exc)}


def run(cmd, timeout=20, env=None):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return {"cmd": cmd, "returncode": p.returncode, "stdout": p.stdout[-800:],
                "stderr": p.stderr[-800:], "seconds": round(time.time() - t0, 2)}
    except Exception as exc:
        return {"cmd": cmd, "error": repr(exc), "seconds": round(time.time() - t0, 2)}


def find_x_window(title):
    p = subprocess.run(["xdotool", "search", "--name", "^%s$" % title], capture_output=True, text=True, timeout=10)
    ids = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
    return ids[-1] if ids else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="x11", choices=["x11", "wayland"])
    ap.add_argument("--outdir", default=os.path.join(RESEARCH_DIR, "evidence"))
    ap.add_argument("--title", default=None)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)
    os.makedirs(RUNDIR, exist_ok=True)
    title = args.title or ("Hybrid Probe " + args.backend.upper())
    report = {"backend": args.backend, "title": title, "methods": {}}

    # --- A. Pillow ImageGrab (full screen) --------------------------------
    pa = os.path.join(args.outdir, "shot-%s-imagegrab.png" % args.backend)
    try:
        t0 = time.time()
        im = ImageGrab.grab(xdisplay=os.environ.get("DISPLAY", ":0"))
        im.save(pa)
        report["methods"]["A_pillow_imagegrab"] = {"ok": True, "seconds": round(time.time() - t0, 2),
                                                   **stats(pa)}
    except Exception as exc:
        report["methods"]["A_pillow_imagegrab"] = {"ok": False, "error": repr(exc)}

    # --- B. xwd -root -----------------------------------------------------
    xwd_root = os.path.join(RUNDIR, "root-%s.xwd" % args.backend)
    pb = os.path.join(args.outdir, "shot-%s-xwd-root.png" % args.backend)
    r = run(["xwd", "-root", "-silent", "-out", xwd_root])
    if r.get("returncode") != 0:
        r2 = run(["xwd", "-root", "-out", xwd_root])
        r = {"first": r, "retry_no_silent": r2}
    ok = os.path.exists(xwd_root) and os.path.getsize(xwd_root) > 0
    band = {"xwd": r, "xwd_file": xwd_root if ok else None,
            "xwd_bytes": os.path.getsize(xwd_root) if ok else 0}
    if ok:
        try:
            load_xwd(xwd_root).save(pb)
            band.update({"ok": True, **stats(pb)})
        except Exception as exc:
            band.update({"ok": False, "error": "XWD decode failed: %r" % exc})
    else:
        band["ok"] = False
    report["methods"]["B_xwd_root"] = band

    # --- C. xwd -id <window> ---------------------------------------------
    if args.backend == "x11":
        wid = find_x_window(title)
        report["x_window_id"] = wid
        pc = os.path.join(args.outdir, "shot-x11-xwd-window.png")
        c = {"window_id": wid}
        if wid:
            xwd_win = os.path.join(RUNDIR, "win-x11.xwd")
            c["xwd"] = run(["xwd", "-id", wid, "-silent", "-out", xwd_win])
            if os.path.exists(xwd_win) and os.path.getsize(xwd_win) > 0:
                try:
                    im = load_xwd(xwd_win)
                    im.save(pc)
                    c.update({"ok": True, "xwd_info": im.info.get("xwd"), **stats(pc)})
                except Exception as exc:
                    c.update({"ok": False, "error": "XWD decode failed: %r" % exc})
            else:
                c["ok"] = False
        else:
            c["ok"] = False
            c["error"] = "window not found via xdotool search"
        report["methods"]["C_xwd_window"] = c

    # --- D. grim ----------------------------------------------------------
    pd = os.path.join(args.outdir, "shot-%s-grim.png" % args.backend)
    env = dict(os.environ)
    # grim talks Wayland; make sure WAYLAND_DISPLAY is usable even if GDK_BACKEND=x11.
    env.setdefault("WAYLAND_DISPLAY", "wayland-0")
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
    rd = run(["grim", pd], env=env, timeout=20)
    if os.path.exists(pd):
        rd.update({"ok": True, **stats(pd)})
    else:
        rd["ok"] = False
    report["methods"]["D_grim"] = rd

    # --- E. weston-screenshooter -----------------------------------------
    pe = os.path.join(args.outdir, "shot-%s-weston-screenshooter.png" % args.backend)
    if shutil.which("weston-screenshooter"):
        re_ = run(["weston-screenshooter"], env=env, timeout=12)
        # weston-screenshooter writes to its cwd as 'wayland-screenshot.png' or cwd file
        cand = [pe, os.path.join(os.getcwd(), "wayland-screenshot.png"), os.path.join(RUNDIR, "wayland-screenshot.png")]
        made = [c for c in cand if os.path.exists(c)]
        re_["ok"] = bool(made)
        re_["produced"] = made
        if made:
            try:
                re_.update(stats(made[0]))
            except Exception:
                pass
        report["methods"]["E_weston_screenshooter"] = re_
    else:
        report["methods"]["E_weston_screenshooter"] = {"ok": False, "error": "binary missing"}

    report["ok_methods"] = [k for k, v in report["methods"].items() if v.get("ok")]
    outp = os.path.join(args.outdir, "screenshots-%s.json" % args.backend)
    with open(outp, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)
    print(json.dumps(report, indent=1)[:6000])
    print("WROTE", outp)


if __name__ == "__main__":
    main()
