"""Parse an AE3 `packfile` or `monkeybook`: fixed-size slots of named members.

  +0x00  char[16] "packfile" or "monkeybook"
  +0x10  u32 slot count
  +0x14  u32 slot size (expanded)
  +0x18  u32 stored slot size when compressed, else 0
  +0x40  the slots

A compressed slot is an .sz stream whose byte length sits in the slot's last 16 bytes.
Members are { char[4] kind, u32 size, u64 0, char[32] name, payload }, closed by "end\\0".
In a monkeybook every member header starts on a 16-byte boundary.
"""
import struct
import zlib

HEADER_SIZE = 0x40
MEMBER_HEADER_SIZE = 0x30
ALIGNMENT = {b"packfile": 1, b"monkeybook": 16}      # magic -> member alignment


def _str(b):
    return b.split(b"\0", 1)[0].decode("ascii")


def _members(data, align, label):
    out, off = [], 0
    while data[off:off + 4] != b"end\0":
        body = off + MEMBER_HEADER_SIZE
        if body > len(data):
            raise ValueError(f"{label}: missing end marker")
        size, = struct.unpack_from("<I", data, off + 4)
        if body + size > len(data):
            raise ValueError(f"{label}: member exceeds its slot")
        out.append((_str(data[off:off + 4]), _str(data[off + 0x10:body]),
                    data[body:body + size]))
        off = (body + size + align - 1) // align * align
    return out


def read(blob, path="packfile"):
    """Return one [(kind, name, bytes), ...] list per slot."""
    align = ALIGNMENT.get(blob[:0x10].rstrip(b"\0"))
    if len(blob) < HEADER_SIZE or align is None:
        raise ValueError(f"{path}: not a packfile")
    count, slot_size, packed_size = struct.unpack_from("<3I", blob, 0x10)
    stride = packed_size or slot_size
    if HEADER_SIZE + count * stride != len(blob):
        raise ValueError(f"{path}: size {len(blob)} != {count} slots of {stride}")
    slots = []
    for i in range(count):
        start = HEADER_SIZE + i * stride
        data = blob[start:start + stride]
        if packed_size:
            used, = struct.unpack_from("<I", data, stride - 0x10)
            declared, = struct.unpack_from("<I", data, 0)
            data = zlib.decompress(data[4:used], -15)
            if len(data) != declared:
                raise ValueError(f"{path}: slot {i} inflated to {len(data)}, "
                                 f"declared {declared}")
        slots.append(_members(data, align, f"{path}: slot {i}"))
    return slots
