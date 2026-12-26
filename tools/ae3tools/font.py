#!/usr/bin/env python3
"""Bitmap fonts (.apefnt) -> one PNG per glyph page.

  +0x40  u32 page width, u32 page height, u32 page count
  +0x80  page count x { u32 offset, u32 size }, offsets relative to the end of this table
         pages: .sz streams of 1-bit pixels, lowest bit first, 0 = ink

PNGs are white ink on transparent. Glyph metrics are not decoded.
"""
import argparse
import os
import struct
import sys
import zlib

from PIL import Image

from .i3d import dest_paths

PAGE_TABLE = 0x80


def pages(blob):
    """Return the glyph pages as white-on-transparent images."""
    w, h, count = struct.unpack_from("<3I", blob, 0x40)
    base = PAGE_TABLE + count * 8
    out = []
    for i in range(count):
        off, size = struct.unpack_from("<2I", blob, PAGE_TABLE + i * 8)
        bits = zlib.decompress(blob[base + off + 4:base + off + size], -15)
        if len(bits) * 8 != w * h:
            raise ValueError(f"page {i} is {len(bits)} bytes, expected {w}x{h} bits")
        ink = Image.frombytes("1", (w, h), bits, "raw", "1;IR").convert("L")
        img = Image.new("RGBA", (w, h), (255, 255, 255, 0))
        img.putalpha(ink)
        out.append(img)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Convert .apefnt font pages to PNG")
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--out", default="extracted/png")
    args = ap.parse_args()

    for src, dst in zip(args.files, dest_paths(args.files, args.out, "")):
        with open(src, "rb") as f:
            images = pages(f.read())
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        for i, img in enumerate(images):
            img.save(f"{dst}_{i:02d}.png")
        print(f"{src}: {len(images)} pages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
