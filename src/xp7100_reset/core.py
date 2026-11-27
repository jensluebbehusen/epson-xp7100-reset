"""Core USB communication, EEPROM backup/restore, and waste reset logic."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from epson_usb import (
    D4Error,
    EepromError,
    EpsonUsbError,
    EpsonUsbPrinter,
    TransportError,
    decode_counter,
    percentage,
)
from epson_usb.backends import describe_environment, find_devices
from epson_usb.status import parse_st2, serial_from_status
from epson_usb.epson_ctrl import status_frame

from .profile import PrinterProfile, XP7100_PROFILE, matches_xp7100_model

log = logging.getLogger(__name__)

STATUS_CODE_LABELS: Dict[int, str] = {
    0x00: "Fehlerzustand (Error - z. B. Resttintenkissen voll)",
    0x01: "Eigendruck (Self-printing)",
    0x02: "Beschäftigt (Busy)",
    0x03: "Wartet (Waiting)",
    0x04: "Bereit (Idle / Ready)",
    0x05: "Pausiert (Paused)",
    0x07: "Reinigung läuft (Cleaning)",
    0x08: "Werkseinstellung / Initialisierung",
    0x0A: "Schaltet aus (Shutting down)",
}


@dataclass
class CounterReading:
    """Measured state of one waste ink counter."""

    key: str
    label_de: str
    addresses: Tuple[int, ...]
    raw_bytes: Tuple[int, ...]
    raw_points: int
    max_points: int
    percent: float


@dataclass
class PrinterReport:
    """Comprehensive snapshot of an XP-7100 connected via USB."""

    transport_desc: str
    detected_model: str
    model_verified: bool
    firmware: Optional[str]
    serial_number: Optional[str]
    status_code: Optional[int]
    status_text: str
    cartridges: List[str] = field(default_factory=list)
    counters: List[CounterReading] = field(default_factory=list)
    extra_cells: Dict[int, Optional[int]] = field(default_factory=dict)
    stats: Dict[str, Optional[int]] = field(default_factory=dict)
    eeprom_readable: bool = True
    warnings: List[str] = field(default_factory=list)


@dataclass
class CellChange:
    """Audit record for a single EEPROM byte write."""

    address: int
    before: Optional[int]
    target: int
    after: Optional[int]
    ok: bool


@dataclass
class ResetOutcome:
    """Result of a permanent or temporary waste ink reset."""

    success: bool
    dry_run: bool
    backup_path: Optional[str]
    changes: List[CellChange] = field(default_factory=list)
    message: str = ""


def list_usb_candidates(backend: Optional[str] = None) -> List[Dict[str, str]]:
    """Enumerate available Epson USB candidate endpoints without opening them."""
    devices = find_devices(backends=[backend] if backend else None)
    results: List[Dict[str, str]] = []
    for dev in devices:
        mi_match = re.search(r"(mi_[0-9a-f]{2})", dev.path or "", re.IGNORECASE)
        iface = mi_match.group(1).upper() if mi_match else (
            f"IF_{dev.interface}" if dev.interface is not None else "AUTO"
        )
        label = f"[{dev.backend}] {iface} — {dev.path}"
        results.append(
            {
                "backend": dev.backend,
                "path": dev.path or "",
                "interface": str(dev.interface) if dev.interface is not None else "",
                "label": label,
            }
        )
    return results


def get_usb_environment_summary() -> str:
    """Return a human-readable summary of USB backends on this OS."""
    return describe_environment()


def open_xp7100_session(
    profile: PrinterProfile = XP7100_PROFILE,
    device: Optional[str] = None,
    backend: Optional[str] = None,
    interface: Optional[int] = None,
    instance_id: Optional[str] = None,
    dry_run: bool = False,
    mock_config=None,
) -> EpsonUsbPrinter:
    """Connect to the printer over USB (with automatic interface fallback on Windows).

    On Windows ``usbprint``, a multifunction printer like the XP-7100 exposes
    multiple ``MI_0x`` device paths (Scanner, Print, D4-Control). ``epson-usb``
    sorts ``MI_01`` first, but if ``MI_01`` does not answer the D4 handshake on
    a given firmware/driver setup, we automatically try all remaining discovered
    ``usbprint`` candidate paths before giving up.
    """
    extra_kwargs = {}
    if interface is not None:
        extra_kwargs["interface"] = interface
    if mock_config is not None:
        extra_kwargs["config"] = mock_config

    # Explicit device or mock backend -> open directly
    if device is not None or backend == "mock":
        return EpsonUsbPrinter(
            read_key=profile.read_key,
            write_key=profile.write_key_wire,
            device=device,
            backend=backend,
            instance_id=instance_id,
            dry_run=dry_run,
            auto_open=True,
            **extra_kwargs,
        )

    # Try standard auto-detection first; if Windows usbprint has multiple MI_0x
    # paths and the first path fails D4 handshake, iterate through all candidates.
    candidates = find_devices(
        backends=[backend] if backend else None,
        instance_id=instance_id,
    )
    usbprint_paths = [c.path for c in candidates if c.backend == "usbprint" and c.path]

    if len(usbprint_paths) > 1 and (backend in (None, "usbprint")):
        errors: List[str] = []
        for path in usbprint_paths:
            try:
                return EpsonUsbPrinter(
                    read_key=profile.read_key,
                    write_key=profile.write_key_wire,
                    device=path,
                    backend="usbprint",
                    dry_run=dry_run,
                    auto_open=True,
                )
            except (D4Error, TransportError) as exc:
                log.info("USBPRINT Pfad %s antwortete nicht auf D4 (%s), teste nächsten...", path, exc)
                errors.append(f"{path}: {exc}")
        # If all usbprint paths failed and backend wasn't pinned to usbprint, fall through
        if backend == "usbprint":
            raise D4Error(
                "Kein USBPRINT-Interface des Druckers hat auf D4 geantwortet:\n"
                + "\n".join(f"  - {e}" for e in errors)
            )

    return EpsonUsbPrinter(
        read_key=profile.read_key,
        write_key=profile.write_key_wire,
        device=device,
        backend=backend,
        instance_id=instance_id,
        dry_run=dry_run,
        auto_open=True,
        **extra_kwargs,
    )


def read_printer_report(
    printer: EpsonUsbPrinter,
    profile: PrinterProfile = XP7100_PROFILE,
    include_stats: bool = True,
) -> PrinterReport:
    """Read identification, status, waste ink counters, and optional page stats."""
    warnings: List[str] = []

    dev_id = printer.get_device_identification()
    model_list = dev_id.get("Model") or dev_id.get("Description") or []
    detected_model = model_list[0] if model_list else "Unbekanntes Modell"
    model_ok = matches_xp7100_model(detected_model)
    if not model_ok and detected_model != "Unbekanntes Modell":
        warnings.append(
            f"Achtung: Drucker meldet Modell '{detected_model}' (erwartet: XP-7100 Series)."
        )

    firmware = printer.get_firmware_version()
    cartridges = printer.get_cartridges()

    # Parse @BDC ST2 status directly for reliable status code + plaintext serial
    raw_st = printer.request(status_frame())
    st_parsed = parse_st2(raw_st) if raw_st else {}
    status_code = st_parsed.get("status") if isinstance(st_parsed, dict) else None
    if isinstance(status_code, int):
        status_text = STATUS_CODE_LABELS.get(status_code, f"Statuscode 0x{status_code:02X}")
    else:
        status_code = None
        status_text = "Unbekannt"

    st_serial = serial_from_status(st_parsed) if isinstance(st_parsed, dict) else None

    # Read waste counters from EEPROM
    counters: List[CounterReading] = []
    eeprom_readable = True
    for spec in profile.counters:
        cells: List[int] = []
        for addr in spec.addresses:
            val = printer.read_cell(addr)
            if val is None:
                eeprom_readable = False
                break
            cells.append(val)
        if not eeprom_readable:
            warnings.append(
                f"EEPROM-Zelle für '{spec.label_de}' konnte nicht gelesen werden."
            )
            break
        raw_pts = decode_counter(cells)
        pct = round(percentage(raw_pts, spec.max_points), 2)
        counters.append(
            CounterReading(
                key=spec.key,
                label_de=spec.label_de,
                addresses=spec.addresses,
                raw_bytes=tuple(cells),
                raw_points=raw_pts,
                max_points=spec.max_points,
                percent=pct,
            )
        )

    # Read additional XP-7100 waste-related cells (0x06, 0x14, 0x15, 0x34, 0x35, 0x01ED)
    extra_cells: Dict[int, Optional[int]] = {}
    if eeprom_readable:
        for addr in profile.reset_addresses:
            extra_cells[addr] = printer.read_cell(addr)

    # Read serial from EEPROM if not already obtained or to cross-check
    eeprom_serial: Optional[str] = None
    if eeprom_readable:
        try:
            s = printer.read_serial(profile.serial_range)
            if s:
                eeprom_serial = s
        except EepromError:
            pass

    serial_number = eeprom_serial or st_serial

    # Optional page/scan statistics
    stats: Dict[str, Optional[int]] = {}
    if include_stats and eeprom_readable:
        for stat_label, reg_addrs in profile.stats_little_endian.items():
            vals = [printer.read_cell(a) for a in reg_addrs]
            if any(v is None for v in vals):
                stats[stat_label] = None
            else:
                stats[stat_label] = decode_counter([int(v) for v in vals if v is not None])

    return PrinterReport(
        transport_desc=printer.describe(),
        detected_model=detected_model,
        model_verified=model_ok,
        firmware=firmware,
        serial_number=serial_number,
        status_code=status_code,
        status_text=status_text,
        cartridges=cartridges,
        counters=counters,
        extra_cells=extra_cells,
        stats=stats,
        eeprom_readable=eeprom_readable,
        warnings=warnings,
    )


def save_full_backup(
    printer: EpsonUsbPrinter,
    profile: PrinterProfile = XP7100_PROFILE,
    directory: Optional[str] = None,
    filename: Optional[str] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> str:
    """Save Bank 0 (0x00..0xFF) plus any extended reset addresses (e.g. 0x01ED).

    Compatible with ``epson-usb``'s ``bank0`` JSON format while also preserving
    extended addresses (such as ``0x01ED`` on the XP-7100) under ``cells``.
    """
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    name = filename or f"xp7100_eeprom_backup_{timestamp}.json"
    out_dir = directory or os.getcwd()
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.abspath(os.path.join(out_dir, name))

    extra_addrs = [a for a in profile.reset_addresses if a > 0xFF]
    total_steps = 256 + len(extra_addrs)

    def _bank0_progress(done: int, _total: int) -> None:
        if progress:
            progress(done, total_steps)

    bank0 = printer.dump_bank0(progress=_bank0_progress)
    all_cells: Dict[str, Optional[int]] = {f"{addr:04X}": val for addr, val in bank0.items()}

    for idx, addr in enumerate(extra_addrs, start=257):
        val = printer.read_cell(addr)
        all_cells[f"{addr:04X}"] = val
        if progress:
            progress(idx, total_steps)

    payload = {
        "tool": "xp7100-reset",
        "model_profile": profile.name,
        "time": timestamp,
        "bank0": {f"{addr:02X}": val for addr, val in bank0.items()},
        "cells": all_cells,
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)

    log.info("EEPROM-Backup gespeichert unter: %s", path)
    return path


def load_backup_cells(path: str) -> Dict[int, Optional[int]]:
    """Load EEPROM cells from a backup JSON (supports both ``cells`` and ``bank0``)."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    merged: Dict[int, Optional[int]] = {}
    if isinstance(data, dict):
        for section in ("bank0", "cells"):
            sec = data.get(section)
            if isinstance(sec, dict):
                for k, v in sec.items():
                    addr = int(str(k), 16)
                    merged[addr] = None if v is None else int(v)
    return merged


def reset_waste_counters(
    printer: EpsonUsbPrinter,
    profile: PrinterProfile = XP7100_PROFILE,
    force_model: bool = False,
    take_backup: bool = True,
    backup_dir: Optional[str] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> ResetOutcome:
    """Safely reset all XP-7100 waste ink counters over USB with read-back verification."""
    # 1. Verify model identity unless overridden
    dev_id = printer.get_device_identification()
    model_list = dev_id.get("Model") or dev_id.get("Description") or []
    detected_model = model_list[0] if model_list else ""
    if not force_model and not matches_xp7100_model(detected_model):
        return ResetOutcome(
            success=False,
            dry_run=printer.dry_run,
            backup_path=None,
            message=(
                f"Sicherheitsabbruch: Erkanntes Druckermodell ist '{detected_model or 'Unbekannt'}', "
                f"erwartet wurde '{profile.name}'. Nutze --force-model nur wenn du absolut sicher bist."
            ),
        )

    # 2. Pre-read all target addresses to verify EEPROM access before writing anything
    before_map: Dict[int, Optional[int]] = {}
    for addr in profile.reset_addresses:
        val = printer.read_cell(addr)
        if val is None:
            return ResetOutcome(
                success=False,
                dry_run=printer.dry_run,
                backup_path=None,
                message=(
                    f"EEPROM-Adresse 0x{addr:04X} konnte vor dem Reset nicht gelesen werden. "
                    "Es wurden keine Änderungen vorgenommen."
                ),
            )
        before_map[addr] = val

    # 3. Take automatic safety backup (unless dry_run or explicitly disabled)
    backup_path: Optional[str] = None
    if take_backup and not printer.dry_run:
        backup_path = save_full_backup(
            printer, profile=profile, directory=backup_dir, progress=progress
        )

    # 4. Write reset sequence and verify every byte by reading it back
    changes: List[CellChange] = []
    all_ok = True
    for addr, target_val in profile.reset_cells:
        prev_val = before_map.get(addr)
        write_ok = printer.write_eeprom(addr, target_val, label="xp7100_waste_reset")
        if printer.dry_run:
            after_val = prev_val
            cell_ok = write_ok
        else:
            after_val = printer.read_cell(addr)
            cell_ok = bool(write_ok and after_val == target_val)

        if not cell_ok:
            all_ok = False
        changes.append(
            CellChange(
                address=addr,
                before=prev_val,
                target=target_val,
                after=after_val,
                ok=cell_ok,
            )
        )

    if printer.dry_run:
        msg = (
            "Trockenlauf (Dry-Run) erfolgreich abgeschlossen: Alle Zieladressen sind "
            "erreichbar, es wurden KEINE Bytes im EEPROM verändert."
        )
    elif all_ok:
        msg = (
            "Resttintenzähler erfolgreich auf 0% zurückgesetzt und per Read-Back verifiziert! "
            "WICHTIG: Bitte den Drucker jetzt über den Netzschalter aus- und wieder einschalten."
        )
    else:
        failed_hex = ", ".join(f"0x{c.address:04X}" for c in changes if not c.ok)
        msg = (
            f"Fehler beim Zurücksetzen oder Verifizieren folgender EEPROM-Adressen: {failed_hex}. "
            "Prüfe das Backup und starte den Drucker neu."
        )

    return ResetOutcome(
        success=all_ok,
        dry_run=printer.dry_run,
        backup_path=backup_path,
        changes=changes,
        message=msg,
    )


def restore_from_backup_file(
    printer: EpsonUsbPrinter,
    backup_file: str,
    profile: PrinterProfile = XP7100_PROFILE,
    take_safety_backup: bool = True,
    backup_dir: Optional[str] = None,
) -> ResetOutcome:
    """Restore all waste-related EEPROM cells from a previously saved JSON backup."""
    cells = load_backup_cells(backup_file)
    missing = [addr for addr in profile.reset_addresses if cells.get(addr) is None]
    if missing:
        missing_str = ", ".join(f"0x{a:04X}" for a in missing)
        return ResetOutcome(
            success=False,
            dry_run=printer.dry_run,
            backup_path=None,
            message=f"Backup-Datei unvollständig – folgende Adressen fehlen: {missing_str}",
        )

    safety_path: Optional[str] = None
    if take_safety_backup and not printer.dry_run:
        safety_path = save_full_backup(printer, profile=profile, directory=backup_dir)

    changes: List[CellChange] = []
    all_ok = True
    for addr in profile.reset_addresses:
        target_val = int(cells[addr])  # type: ignore[arg-type]
        before_val = printer.read_cell(addr)
        write_ok = printer.write_eeprom(addr, target_val, label="restore_backup")
        if printer.dry_run:
            after_val = before_val
            cell_ok = write_ok
        else:
            after_val = printer.read_cell(addr)
            cell_ok = bool(write_ok and after_val == target_val)
        if not cell_ok:
            all_ok = False
        changes.append(
            CellChange(
                address=addr,
                before=before_val,
                target=target_val,
                after=after_val,
                ok=cell_ok,
            )
        )

    msg = (
        "Backup erfolgreich wiederhergestellt. Bitte Drucker neu starten."
        if all_ok
        else "Einige Zellen konnten nicht wiederhergestellt werden."
    )
    return ResetOutcome(
        success=all_ok,
        dry_run=printer.dry_run,
        backup_path=safety_path,
        changes=changes,
        message=msg,
    )


def temporary_service_reset(
    printer: EpsonUsbPrinter,
    profile: PrinterProfile = XP7100_PROFILE,
) -> ResetOutcome:
    """Send the ``rw`` temporary reset command (useful if EEPROM were ever locked)."""
    raw_st = printer.request(status_frame())
    st_parsed = parse_st2(raw_st) if raw_st else {}
    serial = serial_from_status(st_parsed) if isinstance(st_parsed, dict) else None
    if not serial:
        try:
            serial = printer.read_serial(profile.serial_range)
        except EepromError:
            serial = None

    if not serial:
        return ResetOutcome(
            success=False,
            dry_run=printer.dry_run,
            backup_path=None,
            message="Seriennummer konnte weder aus Status noch aus EEPROM ermittelt werden.",
        )

    if printer.dry_run:
        return ResetOutcome(
            success=True,
            dry_run=True,
            backup_path=None,
            message=f"Trockenlauf: Temporärer Service-Reset ('rw') für Seriennummer {serial} bereit.",
        )

    # Try mode=1 (epson_print_conf convention) then mode=None (reinkpy convention)
    for mode in (1, None):
        reply = printer.service_rw(serial, mode=mode)
        if reply and b":OK;" in reply:
            return ResetOutcome(
                success=True,
                dry_run=False,
                backup_path=None,
                message=(
                    "Temporärer Reset ('rw') vom Drucker bestätigt (:OK;). "
                    "Hinweis: Dieser Modus hebt die Sperre nur bis zum nächsten Neustart auf."
                ),
            )

    return ResetOutcome(
        success=False,
        dry_run=False,
        backup_path=None,
        message="Der Drucker hat den temporären Service-Befehl ('rw') abgelehnt (:NA;).",
    )
