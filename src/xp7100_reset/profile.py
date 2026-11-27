"""XP-7100 Series (XP-7100 / XP-7105 / XP-7106) EEPROM specification.

These hardware constants describe the EEPROM layout and factory access keys
of the Epson Expression Premium XP-7100 Series ("XP71X" / Leucojum family).

References & Corroboration:
- Read key (factory code): ``(0x28, 0x05)`` -> ``[40, 5]``
- Write key (Caesar +1 shifted ``"Leucojum"``): ``b"Mfvdpkvn"``
  (``0x4D 0x66 0x76 0x64 0x70 0x6B 0x76 0x6E``)
- Counter layout (little-endian 16-bit integers):
  * Main waste ink pad: ``0x10`` (low), ``0x11`` (high), limit ``8450`` (100%)
  * Borderless / platen waste ink pad: ``0x12`` (low), ``0x13`` (high), limit ``3370`` (100%)
  * Shared mirror/check nibbles: ``0x06``, secondary mirror ``0x14``, ``0x15``
  * Threshold cells: ``0x34`` = ``0x5E`` (94), ``0x35`` = ``0x5E`` (94)
  * Extended status/overflow flag cell: ``0x01ED`` (493) = ``0x00``
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Sequence, Tuple


@dataclass(frozen=True)
class WasteCounterSpec:
    """Definition of one waste ink pad counter in EEPROM."""

    key: str
    label_de: str
    label_en: str
    addresses: Tuple[int, ...]
    max_points: int


@dataclass(frozen=True)
class PrinterProfile:
    """Complete EEPROM profile for an Epson printer family."""

    name: str
    models: Tuple[str, ...]
    usb_model_prefixes: Tuple[str, ...]
    read_key: Tuple[int, int]
    write_key_plain: str
    write_key_wire: bytes
    counters: Tuple[WasteCounterSpec, ...]
    reset_cells: Tuple[Tuple[int, int], ...]
    serial_range: range
    stats_little_endian: Dict[str, Tuple[int, ...]]

    @property
    def reset_addresses(self) -> Tuple[int, ...]:
        """All unique EEPROM addresses modified during a full waste reset."""
        seen = []
        for addr, _ in self.reset_cells:
            if addr not in seen:
                seen.append(addr)
        return tuple(seen)


def caesar_shift_plus_one(plain: str) -> bytes:
    """Encode a plain 8-char Epson keyword into the wire write_key (+1 per byte)."""
    raw = plain.encode("ascii")
    if len(raw) != 8:
        raise ValueError(f"Epson write key must be 8 ASCII bytes, got {len(raw)}")
    return bytes(0 if b == 0 else (b + 1) & 0xFF for b in raw)


XP7100_PROFILE = PrinterProfile(
    name="Epson XP-7100 Series",
    models=("XP-7100", "XP-7105", "XP-7106", "XP-7100 Series"),
    usb_model_prefixes=("XP-7100", "XP-7105", "XP-7106", "EPSON XP-7100"),
    read_key=(0x28, 0x05),  # (40, 5)
    write_key_plain="Leucojum",
    write_key_wire=caesar_shift_plus_one("Leucojum"),  # b"Mfvdpkvn"
    counters=(
        WasteCounterSpec(
            key="main_waste",
            label_de="Haupt-Resttintenkissen (Main Pad)",
            label_en="Main waste ink pad",
            addresses=(0x10, 0x11),
            max_points=8450,
        ),
        WasteCounterSpec(
            key="borderless_waste",
            label_de="Randlos-Resttintenkissen (Borderless Pad)",
            label_en="Borderless waste ink pad",
            addresses=(0x12, 0x13),
            max_points=3370,
        ),
    ),
    # Full reset sequence for XP71X:
    # Zeroes main & borderless counters, mirror/check cells (0x06, 0x14, 0x15),
    # restores maintenance warning thresholds (0x34=94, 0x35=94), and clears
    # the extended overflow flag in Bank 1 (0x01ED=0).
    reset_cells=(
        (0x0010, 0x00),
        (0x0011, 0x00),
        (0x0006, 0x00),
        (0x0034, 0x5E),
        (0x0014, 0x00),
        (0x0015, 0x00),
        (0x0012, 0x00),
        (0x0013, 0x00),
        (0x0035, 0x5E),
        (0x01ED, 0x00),
    ),
    serial_range=range(0x00D8, 0x00E2),  # 216..225 (10 ASCII chars)
    # Registers listed in little-endian order (low byte first)
    stats_little_endian={
        "Gedruckte Seiten (Kassette unten)": (0x02B5, 0x02B6, 0x02B7, 0x02B8),
        "Gedruckte Seiten (Kassette oben)": (0x02E5, 0x02E6, 0x02E7, 0x02E8),
        "Gedruckte Seiten (Einzug hinten)": (0x02E9, 0x02EA, 0x02EB, 0x02EC),
        "Gedruckte Seiten (Duplex)": (0x02ED, 0x02EE, 0x02EF, 0x02F0),
        "Bedruckte CDs/DVDs": (0x00FE, 0x00FF),
        "Scans gesamt (Flachbett)": (0x01C2, 0x01C3, 0x01C4, 0x01C5),
        "Scans gesamt (ADF)": (0x01C6, 0x01C7, 0x01C8, 0x01C9),
    },
)


def matches_xp7100_model(reported_model: str) -> bool:
    """Return True if the IEEE-1284 MDL string belongs to the XP-7100 family."""
    norm = (reported_model or "").strip().upper()
    if not norm:
        return False
    return any(prefix.upper() in norm for prefix in XP7100_PROFILE.usb_model_prefixes)
