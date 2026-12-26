#!/usr/bin/env python3
"""Dump the game's text tables (menus, monkey names, fortunes, credits, ...) as TSV.

  +0x00  u32 magic 0x72312487, u32 count
  +0x08  u64 offsets of: names, index, segments, text
  names     count x 0x28 : char[32] name, u32 1, u32 -> index
  index     { u32 segment count, u32 -> segments }
  segments  { u32 type, u32 value }; type 1 is text, the rest is styling
  text      NUL-terminated UTF-8

See docs/formats/SHOP_GALLERY.md §3. The FMV subtitle .bin files are the same format;
sbt2srt.py joins those to their timings.

LEGAL: the text is Sony's. Personal study only; do not redistribute it.

Usage:
  ae3 text --data DATA.BIN --out extracted/text
"""
import argparse
import csv
import os
import struct
import sys
import zlib

from .vfiparse import SECTOR, Vfi

MAGIC = 0x72312487


def _cstr(b, off, size=None):
    end = b.index(b"\0", off) if size is None else off + size
    return b[off:end].split(b"\0", 1)[0].decode("utf-8")


def parse(b):
    """Text table -> [(name, plain text), ...]. Names can repeat."""
    magic, count = struct.unpack_from("<2I", b, 0)
    if magic != MAGIC:
        raise ValueError(f"bad text table magic 0x{magic:08x}")
    names, index, segments, text = struct.unpack_from("<I4xI4xI4xI", b, 8)
    out = []
    for i in range(count):
        rec = names + i * 0x28
        run, = struct.unpack_from("<I", b, rec + 0x24)
        n, first = struct.unpack_from("<2I", b, index + run)
        value = ""
        for j in range(n):
            kind, arg = struct.unpack_from("<2I", b, segments + first + j * 8)
            if kind == 1:
                value += _cstr(b, text + arg)
        out.append((_cstr(b, rec, 0x20), value))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Dump every text table in DATA.BIN as TSV.")
    ap.add_argument("--data", required=True, metavar="DATA_BIN",
                    help="path to DATA.BIN (on the game disc)")
    ap.add_argument("--out", default="extracted/text")
    args = ap.parse_args()

    tables = strings = 0
    with open(args.data, "rb") as f:
        vfi = Vfi(f)
        for entry in vfi.entries():
            path = vfi.full_path(entry)
            stem = path.removesuffix(".sz")
            if not stem.endswith(".bin"):
                continue
            f.seek(entry["sector"] * SECTOR)
            blob = f.read(entry["size"])
            if path.endswith(".sz"):
                blob = zlib.decompress(blob[4:], -15)
            if blob[:4] != struct.pack("<I", MAGIC):
                continue
            rows = parse(blob)
            dest = os.path.join(args.out, stem[:-4] + ".tsv")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "w", encoding="utf-8", newline="") as g:
                out = csv.writer(g, delimiter="\t", lineterminator="\n")
                out.writerow(["name", "text"])
                out.writerows((name, text.replace("\n", "\\n")) for name, text in rows)
            tables += 1
            strings += len(rows)
    print(f"wrote {strings} strings from {tables} text tables -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
