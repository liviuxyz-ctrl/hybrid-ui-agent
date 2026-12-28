"""Minimal XWD → Pillow decoder for per-window X11 screenshots.

WSLg's XWayland root refuses XGetImage (BadMatch), so Pillow ImageGrab and
`xwd -root` fail there. `xwd -id <window>` works, and this decoder turns its
ZPixmap TrueColor 24/32-bit dump into pixels without ImageMagick.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

from PIL import Image  # type: ignore

HDR_FMT = ">25I"
HDR_SIZE = struct.calcsize(HDR_FMT)


def load_xwd(path: str | Path) -> Image.Image:
    blob = Path(path).read_bytes()
    if len(blob) < HDR_SIZE:
        raise ValueError(f"file too short for XWD header ({len(blob)} bytes)")
    (
        header_size,
        version,
        pixmap_format,
        depth,
        width,
        height,
        xoffset,
        byte_order,
        bitmap_unit,
        bitmap_bit_order,
        bitmap_pad,
        bpp,
        bytes_per_line,
        visual_class,
        red_mask,
        green_mask,
        blue_mask,
        bits_per_rgb,
        colormap_entries,
        ncolors,
        window_width,
        window_height,
        window_x,
        window_y,
        window_bdrwidth,
    ) = struct.unpack(HDR_FMT, blob[:HDR_SIZE])
    if version not in (6, 7):
        raise ValueError(f"unsupported XWD version {version}")
    if pixmap_format != 2:
        raise ValueError(f"unsupported XWD pixmap_format {pixmap_format} (only ZPixmap=2)")
    if visual_class != 4:
        raise ValueError(f"unsupported XWD visual_class {visual_class} (only TrueColor=4)")
    if bpp not in (24, 32):
        raise ValueError(f"unsupported XWD bits_per_pixel {bpp}")
    data_off = header_size + ncolors * 12
    if data_off + height * bytes_per_line > len(blob):
        raise ValueError(
            f"XWD pixel data truncated: need {data_off + height * bytes_per_line}, have {len(blob)}"
        )
    if byte_order == 0:  # LSBFirst
        raw_mode = "BGRX" if bpp == 32 else "BGR"
    else:  # MSBFirst
        raw_mode = "XRGB" if bpp == 32 else "RGB"
    step = bpp // 8
    rows = [blob[data_off + y * bytes_per_line : data_off + y * bytes_per_line + width * step] for y in range(height)]
    image = Image.frombytes("RGB", (width, height), b"".join(rows), "raw", raw_mode)
    name_raw = blob[HDR_SIZE:header_size].split(b"\0", 1)[0]
    image.info["xwd"] = {
        "width": width,
        "height": height,
        "depth": depth,
        "bpp": bpp,
        "byte_order": byte_order,
        "window_x": window_x,
        "window_y": window_y,
        "window_name": name_raw.decode("utf-8", "replace"),
        "bytes_per_line": bytes_per_line,
    }
    return image
