"""Tkinter GUI for Epson XP-7100 Waste Ink Counter Resetter (Windows / Desktop)."""

from __future__ import annotations

import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Callable, Dict, List, Optional

from epson_usb import EpsonUsbError
from epson_usb.backends.mock import MockTransport

from .__version__ import __version__
from .core import (
    PrinterReport,
    ResetOutcome,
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

AUTO_USB_LABEL = "Automatisch (Ersten Epson USB-Drucker öffnen)"
DEMO_USB_LABEL = "Simulationsmodus (Virtueller XP-7100 zum Testen)"


class XP7100ResetApp:
    """Main Tkinter GUI window."""

    def __init__(self, root: tk.Tk, demo_mode: bool = False) -> None:
        self.root = root
        self.root.title(f"Epson XP-7100 USB Waste Ink Resetter v{__version__}")
        self.root.geometry("820x700")
        self.root.minsize(760, 640)

        # Persistent mock transport so demo state persists across button clicks in GUI
        self._demo_transport = MockTransport(create_xp7100_mock_config())
        self._usb_map: Dict[str, Dict[str, str]] = {}
        self._busy = False

        self.selected_port = tk.StringVar(value=DEMO_USB_LABEL if demo_mode else AUTO_USB_LABEL)
        self.dry_run_var = tk.BooleanVar(value=False)
        self.show_serial_var = tk.BooleanVar(value=False)

        self.model_var = tk.StringVar(value="—")
        self.fw_var = tk.StringVar(value="—")
        self.serial_var = tk.StringVar(value="—")
        self.status_var = tk.StringVar(value="Noch nicht abgefragt")

        self.main_pct_var = tk.DoubleVar(value=0.0)
        self.main_txt_var = tk.StringVar(value="— / 8450 Punkte (— %)")
        self.border_pct_var = tk.DoubleVar(value=0.0)
        self.border_txt_var = tk.StringVar(value="— / 3370 Punkte (— %)")

        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_txt_var = tk.StringVar(value="Bereit.")

        self._configure_styles()
        self._build_ui()
        self._refresh_usb_ports(keep_demo=demo_mode)
        self._log(
            f"Willkommen bei xp7100-reset v{__version__} (MIT Open Source).\n"
            "Verbinde deinen Epson XP-7100 per USB-Kabel, schalte ihn ein und klicke auf "
            "'Status & Zähler auslesen'. Unter Windows wird kein Zadig/Treiberwechsel benötigt."
        )

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            if "vista" in style.theme_names():
                style.theme_use("vista")
            elif "clam" in style.theme_names():
                style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("Header.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("SubHeader.TLabel", font=("Segoe UI", 9))
        style.configure("Key.TLabel", font=("Segoe UI", 9, "bold"))
        style.configure("Val.TLabel", font=("Segoe UI", 9))
        style.configure("Primary.TButton", font=("Segoe UI", 9, "bold"), padding=(10, 6))
        style.configure("Action.TButton", font=("Segoe UI", 9), padding=(8, 6))

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        # Header
        hdr = ttk.Frame(container)
        hdr.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(
            hdr,
            text="Epson XP-7100 Series — USB Resttintenzähler-Tool",
            style="Header.TLabel",
        ).pack(anchor=tk.W)
        ttk.Label(
            hdr,
            text="Direkte USB-Kommunikation (IEEE 1284.4 / D4) • Funktioniert auch bei gesperrtem Netzwerk/SNMP aktueller Firmwares",
            style="SubHeader.TLabel",
        ).pack(anchor=tk.W, pady=(2, 0))

        # Connection Frame
        conn_frame = ttk.LabelFrame(container, text=" 1. USB-Verbindung & Optionen ", padding=10)
        conn_frame.pack(fill=tk.X, pady=(0, 10))

        row1 = ttk.Frame(conn_frame)
        row1.pack(fill=tk.X)
        ttk.Label(row1, text="USB-Anschluss:", width=15).pack(side=tk.LEFT)
        self.port_combo = ttk.Combobox(
            row1,
            textvariable=self.selected_port,
            state="readonly",
        )
        self.port_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.scan_btn = ttk.Button(
            row1,
            text="USB neu scannen",
            command=self._refresh_usb_ports,
        )
        self.scan_btn.pack(side=tk.LEFT)

        row2 = ttk.Frame(conn_frame)
        row2.pack(fill=tk.X, pady=(8, 0))
        ttk.Checkbutton(
            row2,
            text="Trockenlauf (Dry-Run: prüft alles, schreibt aber keine Daten ins EEPROM)",
            variable=self.dry_run_var,
        ).pack(side=tk.LEFT, padx=(0, 18))
        ttk.Checkbutton(
            row2,
            text="Seriennummer unzensiert anzeigen",
            variable=self.show_serial_var,
        ).pack(side=tk.LEFT)

        # Info & Counters Frame
        info_frame = ttk.LabelFrame(container, text=" 2. Geräteinformationen & Resttintenzähler ", padding=10)
        info_frame.pack(fill=tk.X, pady=(0, 10))

        grid = ttk.Frame(info_frame)
        grid.pack(fill=tk.X)
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(3, weight=1)

        ttk.Label(grid, text="Erkanntes Modell:", style="Key.TLabel").grid(row=0, column=0, sticky=tk.W, pady=2)
        ttk.Label(grid, textvariable=self.model_var, style="Val.TLabel").grid(row=0, column=1, sticky=tk.W, padx=(6, 16), pady=2)

        ttk.Label(grid, text="Firmware-Version:", style="Key.TLabel").grid(row=0, column=2, sticky=tk.W, pady=2)
        ttk.Label(grid, textvariable=self.fw_var, style="Val.TLabel").grid(row=0, column=3, sticky=tk.W, padx=(6, 0), pady=2)

        ttk.Label(grid, text="Seriennummer:", style="Key.TLabel").grid(row=1, column=0, sticky=tk.W, pady=2)
        ttk.Label(grid, textvariable=self.serial_var, style="Val.TLabel").grid(row=1, column=1, sticky=tk.W, padx=(6, 16), pady=2)

        ttk.Label(grid, text="Druckerstatus:", style="Key.TLabel").grid(row=1, column=2, sticky=tk.W, pady=2)
        ttk.Label(grid, textvariable=self.status_var, style="Val.TLabel").grid(row=1, column=3, sticky=tk.W, padx=(6, 0), pady=2)

        ttk.Separator(info_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)

        # Main pad bar
        c1_hdr = ttk.Frame(info_frame)
        c1_hdr.pack(fill=tk.X)
        ttk.Label(c1_hdr, text="Haupt-Resttintenkissen (Main Waste Pad — 0x10/0x11):", style="Key.TLabel").pack(side=tk.LEFT)
        ttk.Label(c1_hdr, textvariable=self.main_txt_var).pack(side=tk.RIGHT)
        self.main_bar = ttk.Progressbar(info_frame, maximum=100.0, variable=self.main_pct_var)
        self.main_bar.pack(fill=tk.X, pady=(3, 8))

        # Borderless pad bar
        c2_hdr = ttk.Frame(info_frame)
        c2_hdr.pack(fill=tk.X)
        ttk.Label(c2_hdr, text="Randlos-Resttintenkissen (Borderless Pad — 0x12/0x13):", style="Key.TLabel").pack(side=tk.LEFT)
        ttk.Label(c2_hdr, textvariable=self.border_txt_var).pack(side=tk.RIGHT)
        self.border_bar = ttk.Progressbar(info_frame, maximum=100.0, variable=self.border_pct_var)
        self.border_bar.pack(fill=tk.X, pady=(3, 2))

        # Action Buttons Frame
        act_frame = ttk.LabelFrame(container, text=" 3. Aktionen ", padding=10)
        act_frame.pack(fill=tk.X, pady=(0, 10))

        btn_row = ttk.Frame(act_frame)
        btn_row.pack(fill=tk.X)

        self.btn_read = ttk.Button(
            btn_row,
            text="Status & Zähler auslesen",
            style="Primary.TButton",
            command=self._on_read_clicked,
        )
        self.btn_read.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        self.btn_backup = ttk.Button(
            btn_row,
            text="EEPROM-Backup speichern",
            style="Action.TButton",
            command=self._on_backup_clicked,
        )
        self.btn_backup.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        self.btn_reset = ttk.Button(
            btn_row,
            text="Zähler auf 0% zurücksetzen",
            style="Primary.TButton",
            command=self._on_reset_clicked,
        )
        self.btn_reset.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        self.btn_restore = ttk.Button(
            btn_row,
            text="Backup einspielen...",
            style="Action.TButton",
            command=self._on_restore_clicked,
        )
        self.btn_restore.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        self.btn_temp = ttk.Button(
            btn_row,
            text="Temp. Reset (rw)",
            style="Action.TButton",
            command=self._on_temp_reset_clicked,
        )
        self.btn_temp.pack(side=tk.LEFT, padx=(6, 0))

        # Progress + Log Frame
        log_frame = ttk.LabelFrame(container, text=" Protokoll & Diagnose-Ausgabe ", padding=8)
        log_frame.pack(fill=tk.BOTH, expand=True)

        prog_row = ttk.Frame(log_frame)
        prog_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(prog_row, textvariable=self.progress_txt_var, width=32).pack(side=tk.LEFT)
        self.op_progress = ttk.Progressbar(prog_row, maximum=100.0, variable=self.progress_var)
        self.op_progress.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.log_box = scrolledtext.ScrolledText(
            log_frame,
            height=10,
            font=("Consolas", 9),
            state=tk.DISABLED,
            wrap=tk.WORD,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True)

    # ------------------------------------------------------------------ #
    #  Helpers
    # ------------------------------------------------------------------ #
    def _log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.insert(tk.END, f"[{stamp}] {text}\n")
        self.log_box.see(tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _set_busy(self, busy: bool, status_msg: str = "Bereit.") -> None:
        self._busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for widget in (
            self.btn_read,
            self.btn_backup,
            self.btn_reset,
            self.btn_restore,
            self.btn_temp,
            self.scan_btn,
        ):
            widget.configure(state=state)
        self.port_combo.configure(state="disabled" if busy else "readonly")
        self.progress_txt_var.set(status_msg)
        if not busy:
            self.progress_var.set(0.0)

    def _refresh_usb_ports(self, keep_demo: bool = False) -> None:
        candidates = list_usb_candidates()
        self._usb_map.clear()
        values: List[str] = [AUTO_USB_LABEL]
        for cand in candidates:
            lbl = cand["label"]
            self._usb_map[lbl] = cand
            values.append(lbl)
        values.append(DEMO_USB_LABEL)
        self.port_combo["values"] = values

        if keep_demo:
            self.selected_port.set(DEMO_USB_LABEL)
        elif self.selected_port.get() not in values:
            self.selected_port.set(AUTO_USB_LABEL)

    def _open_selected_printer(self):
        choice = self.selected_port.get()
        dry_run = self.dry_run_var.get()

        if choice == DEMO_USB_LABEL:
            from epson_usb import EpsonUsbPrinter

            return EpsonUsbPrinter(
                read_key=XP7100_PROFILE.read_key,
                write_key=XP7100_PROFILE.write_key_wire,
                transport=self._demo_transport,
                dry_run=dry_run,
                auto_open=True,
            )

        if choice in self._usb_map:
            info = self._usb_map[choice]
            iface = int(info["interface"]) if info.get("interface") else None
            return open_xp7100_session(
                profile=XP7100_PROFILE,
                device=info["path"] or None,
                backend=info["backend"] or None,
                interface=iface,
                dry_run=dry_run,
            )

        return open_xp7100_session(profile=XP7100_PROFILE, dry_run=dry_run)

    def _run_in_thread(self, title: str, worker: Callable[[], None]) -> None:
        if self._busy:
            return
        self._set_busy(True, title)

        def _target() -> None:
            try:
                worker()
            except EpsonUsbError as exc:
                self.root.after(0, lambda: self._log(f"FEHLER (USB/D4): {exc}"))
                self.root.after(
                    0,
                    lambda: messagebox.showerror(
                        "USB-Verbindungsfehler",
                        f"Kommunikation mit dem Drucker fehlgeschlagen:\n\n{exc}",
                    ),
                )
            except Exception as exc:  # pragma: no cover - defensive UI handler
                self.root.after(0, lambda: self._log(f"Unerwarteter Fehler: {exc}"))
                self.root.after(
                    0,
                    lambda: messagebox.showerror("Fehler", str(exc)),
                )
            finally:
                self.root.after(0, lambda: self._set_busy(False, "Bereit."))

        threading.Thread(target=_target, daemon=True).start()

    def _update_ui_from_report(self, report: PrinterReport) -> None:
        self.model_var.set(report.detected_model)
        self.fw_var.set(report.firmware or "n/v")
        if report.serial_number:
            if self.show_serial_var.get():
                self.serial_var.set(report.serial_number)
            else:
                s = report.serial_number
                self.serial_var.set(s[:3] + "*" * max(0, len(s) - 5) + s[-2:])
        else:
            self.serial_var.set("n/v")
        self.status_var.set(report.status_text)

        for c in report.counters:
            clamped = max(0.0, min(100.0, c.percent))
            txt = f"{c.raw_points} / {c.max_points} Punkte ({c.percent:.2f}%)"
            if c.key == "main_waste":
                self.main_pct_var.set(clamped)
                self.main_txt_var.set(txt)
            elif c.key == "borderless_waste":
                self.border_pct_var.set(clamped)
                self.border_txt_var.set(txt)

        lines = [
            f"Ausgelesen über {report.transport_desc}: Modell='{report.detected_model}', Firmware='{report.firmware}'",
            f"Status: {report.status_text}",
        ]
        for c in report.counters:
            lines.append(f"  • {c.label_de}: {c.percent:.2f}% ({c.raw_points}/{c.max_points})")
        if report.stats:
            stats_summary = ", ".join(
                f"{k}: {v}" for k, v in report.stats.items() if v is not None
            )
            if stats_summary:
                lines.append(f"  • Statistik: {stats_summary}")
        for w in report.warnings:
            lines.append(f"  ! WARNUNG: {w}")
        self._log("\n".join(lines))

    # ------------------------------------------------------------------ #
    #  Button Callbacks
    # ------------------------------------------------------------------ #
    def _on_read_clicked(self) -> None:
        def work() -> None:
            with self._open_selected_printer() as printer:
                report = read_printer_report(printer, profile=XP7100_PROFILE)
            self.root.after(0, lambda: self._update_ui_from_report(report))

        self._run_in_thread("Lese Druckerstatus & EEPROM...", work)

    def _on_backup_clicked(self) -> None:
        target_dir = filedialog.askdirectory(
            title="Zielordner für EEPROM-Backup auswählen",
            initialdir=os.getcwd(),
        )
        if not target_dir:
            return

        def _prog(done: int, total: int) -> None:
            pct = (done / max(1, total)) * 100.0
            self.root.after(0, lambda: self.progress_var.set(pct))
            self.root.after(
                0, lambda: self.progress_txt_var.set(f"Sichere EEPROM ({done}/{total})...")
            )

        def work() -> None:
            with self._open_selected_printer() as printer:
                path = save_full_backup(
                    printer,
                    profile=XP7100_PROFILE,
                    directory=target_dir,
                    progress=_prog,
                )
            self.root.after(0, lambda: self._log(f"Backup erfolgreich gespeichert:\n  {path}"))
            self.root.after(
                0,
                lambda: messagebox.showinfo(
                    "Backup gespeichert",
                    f"Vollständiges EEPROM-Backup wurde gespeichert unter:\n\n{path}",
                ),
            )

        self._run_in_thread("Erstelle EEPROM-Backup...", work)

    def _on_reset_clicked(self) -> None:
        dry = self.dry_run_var.get()
        if not dry:
            confirm = messagebox.askyesno(
                "Resttintenzähler auf 0% zurücksetzen?",
                "Möchtest du die Resttintenzähler des Epson XP-7100 jetzt dauerhaft auf 0% zurücksetzen?\n\n"
                "• Vor dem Schreiben wird automatisch ein vollständiges EEPROM-Backup im aktuellen Ordner angelegt.\n"
                "• Jedes geschriebene Byte wird anschließend per Read-Back überprüft.\n"
                "• WICHTIG: Reinige oder ersetze auch das physische Resttintenkissen (Schwamm), damit keine Tinte überläuft!\n"
                "• Schalte den Drucker nach dem Reset aus und wieder ein.",
            )
            if not confirm:
                return

        def _prog(done: int, total: int) -> None:
            pct = (done / max(1, total)) * 100.0
            self.root.after(0, lambda: self.progress_var.set(pct))
            self.root.after(
                0, lambda: self.progress_txt_var.set(f"Sicherheits-Backup ({done}/{total})...")
            )

        def work() -> None:
            with self._open_selected_printer() as printer:
                outcome = reset_waste_counters(
                    printer,
                    profile=XP7100_PROFILE,
                    take_backup=True,
                    progress=_prog,
                )
                report_after = (
                    read_printer_report(printer, profile=XP7100_PROFILE, include_stats=False)
                    if outcome.success
                    else None
                )

            def _finish() -> None:
                self._log_outcome(outcome)
                if report_after:
                    self._update_ui_from_report(report_after)
                if outcome.success:
                    messagebox.showinfo("Reset abgeschlossen", outcome.message)
                else:
                    messagebox.showerror("Reset fehlgeschlagen", outcome.message)

            self.root.after(0, _finish)

        self._run_in_thread("Setze Resttintenzähler zurück...", work)

    def _on_restore_clicked(self) -> None:
        backup_path = filedialog.askopenfilename(
            title="EEPROM-Backup JSON-Datei auswählen",
            initialdir=os.getcwd(),
            filetypes=[("JSON Backup", "*.json"), ("Alle Dateien", "*.*")],
        )
        if not backup_path:
            return

        if not self.dry_run_var.get():
            if not messagebox.askyesno(
                "Backup wiederherstellen?",
                f"Sollen die Zählerwerte aus folgender Datei in den Drucker zurückgeschrieben werden?\n\n{backup_path}",
            ):
                return

        def work() -> None:
            with self._open_selected_printer() as printer:
                outcome = restore_from_backup_file(
                    printer,
                    backup_file=backup_path,
                    profile=XP7100_PROFILE,
                    take_safety_backup=True,
                )
                report_after = (
                    read_printer_report(printer, profile=XP7100_PROFILE, include_stats=False)
                    if outcome.success
                    else None
                )

            def _finish() -> None:
                self._log_outcome(outcome)
                if report_after:
                    self._update_ui_from_report(report_after)
                if outcome.success:
                    messagebox.showinfo("Wiederherstellung erfolgreich", outcome.message)
                else:
                    messagebox.showerror("Wiederherstellung fehlgeschlagen", outcome.message)

            self.root.after(0, _finish)

        self._run_in_thread("Stelle Backup wieder her...", work)

    def _on_temp_reset_clicked(self) -> None:
        if not self.dry_run_var.get():
            if not messagebox.askyesno(
                "Temporärer Service-Reset ('rw')",
                "Der Befehl 'rw' hebt eine volle Wartungsbox-Sperre vorübergehend (bis zum nächsten Ausschalten) auf, "
                "ohne das EEPROM zu beschreiben.\n\nJetzt ausführen?",
            ):
                return

        def work() -> None:
            with self._open_selected_printer() as printer:
                outcome = temporary_service_reset(printer, profile=XP7100_PROFILE)

            def _finish() -> None:
                self._log_outcome(outcome)
                if outcome.success:
                    messagebox.showinfo("Temporärer Reset", outcome.message)
                else:
                    messagebox.showwarning("Temporärer Reset", outcome.message)

            self.root.after(0, _finish)

        self._run_in_thread("Sende temporären Service-Reset...", work)

    def _log_outcome(self, outcome: ResetOutcome) -> None:
        lines = [outcome.message]
        if outcome.backup_path:
            lines.append(f"  Sicherheits-Backup: {outcome.backup_path}")
        for ch in outcome.changes:
            b_hex = f"0x{ch.before:02X}" if ch.before is not None else "??"
            a_hex = f"0x{ch.after:02X}" if ch.after is not None else "??"
            lines.append(
                f"  EEPROM 0x{ch.address:04X}: {b_hex} -> 0x{ch.target:02X} "
                f"(Verifiziert: {a_hex}) [{'OK' if ch.ok else 'FEHLER'}]"
            )
        self._log("\n".join(lines))


def launch_gui(demo_mode: bool = False) -> None:
    """Create the root Tk window and enter the event loop."""
    root = tk.Tk()
    XP7100ResetApp(root, demo_mode=demo_mode)
    root.mainloop()
