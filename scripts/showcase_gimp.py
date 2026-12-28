#!/usr/bin/env python3
"""Real GIMP 2.10 demo: Invert → Gaussian Blur dialog → Flip Horizontal → Overwrite.

Runs the installed GIMP on a private Xvfb X server (no visible WSLg window).
The agent uses only AT-SPI semantic menu/button actions; no pointer or synthetic
keyboard is needed. The exported PNG is verified against the expected pixel
transform and archived under docs/showcase/gimp/raw/.

Run inside Ubuntu WSLg:
    PYTHONPATH=src python3 scripts/showcase_gimp.py
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hybrid_ui_agent.agent import HybridAgent  # noqa: E402
from hybrid_ui_agent.atspi_observer import AtspiObserver  # noqa: E402
from hybrid_ui_agent.backends import X11Backend  # noqa: E402
from hybrid_ui_agent.models import Action, Snapshot  # noqa: E402
from hybrid_ui_agent.policy import SafetyPolicy  # noqa: E402

OUT = ROOT / "docs" / "showcase" / "gimp"
RAW = OUT / "raw"
GIMP_VERSION = "GIMP 2.10.36"
APP_NAME = "gimp"


def make_source_image(path: Path, width: int = 960, height: int = 640) -> None:
    """Create a real input PNG: navy gradient, geometric marks and text."""
    im = Image.new("RGB", (width, height), "#061422")
    draw = ImageDraw.Draw(im)
    for y in range(height):
        c = (6 + int(21 * y / height), 24 + int(37 * y / height), 43 + int(32 * y / height))
        draw.line([(0, y), (width, y)], fill=c)
    # Subtle dotted grid for texture.
    for gx in range(0, width, 32):
        for gy in range(0, height, 32):
            draw.point((gx, gy), fill="#143850")
    draw.rounded_rectangle((60, 60, width - 60, height - 60), radius=32, outline="#64e3bb", width=4)
    draw.rounded_rectangle((78, 78, 132, 132), radius=12, fill="#64e3bb")
    draw.text((95, 88), "M", fill="#06231e", font=ImageFont.load_default(size=32))
    draw.text((100, 176), "META RESEARCH", fill="#f2fbff", font=ImageFont.load_default(size=56))
    draw.text((100, 258), "GIMP CONTROL TEST", fill="#64e3bb", font=ImageFont.load_default(size=40))
    draw.text((100, 332), "A real image in a real editor.", fill="#c5d8ea", font=ImageFont.load_default(size=28))
    draw.text((100, 374), "Invert  >  Blur  >  Flip  >  Export", fill="#ffcf8d", font=ImageFont.load_default(size=25))
    draw.line((100, 438, width - 100, 438), fill="#2e647b", width=2)
    draw.ellipse((100, 478, 164, 542), fill="#79cbf4")
    draw.ellipse((182, 478, 246, 542), outline="#b5b3ff", width=4)
    draw.polygon([(282, 538), (316, 478), (350, 538)], fill="#ffcf8d")
    draw.arc((width - 260, 468, width - 90, 558), 200, 520, fill="#64e3bb", width=6)
    draw.text((100, 540), "source.png  |  960 x 640  |  RGB 8-bit", fill="#9fb8ce", font=ImageFont.load_default(size=21))
    im.save(path, "PNG")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _image_stats(path: Path) -> dict[str, Any]:
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        stat = ImageStat.Stat(rgb)
        return {
            "width": rgb.width,
            "height": rgb.height,
            "mode": im.mode,
            "mean_rgb": [round(x, 2) for x in stat.mean],
            "stddev_rgb": [round(x, 2) for x in stat.stddev],
            "bytes": path.stat().st_size,
            "sha256": _sha256(path),
        }


def _frame(snapshot: Snapshot) -> Any:
    frames = [n for n in snapshot.nodes if n.role == "frame" and "GIMP" in n.name]
    if not frames:
        raise RuntimeError("GIMP main frame not found in snapshot")
    return frames[0]


def _capture(agent: HybridAgent, snapshot: Snapshot, dest: Path) -> dict[str, Any]:
    """Capture the real GIMP window. Prefer full-screen grab + crop so dialogs
    (separate X11 windows) are included; fall back to per-window xwd."""
    frame = _frame(snapshot)
    if frame.bounds is None:
        raise RuntimeError("GIMP frame has no bounds")
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Full-screen capture is supported on Xvfb (unlike WSLg's XWayland root).
    try:
        cap = agent.backend.capture()
        with Image.open(io.BytesIO(cap.data)) as full:
            full = full.convert("RGB")
            box = (frame.bounds.x, frame.bounds.y, frame.bounds.right, frame.bounds.bottom)
            crop = full.crop(box)
            crop.save(dest, "PNG")
        data = dest.read_bytes()
        try:
            frame_rel = str(dest.relative_to(ROOT))
        except ValueError:
            frame_rel = str(dest)
        return {
            "id": "screen-" + hashlib.sha256(data).hexdigest()[:12],
            "path": str(dest),
            "frame": frame_rel,
            "width": crop.width,
            "height": crop.height,
            "origin_x": frame.bounds.x,
            "origin_y": frame.bounds.y,
            "sha256": hashlib.sha256(data).hexdigest(),
            "format": "png",
            "source": "Xvfb full-screen capture cropped to GIMP frame (dialog-safe)",
            "is_primary": False,
        }
    except Exception:
        shot = agent.backend.capture(window_name=frame.name, window_pid=frame.process_id)
        dest.write_bytes(shot.data)
        data = dest.read_bytes()
        try:
            frame_rel = str(dest.relative_to(ROOT))
        except ValueError:
            frame_rel = str(dest)
        return {
            "id": "screen-" + hashlib.sha256(data).hexdigest()[:12],
            "path": str(dest),
            "frame": frame_rel,
            "width": shot.width,
            "height": shot.height,
            "origin_x": shot.origin_x,
            "origin_y": shot.origin_y,
            "sha256": hashlib.sha256(data).hexdigest(),
            "format": "png",
            "source": shot.source,
            "is_primary": False,
        }


def _menu_chain(snapshot: Snapshot, node: Any) -> list[str]:
    by = {n.id: n for n in snapshot.nodes}
    chain: list[str] = []
    cur = node
    for _ in range(10):
        chain.append(cur.name.strip() or cur.role)
        cur = by.get(cur.parent_id) if cur.parent_id else None
        if cur is None:
            break
    return list(reversed(chain))


def _find_menu(snapshot: Snapshot, label: str, path_parts: tuple[str, ...], *, starts: bool = False) -> Any:
    matches = []
    for n in snapshot.nodes:
        if n.role in {"menu", "menu item"}:
            nm = n.name.strip()
            if (nm.startswith(label) if starts else nm == label) and n.actions:
                chain = _menu_chain(snapshot, n)
                if all(part in chain for part in path_parts):
                    matches.append((n, chain))
    if len(matches) != 1:
        raise RuntimeError(f"menu {label!r} path {path_parts!r}: expected 1 match, got {[(n.id, c) for n, c in matches]}")
    return matches[0][0]


def _target_info(snapshot: Snapshot, action: Action) -> dict[str, Any] | None:
    node = snapshot.get(action.target_id or "")
    if node is None:
        return None
    return {
        "id": node.id,
        "role": node.role,
        "name": node.name.strip(),
        "path": " / ".join(_menu_chain(snapshot, node)[-4:]),
        "bounds": node.bounds.to_dict() if node.bounds else None,
        "actions": node.actions,
    }


def _dialog_summary(snapshot: Snapshot) -> dict[str, Any] | None:
    dialogs = [n for n in snapshot.nodes if n.role == "dialog" and n.showing]
    if not dialogs:
        return None
    dlg = dialogs[0]
    btns = []
    spins = []
    for n in snapshot.nodes:
        if not n.showing or n.depth < dlg.depth:
            continue
        if n.role == "push button" and n.name.strip():
            btns.append({"id": n.id, "name": n.name.strip(), "bounds": n.bounds.to_dict() if n.bounds else None, "actions": n.actions})
        if n.role == "spin button":
            spins.append({"id": n.id, "name": n.name.strip(), "value": n.value, "bounds": n.bounds.to_dict() if n.bounds else None})
    return {
        "id": dlg.id,
        "name": dlg.name,
        "bounds": dlg.bounds.to_dict() if dlg.bounds else None,
        "buttons": btns,
        "spin_buttons": spins,
    }


def _pixel_metrics(before: Path, final: Path) -> dict[str, Any]:
    orig = Image.open(before).convert("RGB")
    out = Image.open(final).convert("RGB")
    sharp_expected = ImageOps.mirror(ImageOps.invert(orig))
    blurred_expected = sharp_expected.filter(ImageFilter.GaussianBlur(radius=1.5))

    def mae(a: Image.Image, b: Image.Image) -> float:
        diff = ImageChops.difference(a, b)
        return round(sum(ImageStat.Stat(diff).mean) / 3.0, 3)

    def edge_energy(im: Image.Image) -> float:
        edges = im.convert("L").filter(ImageFilter.FIND_EDGES)
        return round(ImageStat.Stat(edges).stddev[0], 3)

    return {
        "size_before": list(orig.size),
        "size_after": list(out.size),
        "same_size": orig.size == out.size,
        "mae_original_vs_final": mae(orig, out),
        "mae_inverted_mirrored_sharp_vs_final": mae(sharp_expected, out),
        "mae_inverted_mirrored_blur15_vs_final": mae(blurred_expected, out),
        "edge_energy_original": edge_energy(orig),
        "edge_energy_sharp_expected": edge_energy(sharp_expected),
        "edge_energy_final": edge_energy(out),
        "mean_rgb_original": [round(x, 2) for x in ImageStat.Stat(orig).mean],
        "mean_rgb_final": [round(x, 2) for x in ImageStat.Stat(out).mean],
    }


def _wait_dialog_closed(agent: HybridAgent, timeout: float = 30.0) -> Snapshot:
    deadline = time.time() + timeout
    last = None
    last_report = 0.0
    while time.time() < deadline:
        time.sleep(0.6)
        last = agent.observe(app_name=APP_NAME)
        if not any(n.role == "dialog" and n.showing for n in last.nodes):
            return last
        if time.time() - last_report > 4:
            last_report = time.time()
            dlg = [n for n in last.nodes if n.role == "dialog" and n.showing]
            print("WAIT_DIALOG", [(n.id, n.name, n.bounds.to_dict() if n.bounds else None) for n in dlg], flush=True)
    raise RuntimeError(f"Gaussian Blur dialog did not close within {timeout}s; nodes={len(last.nodes) if last else '?'}")


def _wait_file_changed(path: Path, old_hash: str, timeout: float = 30.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists() and _sha256(path) != old_hash:
            return _sha256(path)
        time.sleep(0.4)
    raise RuntimeError(f"GIMP did not overwrite {path} within {timeout}s")


def main() -> int:
    if not all(shutil.which(t) for t in ("gimp", "Xvfb", "xdpyinfo", "xdotool", "xwd")):
        raise RuntimeError("missing gimp/Xvfb/xdotool/xwd")
    SHOW_DIR = OUT
    frames_dir = RAW / "frames"
    shutil.rmtree(RAW, ignore_errors=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="hybrid-gimp-"))
    home = work / "home"
    home.mkdir()
    source = work / "source.png"
    make_source_image(source)
    shutil.copyfile(source, RAW / "source-original.png")
    before_stats = _image_stats(source)
    before_hash = before_stats["sha256"]

    display_num = None
    for n in range(80, 100):
        if not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}"):
            display_num = n
            break
    if display_num is None:
        raise RuntimeError("no free Xvfb display :80..:99")
    client_display = f"127.0.0.1:{display_num}"
    xvfb_log = work / "xvfb.log"
    xlog = xvfb_log.open("wb")
    xvfb = subprocess.Popen(
        ["Xvfb", f":{display_num}", "-screen", "0", "1600x1000x24", "-listen", "tcp", "-nolisten", "local", "-ac"],
        stdout=xlog,
        stderr=subprocess.STDOUT,
    )
    gimp_proc = None
    saved_display = os.environ.get("DISPLAY")
    try:
        ready = False
        for _ in range(60):
            try:
                probe = subprocess.run(["xdpyinfo", "-display", client_display], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
            except subprocess.TimeoutExpired:
                probe = None
            if probe is not None and probe.returncode == 0:
                ready = True
                break
            time.sleep(0.1)
        if not ready:
            raise RuntimeError("Xvfb not ready")
        env = os.environ.copy()
        env.update(
            {
                "DISPLAY": client_display,
                "GDK_BACKEND": "x11",
                "GTK_MODULES": "gail:atk-bridge",
                "GSETTINGS_BACKEND": "memory",
                "HOME": str(home),
                "LC_ALL": "C.UTF-8",
            }
        )
        env.pop("NO_AT_BRIDGE", None)
        gimp_log = work / "gimp.log"
        glog = gimp_log.open("wb")
        gimp_proc = subprocess.Popen(
            ["gimp", "-n", "-s", "--no-shm", "--console-messages", str(source)],
            env=env,
            stdout=glog,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        os.environ["DISPLAY"] = client_display
        obs = AtspiObserver(max_nodes=4000, max_value_chars=4096)
        # Wait for GIMP to register on AT-SPI, then let the window settle.
        deadline = time.time() + 45
        while time.time() < deadline:
            if any(a["name"] == "gimp" for a in obs.list_apps()):
                break
            time.sleep(0.4)
        else:
            raise RuntimeError("GIMP never appeared on the AT-SPI bus")
        time.sleep(3.0)
        agent = HybridAgent(
            observer=obs,
            backend=X11Backend(),
            policy=SafetyPolicy(allowed_apps=("gimp",)),
            settle_s=1.1,
            capture_dir=str(work / "captures"),
        )
        current = None
        readiness_deadline = time.time() + 35
        while time.time() < readiness_deadline:
            try:
                candidate = agent.observe(app_name=APP_NAME, screenshot=False)
            except Exception:
                time.sleep(0.6)
                continue
            if any(n.role == "frame" and "GIMP" in n.name for n in candidate.nodes) and len(candidate.nodes) > 100:
                current = candidate
                break
            time.sleep(0.6)
        if current is None:
            raise RuntimeError("GIMP window never became ready in the AT-SPI tree")
        time.sleep(0.8)
        current = agent.observe(app_name=APP_NAME, screenshot=False)
        initial_frame = _capture(agent, current, frames_dir / "00-initial.png")
        snapshots = [current.to_dict()]
        steps: list[dict[str, Any]] = []
        history: list[dict[str, Any]] = []
        frame_map = [initial_frame]
        state_before = {
            "window_title": _frame(current).name,
            "modified": _frame(current).name.strip().startswith("*"),
            "file_sha256": before_hash,
            "file_bytes": source.stat().st_size,
            "image_mean_rgb": before_stats["mean_rgb"],
        }

        def do(label: str, target: Any, *, capture_after: bool = True, wait_dialog: bool = False, wait_file: bool = False, native_action: str | None = None) -> Snapshot:
            nonlocal current, state_before
            if target is None:
                raise RuntimeError(f"missing target for {label}")
            action = Action("invoke", target_id=target.id, native_action=native_action)
            target_info = _target_info(current, action)
            t0 = time.perf_counter()
            result = agent.execute(action, current)
            print("EXEC", label, "target", target.id, target.name, "ok", result.ok, "msg", result.message, "wait_dialog", wait_dialog, "wait_file", wait_file, flush=True)
            next_snapshot = result.snapshot or agent.observe(app_name=APP_NAME)
            if wait_dialog:
                next_snapshot = _wait_dialog_closed(agent)
            if wait_file:
                new_hash = _wait_file_changed(source, state_before["file_sha256"])
            else:
                new_hash = _sha256(source) if source.exists() else None
            elapsed = round((time.perf_counter() - t0) * 1000, 1)
            if capture_after:
                frame = _capture(agent, next_snapshot, frames_dir / f"{len(steps)+1:02d}-{label}.png")
                frame_map.append(frame)
            old_frame = frame_map[-2] if len(frame_map) > 1 else None
            state_after = {
                "window_title": _frame(next_snapshot).name,
                "modified": _frame(next_snapshot).name.strip().startswith("*"),
                "file_sha256": new_hash,
                "file_bytes": source.stat().st_size if source.exists() else None,
                "image_mean_rgb": _image_stats(source)["mean_rgb"] if capture_after else None,
            }
            dialog = _dialog_summary(next_snapshot)
            rec = {
                "index": len(steps) + 1,
                "label": label,
                "action": action.to_dict(),
                "surface": "AT-SPI semantic menu/button",
                "ok": bool(result.ok),
                "executed": bool(result.executed),
                "message": result.message,
                "duration_ms": elapsed,
                "target": target_info,
                "dialog": dialog,
                "verification": result.verification,
                "state_before": state_before,
                "state_after": state_after,
                "snapshot_before": current.id,
                "snapshot_after": next_snapshot.id,
                "frame_after": frame_map[-1] if capture_after else None,
                "title_after": _frame(next_snapshot).name,
            }
            if not result.ok:
                raise RuntimeError(f"{label} failed: {result.message}")
            history.append({"step": rec["index"], "note": label, **result.to_dict(include_snapshot=False)})
            steps.append(rec)
            snapshots.append(next_snapshot.to_dict())
            state_before = state_after
            current = next_snapshot
            return next_snapshot

        # 01 — Colors > Invert (real colour inversion; direct action).
        inv = _find_menu(current, "Invert", ("Colors",))
        do("01-colors-invert", inv)

        # 02 — Filters > Blur > Gaussian Blur... opens the real dialog.
        current = agent.observe(app_name=APP_NAME)
        gb = _find_menu(current, "Gaussian Blur...", ("Filters", "Blur"))
        do("02-open-gaussian-blur", gb)
        # Real dialog exists now: capture it (crop includes the dialog window).
        dialog = _dialog_summary(current)
        if dialog is None:
            raise RuntimeError("Gaussian Blur dialog did not open")
        dialog_frame = _capture(agent, current, frames_dir / "02b-gaussian-dialog.png")
        if steps:
            steps[-1]["dialog_frame"] = dialog_frame
        ok_button = next((b for b in dialog["buttons"] if b["name"] == "OK"), None)
        if ok_button is None:
            raise RuntimeError("Gaussian dialog has no OK button")
        # 03 — press OK via AT-SPI, wait for the plugin and dialog to finish.
        ok_node = current.get(ok_button["id"])
        # GTK2's button exposes click/press/release separately; "press" leaves
        # the plugin dialog open, while the full "click" action activates OK.
        do("03-apply-gaussian-blur", ok_node, wait_dialog=True, native_action="click")

        # 04 — Image > Transform > Flip Horizontally.
        current = agent.observe(app_name=APP_NAME)
        flip = _find_menu(current, "Flip Horizontally", ("Image", "Transform"))
        do("04-flip-horizontally", flip)

        # 05 — File > Overwrite source.png (real export via GIMP PNG plugin).
        current = agent.observe(app_name=APP_NAME)
        overwrite = _find_menu(current, "Overwrite source.png", ("File",), starts=True)
        do("05-overwrite-source", overwrite, wait_file=True)

        # Final exported file copy + independent pixel verification.
        shutil.copyfile(source, RAW / "source-final.png")
        final_stats = _image_stats(RAW / "source-final.png")
        if final_stats["sha256"] == before_hash:
            raise RuntimeError("GIMP overwrite did not change the file")
        metrics = _pixel_metrics(RAW / "source-original.png", RAW / "source-final.png")
        dialog_shots = [s for s in steps if s.get("dialog")]
        trace = {
            "key": "gimp-x11",
            "app": f"{GIMP_VERSION} — installed GNU Image Manipulation Program",
            "backend": "x11",
            "backend_label": agent.backend_label,
            "isolation": f"private Xvfb X server {client_display} (1600x1000) over loopback; no visible WSLg window; no pointer/keyboard fallback",
            "goal": "Invert colours, apply Gaussian Blur through its real dialog, flip horizontally, and overwrite the real PNG.",
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "coordinate_space": current.coordinate_space,
            "frame_width": frame_map[-1]["width"],
            "frame_height": frame_map[-1]["height"],
            "origin_x": frame_map[-1]["origin_x"],
            "origin_y": frame_map[-1]["origin_y"],
            "frames": frame_map,
            "initial_frame": initial_frame,
            "final_frame": frame_map[-1],
            "steps": steps,
            "dialog": dialog,
            "all_actions_semantic": all(s["surface"] == "AT-SPI semantic menu/button" for s in steps),
            "interaction_mode": "pure AT-SPI semantic — zero pointer events, zero synthetic keys",
            "metrics_ms": {"steps_total_excluding_startup": round(sum(s["duration_ms"] for s in steps), 1)},
            "source_initial": before_stats,
            "source_final": final_stats,
            "pixel_metrics": metrics,
            "expected_transform": "horizontal mirror of RGB-inverted original, then Gaussian Blur radius ~1.5 px, overwritten by GIMP's PNG exporter",
            "verification": {
                "file_changed": final_stats["sha256"] != before_hash,
                "same_dimensions": metrics["same_size"],
                "inverted_mirrored_blur_match_mae": metrics["mae_inverted_mirrored_blur15_vs_final"],
                "inverted_mirrored_sharp_mae": metrics["mae_inverted_mirrored_sharp_vs_final"],
                "blur_softens_edges": metrics["edge_energy_final"] < metrics["edge_energy_sharp_expected"],
            },
        }
        (RAW / "trace.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (RAW / "snapshots.json").write_text(json.dumps(snapshots, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "project": "hybrid-ui-agent",
            "subject": f"real installed {GIMP_VERSION} — real PNG edit and overwrite",
            "note": "Untouched real GIMP screenshots cropped from full private Xvfb frames; no browser, no mock UI, no synthetic pointer/keyboard events.",
            "runs": {"gimp-x11": trace},
        }
        (RAW / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"ok": True, "steps": len(steps), "frames": len(frame_map), "dialog_frame": bool(dialog_frame.get("frame")), "final": final_stats, "metrics": metrics, "manifest": str(RAW / "manifest.json")}, ensure_ascii=False, indent=2))
        return 0
    finally:
        if gimp_proc is not None:
            try:
                os.killpg(os.getpgid(gimp_proc.pid), signal.SIGTERM)
            except Exception:
                pass
            try:
                gimp_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(gimp_proc.pid), signal.SIGKILL)
                except Exception:
                    pass
        xvfb.terminate()
        try:
            xvfb.wait(timeout=5)
        except subprocess.TimeoutExpired:
            xvfb.kill()
        xlog.close()
        if saved_display is None:
            os.environ.pop("DISPLAY", None)
        else:
            os.environ["DISPLAY"] = saved_display
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
