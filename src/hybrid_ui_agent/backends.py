"""Optional pixel/keyboard fallback for X11 and Wayland.

AT-SPI semantic actions do not need this module. These backends are the
"pixels/input" side of the hybrid: an explicit, policy-gated fallback when a
control has no usable accessibility action.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Literal


class BackendUnavailable(RuntimeError):
    """The requested display backend or helper tool is unavailable here."""


class InputBackendError(RuntimeError):
    """An external input/capture helper failed."""


@dataclass(slots=True)
class CapturedImage:
    data: bytes
    width: int
    height: int
    source: str
    origin_x: int | None = None
    origin_y: int | None = None
    window_id: str | None = None


def _need(tool: str) -> str:
    found = shutil.which(tool)
    if not found:
        raise BackendUnavailable(f"required helper {tool!r} is not installed")
    return found


def _run(argv: list[str], *, timeout: float = 20.0, input_bytes: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            argv,
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InputBackendError(f"helper timed out: {argv[0]}") from exc


def _ok(result: subprocess.CompletedProcess[bytes], label: str) -> None:
    if result.returncode != 0:
        err = result.stderr.decode("utf-8", "replace").strip()[:300]
        raise InputBackendError(f"{label} failed (exit {result.returncode}): {err}")


def _png_size(data: bytes) -> tuple[int, int]:
    from PIL import Image  # type: ignore

    with Image.open(io.BytesIO(data)) as image:
        return image.size


class X11Backend:
    """Real X11 capture + synthetic input using Pillow and xdotool."""

    name = "x11"

    def __init__(self) -> None:
        if not os.environ.get("DISPLAY"):
            raise BackendUnavailable("DISPLAY is not set")

    def available(self) -> list[str]:
        missing: list[str] = []
        for tool in ("xdotool",):
            if shutil.which(tool) is None:
                missing.append(tool)
        try:
            import PIL.ImageGrab  # noqa: F401
        except Exception:
            missing.append("python3-pil")
        return missing

    def _window_ids(self, *, window_name: str | None, window_pid: int | None) -> list[str]:
        args = [_need("xdotool"), "search", "--onlyvisible"]
        if window_pid is not None:
            args += ["--pid", str(int(window_pid))]
        elif window_name:
            args += ["--name", re.escape(window_name)]
        else:
            return []
        result = _run(args, timeout=10.0)
        ids = [line.strip() for line in result.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
        if window_pid is not None and window_name:
            # A PID can own transient helper windows; filter by exact title.
            keep: list[str] = []
            for wid in ids:
                try:
                    title = _run([_need("xdotool"), "getwindowname", wid], timeout=5.0).stdout.decode("utf-8", "replace").strip()
                except Exception:
                    continue
                if title == window_name:
                    keep.append(wid)
            ids = keep
        return ids

    def _capture_window(self, window_id: str) -> CapturedImage:
        from pathlib import Path

        from .xwd import load_xwd

        fd, raw_path = tempfile.mkstemp(prefix="hybrid-agent-", suffix=".xwd")
        os.close(fd)
        try:
            result = _run([_need("xwd"), "-id", str(window_id), "-silent", "-out", raw_path], timeout=20.0)
            _ok(result, "xwd")
            image = load_xwd(raw_path)
            about = image.info.get("xwd", {})
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            return CapturedImage(
                data=buffer.getvalue(),
                width=int(image.width),
                height=int(image.height),
                source=f"xwd -id {window_id} (X11 per-window; WSLg-compatible)",
                origin_x=int(about["window_x"]) if "window_x" in about else None,
                origin_y=int(about["window_y"]) if "window_y" in about else None,
                window_id=str(window_id),
            )
        finally:
            Path(raw_path).unlink(missing_ok=True)

    def capture(self, *, window_name: str | None = None, window_pid: int | None = None) -> CapturedImage:
        """Capture X11 pixels.

        Prefer the specific AT-SPI active window because WSLg's XWayland root
        refuses full-screen XGetImage. Fall back to Pillow ImageGrab full screen
        on normal Xorg desktops when no target window is supplied.
        """
        if window_name or window_pid:
            ids = self._window_ids(window_name=window_name, window_pid=window_pid)
            if ids:
                try:
                    return self._capture_window(ids[-1])
                except Exception as per_window:
                    target_error = per_window
            else:
                target_error = BackendUnavailable(
                    f"no visible X11 window matched name={window_name!r} pid={window_pid!r}"
                )
            # Maybe Xorg supports full screen, but for a specific failed target do
            # not silently capture some other window.
            if isinstance(target_error, BackendUnavailable):
                raise target_error
        else:
            target_error = None
        try:
            from PIL import ImageGrab  # type: ignore

            image = ImageGrab.grab(xdisplay=os.environ.get("DISPLAY"))
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            data = buffer.getvalue()
            width, height = image.size
            return CapturedImage(
                data=data,
                width=int(width),
                height=int(height),
                source="Pillow.ImageGrab(X11 full screen)",
                origin_x=0,
                origin_y=0,
            )
        except Exception as exc:
            if target_error is not None:
                raise target_error from exc
            raise BackendUnavailable(f"X11 screenshot failed: {type(exc).__name__}: {exc}") from exc

    def _focus_window(self, window_name: str | None, window_pid: int | None) -> str | None:
        """Focus/raise the target X11 window when WSLg has no window manager."""
        if not window_name and window_pid is None:
            return None
        ids = self._window_ids(window_name=window_name, window_pid=window_pid)
        if not ids:
            return None
        wid = ids[-1]
        # WSLg's Weston has no EWMH window manager; XSetInputFocus via
        # windowfocus is still accepted. windowraise helps when windows overlap.
        _run([_need("xdotool"), "windowfocus", "--sync", wid], timeout=8.0)
        _run([_need("xdotool"), "windowraise", wid], timeout=8.0)
        return wid

    def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        *,
        window_name: str | None = None,
        window_pid: int | None = None,
    ) -> None:
        button_id = {"left": "1", "middle": "2", "right": "3"}.get(button)
        if button_id is None:
            raise ValueError(f"unsupported mouse button: {button!r}")
        self._focus_window(window_name, window_pid)
        # WSLg's XWayland needs a moment after focus/pointer movement before a
        # synthetic button press is delivered; observed empirically (direct
        # immediate click was dropped, delayed mousedown/up registered).
        # Do NOT use `mousemove --sync` on WSLg: it can block until timeout even
        # though the pointer already moved. Separate calls also guarantee that
        # mouseup is attempted if anything between press and release fails.
        tool = _need("xdotool")
        moved = _run([tool, "mousemove", str(int(x)), str(int(y))], timeout=4.0)
        _ok(moved, "xdotool mousemove")
        time.sleep(0.18)
        pressed = _run([tool, "mousedown", button_id], timeout=4.0)
        try:
            _ok(pressed, "xdotool mousedown")
            time.sleep(0.10)
        finally:
            released = _run([tool, "mouseup", button_id], timeout=4.0)
        _ok(released, "xdotool mouseup")

    def type_text(
        self,
        text: str,
        *,
        window_name: str | None = None,
        window_pid: int | None = None,
    ) -> None:
        if not text:
            return
        self._focus_window(window_name, window_pid)
        result = _run([_need("xdotool"), "type", "--delay", "5", "--", text])
        _ok(result, "xdotool type")

    def key(
        self,
        keys: str,
        *,
        window_name: str | None = None,
        window_pid: int | None = None,
    ) -> None:
        if not keys.strip():
            raise ValueError("key requires a key name")
        self._focus_window(window_name, window_pid)
        # xdotool accepts several key sequences as separate argv items. Splitting
        # a whitespace-separated string lets a plan send e.g. "Return Return".
        sequences = keys.split()
        result = _run([_need("xdotool"), "key", "--clearmodifiers", *sequences])
        _ok(result, "xdotool key")


class WaylandBackend:
    """Wayland-native capture/input where supported helpers exist.

    `grim` and `wtype` rely on compositor protocols. They work on some
    wlroots-based compositors (Sway/Hyprland/river), not necessarily Weston or
    GNOME. Unsupported operations raise BackendUnavailable rather than
    silently falling back to X11 (which cannot see a native Wayland window).
    """

    name = "wayland"

    def __init__(self) -> None:
        if not os.environ.get("WAYLAND_DISPLAY"):
            raise BackendUnavailable("WAYLAND_DISPLAY is not set")
        if not os.environ.get("XDG_RUNTIME_DIR"):
            raise BackendUnavailable("XDG_RUNTIME_DIR is not set")

    def available(self) -> list[str]:
        # Capture and typing are independently optional. Clicking via ydotool is
        # deliberately not auto-enabled unless explicitly probed by the operator.
        missing: list[str] = []
        if shutil.which("grim") is None:
            missing.append("grim")
        if shutil.which("wtype") is None:
            missing.append("wtype")
        return missing

    def capture(self, *, window_name: str | None = None, window_pid: int | None = None) -> CapturedImage:
        result = _run([_need("grim"), "-t", "png", "-"], timeout=20.0)
        _ok(result, "grim")
        data = result.stdout
        if not data:
            raise InputBackendError("grim returned no image bytes")
        width, height = _png_size(data)
        return CapturedImage(data=data, width=width, height=height, source="grim (Wayland)")

    def type_text(self, text: str, *, window_name: str | None = None, window_pid: int | None = None) -> None:
        if not text:
            return
        # Let the compositor's virtual-keyboard seat settle before the first
        # character; without this WSLg/Sway dropped the first key in probes.
        result = _run([_need("wtype"), "-s", "250", "--", text])
        _ok(result, "wtype")

    def key(self, keys: str, *, window_name: str | None = None, window_pid: int | None = None) -> None:
        raise BackendUnavailable(
            "Wayland key chords are not verified in this prototype (wtype named-key probes "
            "did not alter the GTK entry on Sway); use AT-SPI actions or verify a compositor adapter first"
        )

    def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        *,
        window_name: str | None = None,
        window_pid: int | None = None,
    ) -> None:
        raise BackendUnavailable(
            "Wayland coordinate click needs a validated compositor backend "
            "(xdg-desktop-portal RemoteDesktop/libei or a proven virtual-pointer helper); "
            "this build fails closed instead of using X11 coordinates on a native Wayland window"
        )


DisplayName = Literal["x11", "wayland"]


def detect_backend(prefer: str | None = None) -> X11Backend | WaylandBackend:
    """Choose a display backend explicitly or from the environment.

    WSLg sets both DISPLAY and WAYLAND_DISPLAY, so for deterministic tests the
    caller should pass ``prefer="x11"`` or ``prefer="wayland"``.
    """
    choice = (prefer or "").lower()
    if choice in {"x11", "xorg"}:
        return X11Backend()
    if choice == "wayland":
        return WaylandBackend()
    if choice not in {"", "auto"}:
        raise ValueError("backend must be x11, wayland or auto")
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session == "wayland" or (os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY")):
        return WaylandBackend()
    if os.environ.get("DISPLAY"):
        return X11Backend()
    raise BackendUnavailable("no DISPLAY or WAYLAND_DISPLAY; not inside a graphical session")


def save_capture(image: CapturedImage, path: str) -> dict[str, object]:
    """Write bytes and return snapshot-safe metadata."""
    import hashlib
    from pathlib import Path

    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(image.data)
    return {
        "id": "screen-" + hashlib.sha256(image.data).hexdigest()[:12],
        "path": str(dest),
        "width": image.width,
        "height": image.height,
        "sha256": hashlib.sha256(image.data).hexdigest(),
        "format": "png",
        "source": image.source,
        "is_primary": False,
        "origin_x": image.origin_x,
        "origin_y": image.origin_y,
    }
