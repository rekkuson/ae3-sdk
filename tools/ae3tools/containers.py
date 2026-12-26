"""Members of the nested containers that are not PCKs. See docs/formats/CONTAINERS.md.

  packfile / monkeybook   slots of named members (packfile.py)
  .rdi                    real-time cutscene: Lua, textures, models, then keyframes
  .eft                    effect textures
  .eff                    effect definitions (XML)
"""
import struct

from . import packfile

# Member kind -> the extension we write. As with TYPE_EXT in vfiextract, only kinds whose
# MAGIC justifies it are renamed: every "pts" is an I3D_BIN and every "anm" an I3D_I3M.
KIND_EXT = {"pts": "i3d", "anm": "i3m"}

RDI_LUA = 0x8008
RDI_ASSETS = {0x8003: "i3d", 0x8004: "tm2"}


def _cstr(data, off):
    end = data.index(b"\0", off)
    return data[off:end].decode("ascii", "replace"), end + 1


def _slots(blob, path):
    out = []
    for i, members in enumerate(packfile.read(blob, path)):
        out += [(f"{i:03d}", name, KIND_EXT.get(kind, kind), data)
                for kind, name, data in members]
    return out


def _rdi(blob, path):
    """Chunks are { u16 tag, u16 size, ... }, where size counts the whole chunk. Assets
    are too big for that, so they store size 0 and a u32 length of their own:

      0x8003/4  { u16 tag, u16 0, char[32] name, u32 pad, u32 size, pad bytes, data }
      0x8008    { u16 tag, u16 size, u32 0, u32 size, data }

    The other tags are scene setup and keyframes; they are walked but not returned.
    """
    out, off = [], 0
    while off + 8 <= len(blob):
        tag, size = struct.unpack_from("<2H", blob, off)
        if tag in RDI_ASSETS:
            name, _ = _cstr(blob, off + 4)
            pad, length = struct.unpack_from("<2I", blob, off + 0x24)
            start = off + 0x2c + pad
            end = start + length
            out.append(("", name, RDI_ASSETS[tag], blob[start:end]))
        elif tag == RDI_LUA:
            length, = struct.unpack_from("<I", blob, off + 8)
            end = off + 12 + length
            out.append(("", "script", "luc", blob[off + 12:end]))
        else:
            end = off + size
        if end <= off or end > len(blob):
            raise ValueError(f"{path}: bad chunk 0x{tag:04x} at 0x{off:x}")
        off = end
    return out


def _eft(blob, path):
    """{ name\\0, decimal size\\0, padding to 16, TIM2 } ..., closed by an empty name."""
    out, off = [], 0
    while blob[off:off + 1] != b"\0":
        name, off = _cstr(blob, off)
        size, off = _cstr(blob, off)
        off = (off + 15) & ~15
        end = off + int(size)
        if blob[off:off + 4] != b"TIM2" or end > len(blob):
            raise ValueError(f"{path}: bad texture {name!r} at 0x{off:x}")
        out.append(("", name, "tm2", blob[off:end]))
        off = end
    return out


def _eff(blob, path):
    """'B\\0', then { decimal size\\0, name\\0, XML\\0 } ..., closed by an empty size.
    The size does not count the XML's NUL."""
    if blob[:2] != b"B\0":
        raise ValueError(f"{path}: not an effect file")
    out, off = [], 2
    while blob[off:off + 1] != b"\0":
        size, off = _cstr(blob, off)
        name, off = _cstr(blob, off)
        end = off + int(size)
        if blob[off:off + 2] != b"<?" or blob[end:end + 1] != b"\0":
            raise ValueError(f"{path}: bad effect {name!r} at 0x{off:x}")
        out.append(("", name, "xml", blob[off:end]))
        off = end + 1
    return out


BY_EXTENSION = {".rdi": _rdi, ".eft": _eft, ".eff": _eff}


def members(blob, path):
    """Return [(group, name, type, bytes), ...], or None if this is not a container.

    `path` is the VFI path without .sz. `group` is the slot number of a slotted
    container and "" otherwise. Names are not unique.
    """
    if blob[:0x10].rstrip(b"\0") in packfile.ALIGNMENT:
        return _slots(blob, path)
    reader = BY_EXTENSION.get(path[-4:].lower())
    return reader(blob, path) if reader else None
