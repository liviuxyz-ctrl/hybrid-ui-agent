"""Command-line entry point for the real accessibility-first local agent."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .agent import HybridAgent, scripted_planner_from_file
from .atspi_observer import AtspiObserver, AtspiUnavailable
from .backends import BackendUnavailable, detect_backend
from .planner import OpenAICompatiblePlanner
from .policy import SafetyPolicy


def _emit(value: Any) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _make_backend(prefer: str | None, *, required: bool = False) -> Any:
    if prefer in (None, "none") and not required:
        return None
    try:
        return detect_backend(prefer or "auto")
    except BackendUnavailable:
        if required:
            raise
        return None


def cmd_doctor(args: argparse.Namespace) -> int:
    report: dict[str, Any] = {
        "version": __version__,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "env": {
            "DISPLAY": os.environ.get("DISPLAY"),
            "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY"),
            "XDG_SESSION_TYPE": os.environ.get("XDG_SESSION_TYPE"),
            "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR"),
            "DBUS_SESSION_BUS_ADDRESS": os.environ.get("DBUS_SESSION_BUS_ADDRESS"),
        },
        "tools": {name: shutil.which(name) for name in ("xdotool", "xwd", "grim", "wtype", "ydotool", "at-spi-bus-launcher")},
    }
    observer: AtspiObserver | None
    try:
        observer = AtspiObserver()
        desktop = observer._pyatspi.Registry.getDesktop(0)  # diagnostic only
        apps = []
        try:
            for i in range(int(desktop.childCount)):
                app = desktop.getChildAtIndex(i)
                if app is not None:
                    apps.append({"name": str(app.name), "pid": app.get_process_id()})
        except Exception as exc:
            report["atspi_desktop_error"] = f"{type(exc).__name__}: {exc}"
        report["atspi"] = {"available": True, "desktop_app_count": len(apps), "apps": apps}
    except Exception as exc:
        report["atspi"] = {"available": False, "error": f"{type(exc).__name__}: {exc}"}
        observer = None
    try:
        backend = _make_backend(args.display_backend, required=False)
        if backend is not None:
            missing = backend.available()
            report["backend"] = {"selected": backend.name, "available": not missing, "missing": missing}
            if args.probe_capture:
                try:
                    image = backend.capture()
                    report["capture"] = {"ok": True, "width": image.width, "height": image.height, "source": image.source}
                except Exception as exc:
                    report["capture"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        else:
            report["backend"] = {"selected": None, "note": "no display backend selected; pass --display-backend auto|x11|wayland"}
    except Exception as exc:
        report["backend"] = {"error": f"{type(exc).__name__}: {exc}"}
    _emit(report)
    return 0 if report.get("atspi", {}).get("available") else 1


def cmd_snapshot(args: argparse.Namespace) -> int:
    observer = AtspiObserver(max_nodes=args.max_nodes)
    backend = _make_backend(args.display_backend, required=bool(args.screenshot))
    agent = HybridAgent(observer=observer, backend=backend)
    try:
        snapshot = agent.observe(
            app_pid=args.app_pid,
            app_name=args.app_name,
            include_hidden=args.include_hidden,
            screenshot=bool(args.screenshot),
        )
    except AtspiUnavailable as exc:
        _emit({"type": "error", "error": f"{type(exc).__name__}: {exc}"})
        return 1
    data = snapshot.to_dict()
    if args.screenshot and snapshot.screenshot is not None:
        # Re-save to the exact requested path (the agent used its own capture dir).
        import hashlib

        requested = Path(args.screenshot)
        requested.parent.mkdir(parents=True, exist_ok=True)
        src = Path(snapshot.screenshot.path)
        if src.resolve() != requested.resolve():
            requested.write_bytes(src.read_bytes())
            src.unlink(missing_ok=True)
        snapshot.screenshot.path = str(requested.resolve())
        data["screenshot"] = snapshot.screenshot.to_dict()
    if args.output:
        Path(args.output).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _emit(data if not args.output else {"type": "ui.snapshot", "written": args.output, "snapshot_id": snapshot.id, "nodes": len(snapshot.nodes), "warnings": snapshot.warnings, "screenshot": data.get("screenshot")})
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    observer = AtspiObserver(max_nodes=args.max_nodes)
    backend = _make_backend(args.display_backend, required=args.allow_pixel_input or args.screenshot)
    if args.allow_pixel_input:
        policy = SafetyPolicy.with_pixel_fallback(
            allowed_apps=tuple(args.allowed_app or ()),
            allow_sensitive_controls=args.allow_sensitive_controls,
            max_text_length=args.max_text_length,
        )
    else:
        policy = SafetyPolicy(
            allowed_apps=frozenset(args.allowed_app or ()),
            allow_sensitive_controls=args.allow_sensitive_controls,
            max_text_length=args.max_text_length,
        )
    agent = HybridAgent(observer=observer, backend=backend, policy=policy, settle_s=args.settle_s, capture_dir=args.capture_dir)
    if args.model:
        planner = OpenAICompatiblePlanner(
            model=args.model,
            base_url=args.base_url,
            temperature=args.temperature,
            timeout_s=args.planner_timeout,
        )
        goal = args.goal or "Complete the user's goal using the visible UI."
    else:
        if not args.plan:
            _emit({"type": "error", "error": "provide --plan FILE or --model MODEL for the planner"})
            return 2
        try:
            planner = scripted_planner_from_file(args.plan)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            _emit({"type": "error", "error": f"invalid plan: {exc}"})
            return 2
        goal = args.goal or f"execute scripted plan {args.plan}"
    try:
        result = agent.run(
            goal,
            planner,
            max_steps=args.max_steps,
            app_pid=args.app_pid,
            app_name=args.app_name,
            include_hidden=args.include_hidden,
            screenshot=bool(args.screenshot),
            stop_on_error=not args.continue_on_error,
            trace_path=args.trace,
        )
    except Exception as exc:
        _emit({"type": "error", "error": f"{type(exc).__name__}: {exc}"})
        return 1
    _emit(result.to_dict())
    return 0 if result.success else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hybrid-ui-agent", description="Accessibility-first local Linux UI agent prototype (X11 + Wayland).")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="report AT-SPI, display backends, helper tools and optional capture health")
    p.add_argument("--display-backend", choices=["auto", "x11", "wayland", "none"], default="auto")
    p.add_argument("--probe-capture", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("snapshot", help="capture a real normalized AT-SPI snapshot")
    p.add_argument("--app-name")
    p.add_argument("--app-pid", type=int)
    p.add_argument("--include-hidden", action="store_true")
    p.add_argument("--max-nodes", type=int, default=2500)
    p.add_argument("--display-backend", choices=["auto", "x11", "wayland", "none"], default="none")
    p.add_argument("--screenshot", metavar="PATH", help="also capture a video-fallback screenshot")
    p.add_argument("--output", "-o", help="write snapshot JSON here instead of printing all nodes")
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("run", help="execute a scripted plan with real actions and verification")
    p.add_argument("--plan", help="JSON list of actions or {steps:[...]} with optional target_name/target_role")
    p.add_argument("--model", help="use a model name on an OpenAI-compatible local endpoint instead of --plan")
    p.add_argument("--base-url", default="http://127.0.0.1:11434/v1", help="OpenAI-compatible base URL for --model (default: local Ollama)")
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--planner-timeout", type=float, default=120.0)
    p.add_argument("--goal", default="")
    p.add_argument("--app-name")
    p.add_argument("--app-pid", type=int)
    p.add_argument("--allowed-app", action="append", help="restrict semantic actions to this app name (repeatable)")
    p.add_argument("--allow-pixel-input", action="store_true", help="opt into click/type_text/key fallback")
    p.add_argument("--allow-sensitive-controls", action="store_true")
    p.add_argument("--max-text-length", type=int, default=2000)
    p.add_argument("--include-hidden", action="store_true")
    p.add_argument("--screenshot", action="store_true", help="attach a video-fallback screenshot to each observation")
    p.add_argument("--capture-dir")
    p.add_argument("--display-backend", choices=["auto", "x11", "wayland", "none"], default="none")
    p.add_argument("--max-nodes", type=int, default=2500)
    p.add_argument("--max-steps", type=int, default=20)
    p.add_argument("--settle-s", type=float, default=0.35)
    p.add_argument("--continue-on-error", action="store_true")
    p.add_argument("--trace", metavar="PATH", help="write the full JSON run trace")
    p.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
