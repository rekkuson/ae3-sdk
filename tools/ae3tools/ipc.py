#!/usr/bin/env python3
"""IPC still pictures (.ipc) -> PNG: stage previews and monkey book backgrounds.

  +0x00  "ipc\\0"
  +0x04  u16 version, u16 format, u16 width, u16 height
  +0x0c  u16 control        low byte = IPU flags
  +0x0e  u16 payload size in 16-byte units
  +0x10  one IPU frame, closed by 00 00 01 b0, zero-padded

ffmpeg decodes IPU video but does not know this header, so the frame is rewrapped as the
one-frame `ipum` file it does know. extract-web/src/ipc.ts builds the same bytes.

MACROBLOCKS ARE STORED IN COLUMNS, top to bottom and then left to right. ffmpeg lays them
out in rows and reports no error, so an unsorted picture is scrambled 16x16 tiles.
"""
import argparse
import os
import struct
import subprocess
import sys

from PIL import Image

from .i3d import dest_paths

MB = 16
FRAME_END = b"\0\0\1\xb0"


def to_ipum(blob, path="?"):
    if blob[:4] != b"ipc\0":
        raise ValueError(f"{path}: not an IPC picture")
    _version, _format, w, h, control, qwords = struct.unpack_from("<6H", blob, 4)
    if len(blob) != 0x10 + qwords * 16:
        raise ValueError(f"{path}: size {len(blob)} != 0x10 + {qwords}*16")
    end = blob.rfind(FRAME_END) + len(FRAME_END)
    if end < 0x10 + len(FRAME_END) or any(blob[end:]):
        raise ValueError(f"{path}: bad IPU frame end")
    frame = bytes([control & 0xFF]) + blob[0x10:end]
    return struct.pack("<4sI2HI", b"ipum", 0x10 + len(frame), w, h, 1) + frame


def to_image(blob, path="?"):
    ipum = to_ipum(blob, path)
    w, h = struct.unpack_from("<2H", ipum, 8)
    if w % MB or h % MB:
        raise ValueError(f"{path}: {w}x{h} is not a whole number of macroblocks")
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "ipu", "-i", "pipe:0", "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        input=ipum, capture_output=True)
    if result.returncode or result.stderr or len(result.stdout) != w * h * 3:
        raise ValueError(f"{path}: {result.stderr.decode(errors='replace').strip()}")
    rows = Image.frombytes("RGB", (w, h), result.stdout)
    img = Image.new("RGB", (w, h))
    across, down = w // MB, h // MB
    for i in range(across * down):
        x, y = i % across * MB, i // across * MB
        img.paste(rows.crop((x, y, x + MB, y + MB)), (i // down * MB, i % down * MB))
    return img


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Convert .ipc still pictures to PNG (needs ffmpeg and Pillow)")
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--out", default="extracted/png")
    args = ap.parse_args()

    ok = fail = 0
    for src, dst in zip(args.files, dest_paths(args.files, args.out, ".png")):
        try:
            with open(src, "rb") as f:
                img = to_image(f.read(), src)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            img.save(dst)
            ok += 1
        except ValueError as e:
            fail += 1
            print(f"FAIL {src}: {e}")
    print(f"{ok}/{ok + fail} converted -> {args.out}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
