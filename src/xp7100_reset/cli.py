"""Command-line interface (CLI) for xp7100-reset."""

from __future__ import annotations

import argparse
import logging
import sys
from typing import List, Optional

from epson_usb import EpsonUsbError

from .__version__ import __version__
from .core import (
    PrinterReport,
    ResetOutcome,
    get_usb_environment_summary,
    list_usb_candidates,
    open_xp7100_session,
    read_printer_report,
    reset_waste_counters,
    restore_from_backup_file,
    save_full_backup,
    temporary_service_reset,
)
from .profile import XP7100_PROFILE
from .simulator import create_xp7100_mock_config


def _print_report(report: PrinterReport, show_serial: bool = False) -> None:
    print("=" * 68)
    print(f"  Epson XP-7100 USB Diagnose & Zählerstatus (v{__version__})")
    print("=" * 68)
    print(f"  Verbindung     : {report.transport_desc}")
    print(
        f"  Erkanntes Gerät: {report.detected_model} "
        f"({'OK' if report.model_verified else 'UNGEPRÜFT'})"
    )
    print(f"  Firmware       : {report.firmware or 'n/v'}")
    if report.serial_number:
        masked = (
            report.serial_number
            if show_serial
            else (report.serial_number[:3] + "*" * max(0, len(report.serial_number) - 5) + report.serial_number[-2:])
        )
    else:
        masked = "n/v"
    print(f"  Seriennummer   : {masked}" + ("" if show_serial else "  (--show-serial für Klartext)"))
    print(f"  Druckerstatus  : {report.status_text}")
    if report.cartridges:
        print(f"  Patronen       : {', '.join(report.cartridges)}")
    print("-" * 68)

    if report.counters:
        print("  Resttintenzähler (Waste Ink Pads):")
        for c in report.counters:
            bar_len = 24
            filled = min(bar_len, int(round((c.percent / 100.0) * bar_len)))
            bar = "#" * filled + "-" * (bar_len - filled)
            hex_bytes = " ".join(f"0x{b:02X}" for b in c.raw_bytes)
            print(
                f"    * {c.label_de:<42}\n"
                f"      [{bar}] {c.percent:6.2f}%  ({c.raw_points} / {c.max_points} Punkte | Bytes: {hex_bytes})"
            )
    else:
        print("  Resttintenzähler konnten nicht aus dem EEPROM gelesen werden.")

    if report.stats:
        print("-" * 68)
        print("  Seitenzähler & Statistiken:")
        for name, val in report.stats.items():
            if val is not None:
                print(f"    * {name:<38}: {val}")

    if report.warnings:
        print("-" * 68)
        for w in report.warnings:
            print(f"  [WARNUNG] {w}")
    print("=" * 68)


def _print_outcome(outcome: ResetOutcome) -> None:
    print("-" * 68)
    status_tag = "[OK]" if outcome.success else "[FEHLER]"
    print(f"{status_tag} {outcome.message}")
    if outcome.backup_path:
        print(f"[BACKUP] Gespeichert unter: {outcome.backup_path}")
    if outcome.changes:
        print("\nEEPROM-Änderungsprotokoll:")
        for ch in outcome.changes:
            b_str = f"0x{ch.before:02X}" if ch.before is not None else "??"
            a_str = f"0x{ch.after:02X}" if ch.after is not None else "??"
            mark = "OK" if ch.ok else "FEHLGESCHLAGEN"
            print(f"  0x{ch.address:04X} : {b_str} -> Ziel 0x{ch.target:02X} (Gelesen: {a_str}) [{mark}]")
    print("-" * 68)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xp7100-reset",
        description=(
            "Epson XP-7100 Series (XP-7100/7105/7106) Resttintenzähler-Tool über USB (IEEE 1284.4 / D4).\n"
            "Ohne Aktions-Flag startet auf Windows/Desktop die grafische Oberfläche (GUI),\n"
            "oder nutze --status / --reset für die Kommandozeile."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Grafische Oberfläche (Tkinter GUI) starten",
    )
    parser.add_argument(
        "--list-usb",
        action="store_true",
        help="Verfügbare USB-Backends und erkannte Epson-USB-Schnittstellen auflisten",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Druckerstatus, Firmware und Resttintenzähler auslesen (nur lesend, sicher)",
    )
    parser.add_argument(
        "--backup",
        action="store_true",
        help="Vollständiges EEPROM-Backup (Bank 0 + XP-7100 Zusatzregister) als JSON speichern",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Resttintenzähler dauerhaft auf 0%% zurücksetzen (erstellt vorher automatisch ein Backup)",
    )
    parser.add_argument(
        "--temp-reset",
        action="store_true",
        help="Temporären Service-Reset ('rw') senden (hält bis zum nächsten Neustart)",
    )
    parser.add_argument(
        "--restore",
        metavar="BACKUP_JSON",
        help="Zähler-Zellen aus einer Backup-JSON-Datei wiederherstellen",
    )
    parser.add_argument(
        "--backup-dir",
        metavar="ORDNER",
        default=None,
        help="Zielordner für EEPROM-Backups (Standard: aktuelles Verzeichnis)",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Automatisches Backup vor --reset oder --restore überspringen (nicht empfohlen)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Trockenlauf: Prüft Verbindung und Adressen, schreibt aber nichts ins EEPROM",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Sicherheitsabfrage vor dem Zurücksetzen automatisch bestätigen",
    )
    parser.add_argument(
        "--force-model",
        action="store_true",
        help="Modellprüfung überspringen (nur verwenden, wenn sich ein XP-7100 abweichend meldet)",
    )
    parser.add_argument(
        "--show-serial",
        action="store_true",
        help="Seriennummer im Klartext anzeigen",
    )
    parser.add_argument(
        "--backend",
        choices=["usbprint", "libusb", "pyusb", "raw", "mock"],
        default=None,
        help="USB-Backend erzwingen (unter Windows ist 'usbprint' Standard ohne Treiberwechsel)",
    )
    parser.add_argument(
        "--device",
        default=None,
        help="Spezifischen USB-Gerätepfad angeben (aus --list-usb)",
    )
    parser.add_argument(
        "--interface",
        type=int,
        default=None,
        help="USB-Interface-Nummer für libusb/pyusb festlegen (z. B. 1)",
    )
    parser.add_argument(
        "--instance-id",
        default=None,
        help=r"Windows Geräteinstanzpfad (z. B. 'USB\VID_04B8&...') aus dem Geräte-Manager",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Simulierten XP-7100 (Mock-Drucker mit 100%% vollem Zähler) für Tests verwenden",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Detaillierte Debug-Logs für USB/D4-Pakete aktivieren",
    )
    return parser


def run_cli(argv: Optional[List[str]] = None) -> int:
    # Ensure clean UTF-8 umlaut output in Windows cmd/PowerShell consoles
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(errors="replace")
            except Exception:
                pass

    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="%(levelname)s [%(name)s]: %(message)s",
    )

    # Launch GUI if no CLI action was given (or --gui explicitly requested)
    has_cli_action = any(
        [
            args.list_usb,
            args.status,
            args.backup,
            args.reset,
            args.temp_reset,
            bool(args.restore),
        ]
    )
    if args.gui or not has_cli_action:
        # Hide the helper console window on Windows when user opens GUI via double-click
        if sys.platform == "win32" and not args.debug and getattr(sys, "frozen", False):
            try:
                import ctypes

                hwnd = ctypes.windll.kernel32.GetConsoleWindow()
                if hwnd:
                    ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
            except Exception:
                pass

        from .gui import launch_gui

        launch_gui(demo_mode=args.demo)
        return 0

    if args.list_usb:
        print("USB-Umgebung:")
        for line in get_usb_environment_summary().splitlines():
            print(f"  {line}")
        print("\nErkannte Epson USB-Schnittstellen:")
        cands = list_usb_candidates(backend=args.backend)
        if not cands:
            print("  (Kein angeschlossener Epson-Drucker über USB gefunden)")
        else:
            for c in cands:
                print(f"  - {c['label']}")
        return 0

    backend = "mock" if args.demo else args.backend
    mock_cfg = create_xp7100_mock_config() if backend == "mock" else None

    if (args.reset or args.restore or args.temp_reset) and not args.dry_run and not args.yes:
        print(
            "HINWEIS: Das Zurücksetzen des Zählers behebt nur die Softwaresperre.\n"
            "Bitte stelle sicher, dass das physische Resttintenkissen (Schwamm) gereinigt\n"
            "oder ersetzt wird, damit keine Tinte im Gerät ausläuft!"
        )
        reply = input("Möchtest du fortfahren? [j/N]: ").strip().lower()
        if reply not in ("j", "ja", "y", "yes"):
            print("Abgebrochen.")
            return 1

    try:
        with open_xp7100_session(
            profile=XP7100_PROFILE,
            device=args.device,
            backend=backend,
            interface=args.interface,
            instance_id=args.instance_id,
            dry_run=args.dry_run,
            mock_config=mock_cfg,
        ) as printer:
            if args.status:
                report = read_printer_report(printer, profile=XP7100_PROFILE)
                _print_report(report, show_serial=args.show_serial)

            if args.backup:
                bpath = save_full_backup(
                    printer,
                    profile=XP7100_PROFILE,
                    directory=args.backup_dir,
                )
                print(f"[OK] Vollständiges EEPROM-Backup gespeichert: {bpath}")

            if args.reset:
                outcome = reset_waste_counters(
                    printer,
                    profile=XP7100_PROFILE,
                    force_model=args.force_model,
                    take_backup=not args.no_backup,
                    backup_dir=args.backup_dir,
                )
                _print_outcome(outcome)
                if not outcome.success:
                    return 2
                if backend == "mock" and not args.dry_run:
                    print("\nStatus NACH dem Reset (Simulationsprüfung):")
                    _print_report(
                        read_printer_report(printer, profile=XP7100_PROFILE, include_stats=False),
                        show_serial=args.show_serial,
                    )

            if args.temp_reset:
                outcome = temporary_service_reset(printer, profile=XP7100_PROFILE)
                _print_outcome(outcome)
                if not outcome.success:
                    return 2

            if args.restore:
                outcome = restore_from_backup_file(
                    printer,
                    backup_file=args.restore,
                    profile=XP7100_PROFILE,
                    take_safety_backup=not args.no_backup,
                    backup_dir=args.backup_dir,
                )
                _print_outcome(outcome)
                if not outcome.success:
                    return 2

    except EpsonUsbError as exc:
        print(f"\n[USB/Protokoll-Fehler] {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("\nDurch Benutzer abgebrochen.", file=sys.stderr)
        return 130

    return 0
