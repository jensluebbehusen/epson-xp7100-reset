"""Unit and protocol integration tests for xp7100-reset using the D4 MockPrinter."""

from __future__ import annotations

from pathlib import Path

from epson_usb import EpsonUsbPrinter
from epson_usb.backends.mock import MockTransport

from xp7100_reset.cli import run_cli
from xp7100_reset.core import (
    load_backup_cells,
    read_printer_report,
    reset_waste_counters,
    restore_from_backup_file,
    save_full_backup,
    temporary_service_reset,
)
from xp7100_reset.profile import XP7100_PROFILE, caesar_shift_plus_one, matches_xp7100_model
from xp7100_reset.simulator import create_xp7100_mock_config


def test_xp7100_profile_keys_and_addresses() -> None:
    """Verify exact XP-7100 factory read/write keys and reset table."""
    assert XP7100_PROFILE.read_key == (0x28, 0x05)  # [40, 5]
    assert XP7100_PROFILE.write_key_plain == "Leucojum"
    assert XP7100_PROFILE.write_key_wire == b"Mfvdpkvn"
    assert caesar_shift_plus_one("Leucojum") == bytes.fromhex("4D 66 76 64 70 6B 76 6E")

    reset_dict = dict(XP7100_PROFILE.reset_cells)
    assert reset_dict[0x0010] == 0x00
    assert reset_dict[0x0011] == 0x00
    assert reset_dict[0x0012] == 0x00
    assert reset_dict[0x0013] == 0x00
    assert reset_dict[0x0006] == 0x00
    assert reset_dict[0x0014] == 0x00
    assert reset_dict[0x0015] == 0x00
    assert reset_dict[0x0034] == 0x5E  # 94
    assert reset_dict[0x0035] == 0x5E  # 94
    assert reset_dict[0x01ED] == 0x00  # 493 (Bank 1 flag)


def test_model_matching() -> None:
    assert matches_xp7100_model("XP-7100 Series")
    assert matches_xp7100_model("EPSON XP-7105 Series")
    assert matches_xp7100_model("XP-7106")
    assert not matches_xp7100_model("ET-2850 Series")
    assert not matches_xp7100_model("")


def test_read_backup_reset_and_restore_cycle(tmp_path: Path) -> None:
    """Full end-to-end test over D4 protocol frames: read -> reset -> verify -> restore."""
    cfg = create_xp7100_mock_config(main_points=8450, borderless_points=1685, serial="X5D5088515")
    transport = MockTransport(cfg)

    with EpsonUsbPrinter(
        read_key=XP7100_PROFILE.read_key,
        write_key=XP7100_PROFILE.write_key_wire,
        transport=transport,
    ) as printer:
        # 1. Initial status must report 100.00% main pad and 50.00% borderless pad
        before_report = read_printer_report(printer)
        assert before_report.model_verified is True
        assert before_report.serial_number == "X5D5088515"
        assert len(before_report.counters) == 2
        assert before_report.counters[0].percent == 100.0
        assert before_report.counters[1].percent == 50.0
        assert before_report.extra_cells[0x01ED] == 1

        # 2. Reset waste counters (takes automatic backup into tmp_path)
        outcome = reset_waste_counters(printer, backup_dir=str(tmp_path))
        assert outcome.success is True
        assert outcome.backup_path is not None
        assert Path(outcome.backup_path).is_file()

        # Verify backup includes both Bank 0 and 0x01ED (Bank 1)
        saved_cells = load_backup_cells(outcome.backup_path)
        assert saved_cells[0x0010] == (8450 & 0xFF)
        assert saved_cells[0x0011] == ((8450 >> 8) & 0xFF)
        assert saved_cells[0x01ED] == 1

        # 3. Read back after reset -> both counters must be 0.0% and thresholds 0x5E
        after_report = read_printer_report(printer, include_stats=False)
        assert after_report.counters[0].raw_points == 0
        assert after_report.counters[0].percent == 0.0
        assert after_report.counters[1].raw_points == 0
        assert after_report.counters[1].percent == 0.0
        assert after_report.extra_cells[0x0034] == 0x5E
        assert after_report.extra_cells[0x0035] == 0x5E
        assert after_report.extra_cells[0x01ED] == 0x00

        # 4. Restore original values from the safety backup
        restore_res = restore_from_backup_file(
            printer,
            backup_file=outcome.backup_path,
            take_safety_backup=False,
        )
        assert restore_res.success is True

        restored_report = read_printer_report(printer, include_stats=False)
        assert restored_report.counters[0].raw_points == 8450
        assert restored_report.counters[1].raw_points == 1685
        assert restored_report.extra_cells[0x01ED] == 1


def test_dry_run_never_modifies_eeprom(tmp_path: Path) -> None:
    cfg = create_xp7100_mock_config(main_points=8000, borderless_points=1000)
    transport = MockTransport(cfg)

    with EpsonUsbPrinter(
        read_key=XP7100_PROFILE.read_key,
        write_key=XP7100_PROFILE.write_key_wire,
        transport=transport,
        dry_run=True,
    ) as printer:
        outcome = reset_waste_counters(printer, backup_dir=str(tmp_path))
        assert outcome.success is True
        assert outcome.dry_run is True
        assert outcome.backup_path is None
        assert transport.printer.eeprom_writes == []

        report = read_printer_report(printer, include_stats=False)
        assert report.counters[0].raw_points == 8000


def test_refuses_wrong_printer_model_without_force() -> None:
    cfg = create_xp7100_mock_config()
    cfg.device_id = b"MFG:EPSON;CMD:D4;MDL:ET-2850 Series;CLS:PRINTER;"
    transport = MockTransport(cfg)

    with EpsonUsbPrinter(
        read_key=XP7100_PROFILE.read_key,
        write_key=XP7100_PROFILE.write_key_wire,
        transport=transport,
    ) as printer:
        outcome = reset_waste_counters(printer, force_model=False)
        assert outcome.success is False
        assert "Sicherheitsabbruch" in outcome.message
        assert transport.printer.eeprom_writes == []


def test_temporary_service_reset_works_even_if_eeprom_locked() -> None:
    cfg = create_xp7100_mock_config(eeprom_locked=True)
    transport = MockTransport(cfg)

    with EpsonUsbPrinter(
        read_key=XP7100_PROFILE.read_key,
        write_key=XP7100_PROFILE.write_key_wire,
        transport=transport,
    ) as printer:
        outcome = temporary_service_reset(printer)
        assert outcome.success is True


def test_cli_demo_status_and_reset(tmp_path: Path) -> None:
    rc_status = run_cli(["--demo", "--status", "--show-serial"])
    assert rc_status == 0

    rc_reset = run_cli(["--demo", "--reset", "--yes", "--backup-dir", str(tmp_path)])
    assert rc_reset == 0
    backups = list(tmp_path.glob("xp7100_eeprom_backup_*.json"))
    assert len(backups) == 1
