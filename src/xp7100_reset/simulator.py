"""In-memory XP-7100 D4 simulator for offline testing and GUI demonstration."""

from __future__ import annotations

from typing import Dict

from epson_usb.backends.mock import MockConfig

from .profile import XP7100_PROFILE


def create_xp7100_mock_config(
    main_points: int = 8450,
    borderless_points: int = 2150,
    serial: str = "X5D5088515",
    eeprom_locked: bool = False,
) -> MockConfig:
    """Create a protocol-accurate MockConfig simulating an Epson XP-7100 Series."""
    eeprom: Dict[int, int] = {}

    # Populate serial number in 0xD8..0xE1
    for idx, addr in enumerate(XP7100_PROFILE.serial_range):
        ch = serial[idx] if idx < len(serial) else " "
        eeprom[addr] = ord(ch)

    # Default thresholds & flags
    eeprom[0x0034] = 0x5E
    eeprom[0x0035] = 0x5E
    eeprom[0x0006] = 0x2F if main_points > 0 else 0x00
    eeprom[0x0014] = main_points & 0xFF
    eeprom[0x0015] = (main_points >> 8) & 0xFF
    eeprom[0x01ED] = 0x01 if main_points >= 8450 else 0x00

    # Main waste pad (little-endian: 0x10 low, 0x11 high)
    eeprom[0x0010] = main_points & 0xFF
    eeprom[0x0011] = (main_points >> 8) & 0xFF

    # Borderless waste pad (little-endian: 0x12 low, 0x13 high)
    eeprom[0x0012] = borderless_points & 0xFF
    eeprom[0x0013] = (borderless_points >> 8) & 0xFF

    # Plausible page counters (little-endian)
    for offset, byte_val in enumerate((1240).to_bytes(4, "little")):
        eeprom[0x02B5 + offset] = byte_val
    for offset, byte_val in enumerate((85).to_bytes(4, "little")):
        eeprom[0x02E5 + offset] = byte_val
    for offset, byte_val in enumerate((312).to_bytes(4, "little")):
        eeprom[0x02ED + offset] = byte_val
    for offset, byte_val in enumerate((410).to_bytes(4, "little")):
        eeprom[0x01C2 + offset] = byte_val

    device_id = (
        b"MFG:EPSON;CMD:ESCPL2,BDC,D4,D4PX,ESCPR2,END4,GENEP;"
        b"MDL:XP-7100 Series;CLS:PRINTER;DES:EPSON XP-7100 Series;"
    )

    return MockConfig(
        model_name="XP-7100 Series",
        serial=serial,
        product_id=0x1144,
        read_key=XP7100_PROFILE.read_key,
        write_key=XP7100_PROFILE.write_key_wire,
        eeprom_locked=eeprom_locked,
        eeprom=eeprom,
        device_id=device_id,
    )
