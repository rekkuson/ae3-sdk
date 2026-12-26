# Nested containers

DATA.BIN holds assets in several containers besides PCK (DATA_BIN.md §3). A scan
for `.tm2` files and PCK members does not reach any of them. Counts are from the
US disc (`SCUS_975.01`).

| container | files | members |
|---|---|---|
| `packfile` (`*.bin`) | 5 | pictures, IPC stills, movie-set data |
| `monkeybook` (`mpack_*.dat`) | 2 | one set of assets per monkey, 563 monkeys |
| cutscene (`demo/*.rdi`) | 23 | 1133 textures, 56 models, 23 Lua chunks |
| effect textures (`*.eft.sz`) | 178 | 2994 TIM2 |
| effect definitions (`*.eff.sz`) | 178 | 4598 XML documents |

`ae3 extract` writes the original file and puts its members in `<file>.d/`, with
a `MEMBERS.tsv` table. In `@ae3/extract`, `readNestedAssets` returns the same
members.

## 1. `packfile` and `monkeybook`

Both have the same 0x40-byte header and fixed-size slots:

```
+0x00  char[16] magic
+0x10  u32 slot count
+0x14  u32 expanded slot size
+0x18  u32 stored slot size, or 0 when slots are not compressed
```

A compressed slot is an `.sz` stream (DATA_BIN.md §2) with its byte length in
the first word of the slot's last 16 bytes. An expanded slot holds members of
`{ char[4] kind, u32 size, u64 0, char[32] name, payload }`, closed by `end\0`.
In a `monkeybook`, each member header is aligned to 16 bytes.

| packfile | slots | each slot |
|---|---|---|
| `etc/shop/itemdata.bin` | 190 | a gallery picture (SHOP_GALLERY.md) |
| `etc/monkeybook/viewer/stage_tm2.bin` | 27 | a 512x448 stage picture |
| `etc/warpgate/str/stages.bin` | 28 | 8 IPC previews and a TIM2 title |
| `cinema/static/str/studio_sel.bin` | 21 | screen and floor textures |
| `cinema/static/str/cinema_data.bin` | 22 | a `bin` table, not interpreted |

`mpack_book.dat` and `mpack_lite.dat` use the same slot number for the same
monkey, which is `idx` in `monkeydb.xml`. The `lite` slots have only the models
and textures. Member kinds:

| kind | contents |
|---|---|
| `pts` | `I3D_BIN` model of one body part; written as `.i3d` |
| `tm2` | texture |
| `anm` | `I3D_I3M` animation (`_book`, `_fortune`); written as `.i3m` |
| `ipc` | 512x448 background picture (§4) |
| `xml` | viewer options |

## 2. Cutscenes (`.rdi`)

A list of chunks. `size` counts the whole chunk:

```
{ u16 tag, u16 size, ... }
```

Asset chunks are too large for that field, so they store `size` 0 and their own
length. `pad` aligns the data to 16 bytes:

```
0x8003 model, 0x8004 texture
    { u16 tag, u16 0, char[32] name, u32 pad, u32 length, u8[pad], data }
0x8008 Lua 5.0 bytecode
    { u16 tag, u16 size, u32 0, u32 length, data }
```

The remaining tags name the actors, bones, effects and lights in the scene, or
hold keyframes for them. They are walked for their size but not interpreted. The
chunk list accounts for every byte of all 23 files, except for a tail of less
than 8 bytes.

## 3. Effects (`.eft`, `.eff`)

Sizes are decimal text.

```
.eft   { name\0, size\0, zero padding to 16, TIM2 } ... \0
.eff   "B\0" { size\0, name\0, XML\0 } ... \0
```

In `.eff`, `size` does not count the NUL after the XML. Two `.eft` files are
empty.

## 4. IPC stills (`.ipc`)

One IPU (MPEG-2 intra) frame behind a 16-byte header:

```
+0x00  "ipc\0"
+0x04  u16 version, u16 format, u16 width, u16 height
+0x0c  u16 control        low byte = IPU flags
+0x0e  u16 payload size in 16-byte units
+0x10  frame data, closed by 00 00 01 b0, zero-padded
```

Macroblocks are stored in columns: top to bottom, then left to right. IPU
decoders such as ffmpeg's write them in rows without reporting an error, so the
16x16 blocks have to be moved afterwards.

## 5. Fonts (`.apefnt`)

```
+0x00  char[32] name, char[16] character set
+0x40  u32 page width, u32 page height, u32 page count
+0x80  page count x { u32 offset, u32 size }
```

Offsets are relative to the end of the table. Each page is an `.sz` stream of
1-bit pixels, lowest bit first, where 0 is ink. Glyph metrics are not decoded.
