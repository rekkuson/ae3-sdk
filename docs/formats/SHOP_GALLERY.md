# Shop gallery pictures

The pictures sold in the shop and shown in the gallery are not `.tm2` files or
PCK members, so a TIM2/PCK scan does not find them. They are in a packfile, and
separate tables link each picture to its item and title. Paths and counts below
are from the US disc (`SCUS_975.01`).

| file in `debug/us/etc/shop/` | contents |
|---|---|
| `itemdata.bin` | packfile: 190 compressed slots, one 512x448 TIM2 each |
| `items.bin.sz` | every shop item, in slot order |
| `itemtext.bin.sz` | item titles and captions |

The gallery's puzzle boards are separate. They are ordinary TIM2 members of
`ui_gallery.pck.sz`.

## 1. Archive

A `packfile` (CONTAINERS.md §1) with one TIM2 in each slot.

TIM2 names (`ui_galpic_zako01`) do not identify the item. The `secret` pictures
are out of order: slot 80 holds `ui_galpic_secret13`, but belongs to `secret_1`.

## 2. Item table

`items.bin` has 0x30-byte records. These fields are used:

```
+0x00  char[16] item key    "enemy_1"
+0x10  char[8]  kind        "PLOTZKB"
+0x28  u32      hint page count (hints only)
```

Walk the records in order. Each picture item takes the next slots:

| kind | key | category | items | slots |
|---|---|---|---|---|
| `PLOTZKB` | `enemy_N` | enemies | 30 | 1 each |
| `PLOTSET` | `setup_N` | character art | 30 | 1 each |
| `PLOTDUT` | `doubt_N` | "weird photos" | 20 | 1 each |
| `PLOTSRT` | `secret_N` | scene photos | 30 | 1 each |
| `HINTHINT` | `hint_N` | illustrated hints | 20 | 4 each |

Other kinds (music, movies, text and minigames) take no slots.

A hint always reserves four slots. Slots past its page count hold a filler
picture. That leaves 151 usable entries, made from 144 distinct TIM2 names,
because eight hints share `ui_galpic_map000`.

Checks: 30+30+20+30+20*4 = 190, the archive's slot count, and for all 20 hints
the page count equals the number of pages that have text.

## 3. Text table

All 293 text tables on the disc use this container: menus, monkey names and
notes, fortunes, credits and more. `itemtext.bin` is one, and so are the FMV
subtitle `.bin` files
(FMV.md), which are the case where every string has exactly three segments.

```
+0x00  u32 magic 0x72312487, u32 count
+0x08  u64 offsets of: names, index, segments, text

names     count x 0x28: char[32] name, u32 1, u32 offset into index
index     { u32 segment count, u32 offset into segments }
segments  { u32 type, u32 value }
text      NUL-terminated UTF-8
```

Type 1 is text, and its value is an offset into the text section. Type 4 is a
`0xRRGGBB` colour for the text after it. Type 5 also appears in other shop
tables and is not interpreted. Joining an entry's type 1 segments gives its
plain text.

An item's title is stored under its key. Its caption is under `<key>_text`, and
hint pages 2 to 4 are under `<key>_text_1` to `<key>_text_3`.

## Tools

- `ae3 text --data DATA.BIN --out DIR` writes every text table as TSV.
- `ae3 gallery --data DATA.BIN --out DIR` writes PNGs and a `GALLERY.tsv` index.
- `@ae3/extract` exports `locateShopGalleries` and `readShopGallery`.
