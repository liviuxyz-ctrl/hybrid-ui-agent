#!/usr/bin/env python3
"""Minimal XWD (X Window Dump) -> PNG decoder using only Pillow.

Pillow has no XWD reader; xwd -id <window> works on WSLg XWayland but xwd -root fails
BadMatch, and Pillow's ImageGrab also fails (it does XGetImage on the root). This module
decodes the per-window XWD dump so the X11 screenshot fallback works.

Supports the ZPixmap TrueColor 24/32-bit dumps xwd produces here. Usage:
    python3 xwd_to_png.py in.xwd out.png
"""
import struct
import sys

from PIL import Image

HDR_FMT = ">25I"
HDR_SIZE = struct.calcsize(HDR_FMT)  # 100


def load_xwd(path):
    with open(path, "rb") as fh:
        blob = fh.read()
    if len(blob) < HDR_SIZE:
        raise ValueError("file too short for XWD header (%d bytes)" % len(blob))
    (header_size, version, pixmap_format, depth, width, height, xoffset, byte_order,
     bitmap_unit, bitmap_bit_order, bitmap_pad, bpp, bytes_per_line, visual_class,
     red_mask, green_mask, blue_mask, bits_per_rgb, colormap_entries, ncolors,
     window_width, window_height, window_x, window_y, window_bdrwidth) = struct.unpack(HDR_FMT, blob[:HDR_SIZE])
    if version not in (6, 7):
        raise ValueError("unsupported XWD version %d" % version)
    if pixmap_format != 2:
        raise ValueError("unsupported XWD pixmap_format %d (only ZPixmap=2)" % pixmap_format)
    if visual_class != 4:  # TrueColor
        raise ValueError("unsupported XWD visual_class %d (only TrueColor=4)" % visual_class)
    if bpp not in (24, 32):
        raise ValueError("unsupported XWD bits_per_pixel %d" % bpp)
    data_off = header_size + ncolors * 12
    if data_off + height * bytes_per_line > len(blob):
        raise ValueError("XWD pixel data truncated: need %d, have %d" % (
            data_off + height * bytes_per_line, len(blob)))
    # xwd writes a 32-bit word per pixel for 24-bit TrueColor; byte order tells us how to read it.
    if byte_order == 0:  # LSBFirst
        raw_mode = "BGRX" if bpp == 32 else "BGR"
    else:  # MSBFirst
        raw_mode = "XRGB" if bpp == 32 else "RGB"
    rows = []
    for y in range(height):
        start = data_off + y * bytes_per_line
        row = blob[start:start + width * (bpp // 8)]
        rows.append(row)
    raw = b"".join(rows)
    im = Image.frombytes("RGB", (width, height), raw, "raw", raw_mode)
    im.info.update({"xwd": {"width": width, "height": height, "depth": depth, "bpp": bpp,
                             "byte_order": byte_order, "window_x": window_x, "window_y": window_y,
                             "window_name": blob[HDR_SIZE:header_size].split(b"\0", 1)[0].decode("utf-8", "replace"),
                             "bytes_per_line": bytes_per_line}})
    return im


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        raise SystemExit(2)
    im = load_xwd(sys.argv[1])
    im.save(sys.argv[2])
    print("saved", sys.argv[2], im.size, im.info.get("xwd"))


if __name__ == "__main__":
    main()
