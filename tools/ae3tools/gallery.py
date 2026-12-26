#!/usr/bin/env python3
"""Extract the shop's gallery pictures as PNGs, with their in-game titles.

  etc/shop/itemdata.bin      packfile, one TIM2 per slot
  etc/shop/items.bin.sz      shop items; assigns slots in record order
  etc/shop/itemtext.bin.sz   item titles and captions

See docs/formats/SHOP_GALLERY.md. Writes one PNG per distinct picture and a GALLERY.tsv
that lists every item and page, because some hints share a picture.

LEGAL: the pictures are Sony's. Personal study only; do not redistribute them.

Usage:
  ae3 gallery --data DATA.BIN --out extracted/gallery
"""
import argparse
import csv
import os
import struct
import sys
import zlib

from . import packfile
from .vfiparse import SECTOR, Vfi

ARCHIVE = "etc/shop/itemdata.bin"
ITEM_SIZE = 0x30
HINT_PAGES = 4      # slots reserved per hint, whether or not it uses them all
CATEGORIES = {"PLOTZKB": "enemy", "PLOTSET": "setup", "PLOTDUT": "doubt",
              "PLOTSRT": "secret", "HINTHINT": "hint"}
TEXT_MAGIC = 0x72312487


def _cstr(b, off, size=None):
    end = b.index(b"\0", off) if size is None else off + size
    return b[off:end].split(b"\0", 1)[0].decode("utf-8")


def parse_text(b):
    """Text table -> {name: plain text}. Non-text segments (styling) are dropped."""
    magic, count = struct.unpack_from("<2I", b, 0)
    if magic != TEXT_MAGIC:
        raise ValueError(f"bad text table magic 0x{magic:08x}")
    names, index, segments, text = struct.unpack_from("<I4xI4xI4xI", b, 8)
    out = {}
    for i in range(count):
        rec = names + i * 0x28
        run, = struct.unpack_from("<I", b, rec + 0x24)
        n, first = struct.unpack_from("<2I", b, index + run)
        value = ""
        for j in range(n):
            kind, arg = struct.unpack_from("<2I", b, segments + first + j * 8)
            if kind == 1:
                value += _cstr(b, text + arg)
        out[_cstr(b, rec, 0x20)] = value
    return out


def assign_slots(items, slot_count):
    """Yield (slot, item, category, page) for every picture the game can show."""
    if len(items) % ITEM_SIZE:
        raise ValueError(f"items.bin size {len(items)} is not a whole number of items")
    out, slot = [], 0
    for off in range(0, len(items), ITEM_SIZE):
        category = CATEGORIES.get(items[off + 0x10:off + 0x18].split(b"\0", 1)[0]
                                  .decode("ascii", "replace"))
        if category is None:
            continue
        item = _cstr(items, off, 0x10)
        reserved = pages = 1
        if category == "hint":
            reserved = HINT_PAGES
            pages, = struct.unpack_from("<I", items, off + 0x28)
        if pages > reserved:
            raise ValueError(f"{item} has {pages} pages, expected at most {reserved}")
        out += [(slot + page, item, category, page) for page in range(pages)]
        slot += reserved
    if slot != slot_count:
        raise ValueError(f"items describe {slot} pictures, archive has {slot_count}")
    return out


def read_gallery(archive, items, text):
    """Return one dict per gallery picture. `items` and `text` are inflated."""
    slots = packfile.read(archive, ARCHIVE)
    strings = parse_text(text)
    out = []
    for slot, item, category, page in assign_slots(items, len(slots)):
        if len(slots[slot]) != 1 or slots[slot][0][0] != "tm2":
            raise ValueError(f"slot {slot} is not a single TIM2")
        _, name, data = slots[slot][0]
        out.append(dict(slot=slot, item=item, category=category, page=page, name=name,
                        title=strings.get(item, ""),
                        caption=strings.get(f"{item}_text" + (f"_{page}" if page else ""),
                                            ""),
                        data=data))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Extract the shop gallery pictures to PNG, plus a GALLERY.tsv index.")
    ap.add_argument("--data", required=True, metavar="DATA_BIN",
                    help="path to DATA.BIN (on the game disc)")
    ap.add_argument("--out", default="extracted/gallery")
    args = ap.parse_args()

    from . import tm2       # needs Pillow
    from .vfiextract import safe_member

    with open(args.data, "rb") as f:
        vfi = Vfi(f)
        files = {vfi.full_path(e): e for e in vfi.entries()}

        def load(path):
            if path not in files:
                raise SystemExit(f"{path} is missing from {args.data}")
            f.seek(files[path]["sector"] * SECTOR)
            blob = f.read(files[path]["size"])
            return zlib.decompress(blob[4:], -15) if path.endswith(".sz") else blob

        archives = [p for p in files if p.endswith("/" + ARCHIVE)]
        if not archives:
            raise SystemExit(f"no {ARCHIVE} in {args.data}")
        for path in archives:
            shop = path[:path.rindex("/") + 1]
            pictures = read_gallery(load(path), load(shop + "items.bin.sz"),
                                    load(shop + "itemtext.bin.sz"))
            # Keep the disc's directories: a PAL disc has one gallery per language.
            out = os.path.join(args.out, shop)
            os.makedirs(out, exist_ok=True)
            written = {}
            with open(os.path.join(out, "GALLERY.tsv"), "w", encoding="utf-8",
                      newline="") as g:
                rows = csv.writer(g, delimiter="\t", lineterminator="\n")
                rows.writerow(["slot", "file", "item", "category", "page",
                               "title", "caption"])
                for p in pictures:
                    fname = safe_member(p["name"]) + ".png"
                    if fname not in written:
                        tm2.to_image(tm2.read(p["data"], p["name"])[0]).save(
                            os.path.join(out, fname))
                        written[fname] = p["data"]
                    elif written[fname] != p["data"]:
                        raise ValueError(f"two different pictures are named {p['name']}")
                    rows.writerow([p["slot"], fname, p["item"], p["category"],
                                   p["page"] + 1, " ".join(p["title"].split()),
                                   " ".join(p["caption"].split())])
            print(f"{path}: {len(pictures)} gallery entries, "
                  f"{len(written)} PNGs -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
