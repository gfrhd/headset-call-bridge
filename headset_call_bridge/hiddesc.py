"""Minimal HID report descriptor parser.

Only what a telephony bridge needs: it walks the short items of a report
descriptor and returns one :class:`Field` per variable usage of every
Input/Output/Feature main item, with its report ID and bit position.
Array fields are returned with their usage list so callers can still
recognise them, but the bridge only drives variable fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field

# Usage pages
PAGE_GENERIC_DESKTOP = 0x01
PAGE_LED = 0x08
PAGE_BUTTON = 0x09
PAGE_TELEPHONY = 0x0B
PAGE_CONSUMER = 0x0C

# Telephony usages (HID Usage Tables, page 0x0B)
TEL_PHONE = 0x01
TEL_HEADSET = 0x05
TEL_HOOK_SWITCH = 0x20
TEL_FLASH = 0x21
TEL_REDIAL = 0x24
TEL_LINE = 0x2A
TEL_SPEAKER_PHONE = 0x2B
TEL_PHONE_MUTE = 0x2F
TEL_LINE_BUSY_TONE = 0x97
TEL_RINGER = 0x9E

# LED usages (page 0x08)
LED_MUTE = 0x09
LED_OFF_HOOK = 0x17
LED_RING = 0x18
LED_SPEAKER = 0x1E
LED_HOLD = 0x20
LED_MICROPHONE = 0x21
LED_ONLINE = 0x2A

# Consumer usages (page 0x0C)
CONS_MUTE = 0xE2
CONS_VOLUME_UP = 0xE9
CONS_VOLUME_DOWN = 0xEA

INPUT, OUTPUT, FEATURE = "input", "output", "feature"
_MAIN_KIND = {0x8: INPUT, 0x9: OUTPUT, 0xB: FEATURE}


@dataclass(frozen=True)
class Field:
    kind: str            # input / output / feature
    report_id: int       # 0 when the device uses no report IDs
    bit_offset: int      # offset inside the report payload (after the ID byte)
    bit_size: int
    usage_page: int
    usage: int
    logical_min: int
    logical_max: int
    variable: bool
    relative: bool
    collection: tuple[tuple[int, int], ...]  # (page, usage) path of enclosing collections
    constant: bool = False

    @property
    def key(self) -> tuple[int, int]:
        return (self.usage_page, self.usage)


@dataclass
class Descriptor:
    fields: list[Field] = dc_field(default_factory=list)
    report_bits: dict[tuple[str, int], int] = dc_field(default_factory=dict)
    top_collections: list[tuple[int, int]] = dc_field(default_factory=list)
    uses_report_ids: bool = False

    def find(self, kind: str, page: int, usage: int) -> Field | None:
        for f in self.fields:
            if f.kind == kind and f.variable and f.usage_page == page and f.usage == usage:
                return f
        return None

    def report_len(self, kind: str, report_id: int) -> int:
        """Payload length in bytes, without the report ID byte."""
        return (self.report_bits.get((kind, report_id), 0) + 7) // 8

    def is_telephony(self) -> bool:
        return any(page == PAGE_TELEPHONY for page, _ in self.top_collections)


def _signed(value: int, size: int) -> int:
    bits = size * 8
    if size and value & (1 << (bits - 1)):
        return value - (1 << bits)
    return value


def parse(data: bytes) -> Descriptor:
    desc = Descriptor()
    glob = {"page": 0, "lmin": 0, "lmax": 0, "size": 0, "count": 0, "rid": 0}
    stack: list[dict] = []
    usages: list[tuple[int, int]] = []
    umin: int | None = None
    collections: list[tuple[int, int]] = []

    def full_usage(raw: int, size: int) -> tuple[int, int]:
        if size == 4:
            return (raw >> 16, raw & 0xFFFF)
        return (glob["page"], raw)

    i = 0
    while i < len(data):
        b = data[i]
        if b == 0xFE:  # long item: skip
            i += 3 + (data[i + 1] if i + 1 < len(data) else 0)
            continue
        size = (0, 1, 2, 4)[b & 3]
        typ = (b >> 2) & 3
        tag = b >> 4
        raw = int.from_bytes(data[i + 1:i + 1 + size], "little") if size else 0
        i += 1 + size

        if typ == 0:  # main
            if tag in _MAIN_KIND:
                kind = _MAIN_KIND[tag]
                variable = bool(raw & 0x02)
                relative = bool(raw & 0x04)
                constant = bool(raw & 0x01)
                rid = glob["rid"]
                key = (kind, rid)
                offset = desc.report_bits.get(key, 0)
                count, bsize = glob["count"], glob["size"]
                # Constant items with usages are kept: some vendors (Jabra)
                # flag live vendor-page bits as constant. Plain padding has
                # no usages and is skipped.
                if usages:
                    if variable:
                        for n in range(count):
                            page, usage = usages[min(n, len(usages) - 1)]
                            desc.fields.append(Field(kind, rid, offset + n * bsize, bsize,
                                                     page, usage, glob["lmin"], glob["lmax"],
                                                     True, relative, tuple(collections),
                                                     constant))
                    else:
                        for page, usage in usages:
                            desc.fields.append(Field(kind, rid, offset, bsize * count,
                                                     page, usage, glob["lmin"], glob["lmax"],
                                                     False, relative, tuple(collections),
                                                     constant))
                desc.report_bits[key] = offset + count * bsize
            elif tag == 0xA:  # collection
                coll = usages[0] if usages else (glob["page"], 0)
                if not collections:
                    desc.top_collections.append(coll)
                collections.append(coll)
            elif tag == 0xC and collections:  # end collection
                collections.pop()
            usages, umin = [], None
        elif typ == 1:  # global
            if tag == 0x0:
                # A usage page following 1/2-byte usages applies to them too
                # (same behaviour as the Linux kernel's parser).
                old = glob["page"]
                usages = [(raw, u) if p == old else (p, u) for p, u in usages]
                glob["page"] = raw
            elif tag == 0x1:
                glob["lmin"] = _signed(raw, size)
            elif tag == 0x2:
                glob["lmax"] = _signed(raw, size) if glob["lmin"] < 0 else raw
            elif tag == 0x7:
                glob["size"] = raw
            elif tag == 0x8:
                glob["rid"] = raw
                desc.uses_report_ids = True
            elif tag == 0x9:
                glob["count"] = raw
            elif tag == 0xA:
                stack.append(dict(glob))
            elif tag == 0xB and stack:
                glob = stack.pop()
        elif typ == 2:  # local
            if tag == 0x0:
                usages.append(full_usage(raw, size))
            elif tag == 0x1:
                umin = raw
            elif tag == 0x2 and umin is not None:
                page = glob["page"]
                usages.extend((page, u) for u in range(umin, raw + 1))
                umin = None
    return desc


def extract(payload: bytes, f: Field) -> int:
    """Read a field's value from a report payload (ID byte already stripped)."""
    value = int.from_bytes(payload, "little") >> f.bit_offset
    value &= (1 << f.bit_size) - 1
    if f.logical_min < 0 and value & (1 << (f.bit_size - 1)):
        value -= 1 << f.bit_size
    return value


def insert(payload: bytearray, f: Field, value: int) -> None:
    """Write a field's value into a report payload (ID byte excluded)."""
    as_int = int.from_bytes(payload, "little")
    mask = ((1 << f.bit_size) - 1) << f.bit_offset
    as_int = (as_int & ~mask) | ((value << f.bit_offset) & mask)
    payload[:] = as_int.to_bytes(len(payload), "little")
