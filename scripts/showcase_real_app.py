#!/usr/bin/env python3
"""Real-app control showcase: Mousepad (not a harness, not a web page).

Runs the actual installed Mousepad desktop text editor on isolated displays:
  * X11 via a private Xvfb server (loopback TCP because WSLg's X11 socket dir is RO)
  * Wayland via a private headless Sway/wlroots compositor

The agent edits a real Markdown document, uses a real File menu to Save, and
the evidence includes both the AT-SPI text buffer and the file on disk.

Run inside Ubuntu WSLg from the project root:
    PYTHONPATH=src python3 scripts/showcase_real_app.py
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hybrid_ui_agent.agent import HybridAgent  # noqa: E402
from hybrid_ui_agent.atspi_observer import AtspiObserver  # noqa: E402
from hybrid_ui_agent.backends import WaylandBackend, X11Backend  # noqa: E402
from hybrid_ui_agent.models import Snapshot  # noqa: E402
from hybrid_ui_agent.planner import ScriptedPlanner  # noqa: E402
from hybrid_ui_agent.policy import SafetyPolicy  # noqa: E402

SHOWCASE = ROOT / "docs" / "showcase"
RAW = SHOWCASE / "real" / "raw"
APP_NAME = "mousepad"
WHEN = "2026-12-23 23:15 EET"

DRAFT = """META RESEARCH  /  MISSION CONTROL
=================================

A real Mousepad document is open on disk.
This draft is waiting for the agent.

The editor, its File menu, its text buffer and its save file
are all real. No harness. No browser page. No mock UI.

STATUS: waiting for control...
"""

BODY_X11 = """META RESEARCH  /  MISSION CONTROL
=================================

STATUS: AGENT IN CONTROL  /  X11

This is a real Mousepad window, a real GTK text buffer
and a real file on disk. No harness. No browser page.

WHAT THE AGENT DID
  [1] Focused the real text buffer through AT-SPI.
  [2] Rewrote the draft with AT-SPI EditableText.
  [3] Collapsed the selection with a real End key event.
  [4] Appended the signed line with xdotool.
  [5] Opened File with a real hitbox click, then invoked Save.

WHAT THE APP RECEIVED
  * GTK text buffer changed; the title gained an asterisk.
  * File > Save wrote MISSION_CONTROL.md to disk.
  * The disk copy now matches the buffer on screen.

Review path: Undo is still available in the Edit menu."""

SIGN_X11 = "\n\nSigned: hybrid-ui-agent — X11 keyboard fallback"
FINAL_X11 = BODY_X11 + SIGN_X11

FINAL_WAYLAND = """META RESEARCH  /  MISSION CONTROL
=================================

STATUS: AGENT IN CONTROL  /  WAYLAND

This is the same real Mousepad app running natively on
Wayland under an isolated headless Sway compositor.
No visible WSLg window was opened or focused.

WHAT THE AGENT DID
  [1] Cleared the draft through AT-SPI EditableText.
  [2] Focused the real text buffer through AT-SPI.
  [3] Typed every character below with wtype virtual keyboard.
  [4] Opened File through AT-SPI and invoked Save.

WHAT THE APP RECEIVED
  * Native Wayland keyboard events -> GTK text buffer.
  * File > Save wrote MISSION_CONTROL.md to disk.
  * The disk copy now matches the buffer on screen.

Signed: hybrid-ui-agent — Wayland keyboard fallback
"""

X11_STEPS = [
    ("01-focus-buffer", {"kind": "focus", "target_role": "text"}),
    ("02-set-document", {"kind": "set_text", "target_role": "text", "text": BODY_X11}),
    ("03-caret-end", {"kind": "key", "keys": "End"}),
    # xdotool type does not translate embedded newlines to Return keys; send
    # them as explicit real key events, then type the signature text.
    ("04-insert-blank-lines", {"kind": "key", "keys": "Return Return"}),
    ("05-type-signature", {"kind": "type_text", "text": SIGN_X11.strip()}),
    ("06-click-file-menu", {"kind": "click", "target_name": "File", "target_role": "menu"}),
    ("07-invoke-save", {"kind": "invoke", "target_name": "Save", "target_role": "menu item"}),
]

WAYLAND_STEPS = [
    ("01-clear-buffer", {"kind": "set_text", "target_role": "text", "text": ""}),
    ("02-focus-buffer", {"kind": "focus", "target_role": "text"}),
    ("03-type-wayland-doc", {"kind": "type_text", "text": FINAL_WAYLAND}),
    ("04-invoke-file-menu", {"kind": "invoke", "target_name": "File", "target_role": "menu"}),
    ("05-invoke-save", {"kind": "invoke", "target_name": "Save", "target_role": "menu item"}),
]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _doc_state(snapshot: Snapshot, doc_path: Path) -> dict[str, Any]:
    text_nodes = [n for n in snapshot.nodes if n.role == "text" and n.editable]
    buffer = text_nodes[0].value if len(text_nodes) == 1 else None
    try:
        disk = doc_path.read_text(encoding="utf-8")
    except OSError:
        disk = None
    frames = [n for n in snapshot.nodes if n.role in {"frame", "window", "dialog"} and n.depth <= 2]
    title = frames[0].name if frames else None
    return {
        "window_title": title,
        "title_modified": bool(title and title.startswith("*")),
        "buffer_text": buffer,
        "disk_text": disk,
        "buffer_matches_disk": buffer is not None and disk is not None and buffer == disk,
        "buffer_chars": len(buffer) if buffer is not None else None,
        "buffer_lines": len(buffer.splitlines()) if buffer is not None else None,
        "disk_chars": len(disk) if disk is not None else None,
        "disk_bytes": doc_path.stat().st_size if doc_path.exists() else None,
    }


def _target_info(snapshot: Snapshot, action: Any, spec: dict[str, Any]) -> dict[str, Any] | None:
    node = None
    if action.target_id:
        node = snapshot.get(action.target_id)
    elif action.kind == "click":
        found = snapshot.find(name=spec.get("target_name"), role=spec.get("target_role"))
        node = found[0] if found else None
    elif action.kind in {"type_text", "key"}:
        node = snapshot.get(snapshot.focused_node_id or "")
        if node is None:
            editable = [n for n in snapshot.nodes if n.editable and n.showing]
            if len(editable) == 1:
                node = editable[0]
    if node is None:
        return None
    return {
        "id": node.id,
        "role": node.role,
        "name": node.name,
        "bounds": node.bounds.to_dict() if node.bounds else None,
        "actions": list(node.actions),
        "editable": node.editable,
        "focused": node.focused,
    }


def _copy_frame(snapshot: Snapshot, frames_dir: Path, filename: str) -> dict[str, Any]:
    shot = snapshot.screenshot
    if shot is None:
        raise RuntimeError(f"expected screenshot for {filename}, warnings={snapshot.warnings}")
    dest = frames_dir / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(shot.path, dest)
    meta = shot.to_dict()
    try:
        meta["frame"] = str(dest.relative_to(ROOT))
    except ValueError:
        # Tests may redirect RAW to pytest tmp_path outside the repo.
        meta["frame"] = str(dest)
    meta["filename"] = filename
    return meta


class MousepadSession:
    def __init__(self, backend: str, env: dict[str, str], workdir: Path, proc: subprocess.Popen[bytes], doc_path: Path, log_path: Path):
        self.backend = backend
        self.env = env
        self.workdir = workdir
        self.proc = proc
        self.doc_path = doc_path
        self.log_path = log_path
        self.pid = proc.pid


def _start_mousepad(backend: str, env: dict[str, str], root_tmp: Path) -> MousepadSession:
    workdir = root_tmp / "doc"
    workdir.mkdir(parents=True, exist_ok=True)
    doc_path = workdir / "MISSION_CONTROL.md"
    doc_path.write_text(DRAFT, encoding="utf-8")
    home = root_tmp / "home"
    home.mkdir(exist_ok=True)
    run_env = env.copy()
    run_env["HOME"] = str(home)
    run_env["GTK_MODULES"] = "gail:atk-bridge"
    run_env["GSETTINGS_BACKEND"] = "memory"
    run_env.pop("NO_AT_BRIDGE", None)
    log_path = root_tmp / f"mousepad-{backend}.log"
    log = log_path.open("wb")
    proc = subprocess.Popen(["mousepad", "MISSION_CONTROL.md"], cwd=workdir, env=run_env, stdout=log, stderr=log)
    session = MousepadSession(backend=backend, env=run_env, workdir=workdir, proc=proc, doc_path=doc_path, log_path=log_path)
    # Wait until the real app exposes its editable document over AT-SPI.
    obs = AtspiObserver(max_nodes=1200)
    for _ in range(40):
        try:
            snap = obs.snapshot(app_pid=proc.pid)
            if any(n.editable and n.role == "text" for n in snap.nodes):
                break
        except Exception:
            pass
        time.sleep(0.25)
    else:
        raise RuntimeError(f"Mousepad did not expose an editable AT-SPI text buffer; log={log_path.read_text(errors='replace')[-500:]}")
    time.sleep(0.6)
    return session


def _stop_mousepad(session: MousepadSession) -> None:
    session.proc.terminate()
    try:
        session.proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        session.proc.kill()


def _resize_x11_window(pid: int, width: int = 900, height: int = 620, x: int = 140, y: int = 90) -> str | None:
    found = subprocess.run(["xdotool", "search", "--onlyvisible", "--pid", str(pid)], capture_output=True, text=True, timeout=8)
    ids = [line.strip() for line in found.stdout.splitlines() if line.strip()]
    if not ids:
        return None
    wid = ids[-1]
    for args in (["windowsize", wid, str(width), str(height)], ["windowmove", wid, str(x), str(y)]):
        subprocess.run(["xdotool", *args], capture_output=True, text=True, timeout=8)
    time.sleep(0.7)
    return wid


def _record(
    *,
    key: str,
    backend_label: str,
    backend_obj: X11Backend | WaylandBackend,
    policy: SafetyPolicy,
    steps: list[tuple[str, dict[str, Any]]],
    goal: str,
    session: MousepadSession,
    expected_final: str,
    isolation: str,
    skip_frame_labels: set[str] | None = None,
) -> dict[str, Any]:
    raw_dir = RAW / key
    frames_dir = raw_dir / "frames"
    captures_dir = raw_dir / "_captures"
    shutil.rmtree(raw_dir, ignore_errors=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    captures_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(session.doc_path, raw_dir / "initial-draft.md")
    (raw_dir / "expected-final.md").write_text(expected_final, encoding="utf-8")

    agent = HybridAgent(
        observer=AtspiObserver(max_nodes=1400, max_value_chars=4096),
        backend=backend_obj,
        policy=policy,
        settle_s=0.5,
        capture_dir=str(captures_dir),
    )
    current = agent.observe(app_pid=session.pid, app_name=APP_NAME, screenshot=True)
    state_initial = _doc_state(current, session.doc_path)
    snapshots = [current.to_dict()]
    initial_frame = _copy_frame(current, frames_dir, "00-initial.png")
    previous_frame = initial_frame
    history: list[dict[str, Any]] = []
    out_steps: list[dict[str, Any]] = []
    state_before = state_initial
    skip_frame_labels = skip_frame_labels or set()

    for index, (label, spec) in enumerate(steps, start=1):
        planner = ScriptedPlanner([dict(spec)])
        decision = planner.next_action(goal, current, history)
        if decision.action is None:
            raise RuntimeError(f"step {index} {label}: {decision.note}")
        action = decision.action
        target = _target_info(current, action, spec)
        t0 = time.perf_counter()
        result = agent.execute(action, current)
        duration_ms = round((time.perf_counter() - t0) * 1000, 1)
        next_snapshot = agent.observe(app_pid=session.pid, app_name=APP_NAME, screenshot=label not in skip_frame_labels)
        state_after = _doc_state(next_snapshot, session.doc_path)
        if label in skip_frame_labels:
            # X11 popup menus are separate override-redirect windows; a
            # per-window xwd of the main window turns the covered area black.
            # Keep the pre-click frame (target hitbox is in this step) and
            # skip the menu-open frame instead of publishing an artifact.
            after_frame = previous_frame
        else:
            after_frame = _copy_frame(next_snapshot, frames_dir, f"{index:02d}-{_slug(label)}.png")
        changed = []
        for nid in result.verification.get("changed_node_ids", [])[:20]:
            node = next_snapshot.get(nid)
            if node is not None:
                changed.append({"id": node.id, "role": node.role, "name": node.name.strip(), "bounds": node.bounds.to_dict() if node.bounds else None})
        history.append({"step": index, "note": label, **result.to_dict(include_snapshot=False)})
        out_steps.append(
            {
                "index": index,
                "label": label,
                "spec": dict(spec),
                "action": action.to_dict(),
                "surface": "pixel/keyboard fallback" if action.kind in {"click", "type_text", "key"} else "AT-SPI semantic",
                "ok": bool(result.ok and result.executed),
                "executed": bool(result.executed),
                "message": result.message,
                "duration_ms": duration_ms,
                "target": target,
                "verification": result.verification,
                "changed": changed,
                "state_before": state_before,
                "state_after": state_after,
                "snapshot_before": current.id,
                "snapshot_after": next_snapshot.id,
                "frame_before": previous_frame,
                "frame_after": after_frame,
            }
        )
        if not result.ok:
            raise RuntimeError(f"step {index} {label} failed verification: {result.message}")
        snapshots.append(next_snapshot.to_dict())
        previous_frame = after_frame
        state_before = state_after
        current = next_snapshot

    final_doc_actual = session.doc_path.read_text(encoding="utf-8")
    shutil.copyfile(session.doc_path, raw_dir / "final-on-disk.md")
    (raw_dir / "snapshots.json").write_text(json.dumps(snapshots, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    trace = {
        "key": key,
        "app": "Mousepad 0.6.1 — installed desktop text editor",
        "backend": backend_label,
        "backend_label": agent.backend_label,
        "app_name": APP_NAME,
        "app_pid": session.pid,
        "isolation": isolation,
        "goal": goal,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "coordinate_space": current.coordinate_space,
        "frame_width": current.screenshot.width if current.screenshot else None,
        "frame_height": current.screenshot.height if current.screenshot else None,
        "origin_x": current.screenshot.origin_x if current.screenshot else None,
        "origin_y": current.screenshot.origin_y if current.screenshot else None,
        "initial_frame": initial_frame,
        "final_frame": previous_frame,
        "state_initial": state_initial,
        "state_final": state_after,
        "expected_final_text": expected_final,
        "final_disk_matches_expected": final_doc_actual == expected_final,
        "buffer_matches_expected": state_after["buffer_text"] == expected_final,
        "steps": out_steps,
        "warnings": current.warnings,
    }
    (raw_dir / "trace.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    shutil.rmtree(captures_dir, ignore_errors=True)
    if final_doc_actual != expected_final:
        raise RuntimeError(f"final disk document mismatch in {key}:\nexpected={expected_final!r}\nactual={final_doc_actual!r}")
    if state_after["buffer_text"] != expected_final:
        raise RuntimeError(f"final AT-SPI buffer mismatch in {key}")
    return trace


def run_x11() -> dict[str, Any]:
    # Private Xvfb display exposed over loopback TCP. Never touches WSLg :0.
    display_number = None
    for n in range(80, 100):
        if not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}"):
            display_number = n
            break
    if display_number is None:
        raise RuntimeError("no free Xvfb display :80..:99")
    client_display = f"127.0.0.1:{display_number}"
    xvfb_log = Path(tempfile.gettempdir()) / f"showcase-real-xvfb-{display_number}.log"
    xlog = xvfb_log.open("wb")
    xvfb = subprocess.Popen(
        ["Xvfb", f":{display_number}", "-screen", "0", "1280x900x24", "-listen", "tcp", "-nolisten", "local", "-ac"],
        stdout=xlog,
        stderr=subprocess.STDOUT,
    )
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
            raise RuntimeError(f"Xvfb {client_display} not ready; log={xvfb_log}")
        env = os.environ.copy()
        env["DISPLAY"] = client_display
        env["GDK_BACKEND"] = "x11"
        root_tmp = Path(tempfile.mkdtemp(prefix="hybrid-real-x11-"))
        session = _start_mousepad("x11", env, root_tmp)
        saved_display = os.environ.get("DISPLAY")
        os.environ["DISPLAY"] = client_display
        try:
            wid = _resize_x11_window(session.pid)
            return _record(
                key="mousepad-x11",
                backend_label="x11",
                backend_obj=X11Backend(),
                policy=SafetyPolicy.with_pixel_fallback(allowed_apps=(APP_NAME,)),
                steps=X11_STEPS,
                goal="Replace the real Mousepad draft, append a signed line with xdotool, then open File with a click and Save.",
                session=session,
                expected_final=FINAL_X11,
                isolation=f"private Xvfb X server {client_display} over loopback TCP; no WSLg window; xdotool/xwd only on this display",
                skip_frame_labels={"06-click-file-menu"},
            )
        finally:
            _stop_mousepad(session)
            shutil.rmtree(root_tmp, ignore_errors=True)
            if saved_display is None:
                os.environ.pop("DISPLAY", None)
            else:
                os.environ["DISPLAY"] = saved_display
    finally:
        xvfb.terminate()
        try:
            xvfb.wait(timeout=5)
        except subprocess.TimeoutExpired:
            xvfb.kill()
        xlog.close()


def run_sway() -> dict[str, Any]:
    start = subprocess.run(["bash", str(ROOT / "tests" / "start_sway_headless.sh")], cwd=ROOT, capture_output=True, text=True, timeout=25)
    if start.returncode != 0 or "SWAY_READY" not in start.stdout:
        raise RuntimeError(f"Sway failed: {start.stdout[-500:]} {start.stderr[-500:]}")
    match = re.search(r"runtime=(\S+) display=(\S+)", start.stdout)
    assert match, start.stdout
    runtime, display = match.group(1), match.group(2)
    socks = glob.glob(f"{runtime}/sway-ipc.*.sock")
    assert socks
    backup = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "SWAYSOCK")}
    os.environ.update({"XDG_RUNTIME_DIR": runtime, "WAYLAND_DISPLAY": display, "SWAYSOCK": socks[0]})
    try:
        env = os.environ.copy()
        env.update({"XDG_RUNTIME_DIR": runtime, "WAYLAND_DISPLAY": display, "SWAYSOCK": socks[0], "GDK_BACKEND": "wayland"})
        root_tmp = Path(tempfile.mkdtemp(prefix="hybrid-real-sway-"))
        session = _start_mousepad("wayland", env, root_tmp)
        try:
            return _record(
                key="mousepad-wayland-sway",
                backend_label="wayland",
                backend_obj=WaylandBackend(),
                policy=SafetyPolicy.with_pixel_fallback(allowed_apps=(APP_NAME,)),
                steps=WAYLAND_STEPS,
                goal="Clear the real Mousepad draft, type the whole document with wtype under Sway, then invoke File > Save.",
                session=session,
                expected_final=FINAL_WAYLAND,
                isolation=f"private headless Sway/wlroots compositor {display} in {runtime}; no WSLg window; grim/wtype only in this private display",
            )
        finally:
            _stop_mousepad(session)
            shutil.rmtree(root_tmp, ignore_errors=True)
    finally:
        subprocess.run(["bash", str(ROOT / "tests" / "stop_sway_headless.sh")], cwd=ROOT, capture_output=True, text=True, timeout=10)
        for k, v in backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=["x11", "sway"], action="append")
    args = parser.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    wanted = set(args.only or ["x11", "sway"])
    existing: dict[str, Any] = {}
    manifest_path = RAW / "manifest.json"
    if manifest_path.exists():
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8")).get("runs", {})
        except Exception:
            existing = {}
    for key in wanted:
        existing.pop({"x11": "mousepad-x11", "sway": "mousepad-wayland-sway"}[key], None)
    manifest: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "project": "hybrid-ui-agent",
        "subject": "real installed Mousepad 0.6.1 desktop text editor — no harness, no browser",
        "note": "Every frame, text-buffer value and disk state below came from the real Mousepad app under an isolated display.",
        "runs": existing,
    }
    if "x11" in wanted:
        manifest["runs"]["mousepad-x11"] = run_x11()
    if "sway" in wanted:
        manifest["runs"]["mousepad-wayland-sway"] = run_sway()
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        "ok": True,
        "runs": {
            k: {
                "app": v["app"],
                "steps": len(v["steps"]),
                "final_chars": v["state_final"]["buffer_chars"],
                "disk_matches": v["final_disk_matches_expected"],
                "buffer_matches": v["buffer_matches_expected"],
                "frame": [v["frame_width"], v["frame_height"]],
            }
            for k, v in manifest["runs"].items()
        },
        "manifest": str(manifest_path),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
