# Epson XP-7100 Series — USB Waste Ink Counter Resetter (`xp7100-reset`)

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue.svg)](https://www.python.org/)
[![Platform: Windows & Linux](https://img.shields.io/badge/Platform-Windows%2010%2F11%20%7C%20Linux-informational.svg)](#installation--schnellstart-windows)

Ein schlankes, freies Open-Source-Tool (**GUI + Kommandozeile**) zum Auslesen, Sichern und Zurücksetzen der Resttintenzähler (*Waste Ink Pad Counters*) bei Druckern der **Epson Expression Premium XP-7100 Serie** (`XP-7100`, `XP-7105`, `XP-7106`) über **USB**.

---

## Warum dieses Tool bei aktueller Firmware über USB funktioniert

Ab Firmware-Version **`YL25O7` (Juli 2024 und neuer)** hat Epson beim XP-7100 das `SNMP_SECURITY_ACCESS_ENABLE`-Flag aktiviert. Dadurch schlagen klassische Netzwerk-/WLAN-Tools über SNMP mit Fehlermeldungen wie `||:41:NA;` oder *„Invalid Printer Model Selected“* fehl.

Über das **USB-Kabel** spricht der Drucker jedoch weiterhin das dokumentierte **IEEE 1284.4 (D4) `EPSON-CTRL`-Protokoll**:
- **Kein Treiberwechsel unter Windows nötig:** Auf Windows 10/11 nutzt dieses Tool über die MIT-lizenzierte Open-Source-Bibliothek [`epson-usb`](https://pypi.org/project/epson-usb/) direkt die native Windows-`USBPRINT`-Schnittstelle (`SetupAPI` / `CreateFileW` via Python-Standardbibliothek `ctypes`). **Kein Zadig, kein WinUSB und kein Überschreiben des offiziellen Epson-Druckertreibers erforderlich!**
- **Automatischer Multi-Interface-Fallback:** Multifunktionsgeräte wie der XP-7100 veröffentlichen mehrere USB-Interfaces (`MI_00` Scanner, `MI_01` / `MI_02` Print & D4-Steuerkanal). Das Tool prüft automatisch alle vorhandenen USB-Kanäle, bis der D4-Handshake antwortet.
- **Maximale Sicherheit für das EEPROM:**
  1. **Modellprüfung** anhand der IEEE-1284 Device-ID (`MDL:XP-7100 Series`), bevor geschrieben wird.
  2. **Vorab-Leseprüfung** aller Zieladressen vor dem ersten Schreibbefehl.
  3. **Automatisches Voll-Backup** (Bank 0 `0x00..0xFF` + Bank-1-Flag `0x01ED`) als JSON-Datei vor jedem Reset.
  4. **Read-Back-Verifikation:** Jedes geschriebene Byte wird unmittelbar zurückgelesen und verglichen (schützt vor Firmwares, die `:OK;` antworten, ohne den Wert zu übernehmen).

> ⚠️ **Wichtiger Hardware-Hinweis:** Das Zurücksetzen des Zählers entfernt lediglich die Software-Sperre im EEPROM! Bitte reinige oder tausche zeitnah das physische Resttintenkissen (Schwamm / Wartungsbox), da überschüssige Tinte sonst im Inneren des Druckers überlaufen kann.

---

## Unterstützte Modelle & Technische EEPROM-Daten

| Eigenschaft | Wert beim Epson XP-7100 / XP-7105 / XP-7106 (`XP71X`) |
| :--- | :--- |
| **Factory Read-Key (`rkey`)** | `0x28, 0x05` (`[40, 5]`) |
| **Write-Key (`wkey`)** | `Mfvdpkvn` (Caesar `+1` von `"Leucojum"`) |
| **Haupt-Resttintenkissen (Main Pad)** | `0x0010` (Low-Byte), `0x0011` (High-Byte), Little-Endian, Limit `8450` (= 100 %) |
| **Randlos-Kissen (Borderless Pad)** | `0x0012` (Low-Byte), `0x0013` (High-Byte), Little-Endian, Limit `3370` (= 100 %) |
| **Spiegel- & Prüfregister** | `0x0006 -> 0x00`, `0x0014 -> 0x00`, `0x0015 -> 0x00` |
| **Wartungsschwellwerte** | `0x0034 -> 0x5E` (`94`), `0x0035 -> 0x5E` (`94`) |
| **Erweitertes Overflow-Flag (Bank 1)** | `0x01ED -> 0x00` (Dezimaladresse `493`) |
| **Seriennummer im EEPROM** | `0x00D8 .. 0x00E1` (10 ASCII-Zeichen) |

---

## Installation & Schnellstart (Windows 10 / 11)

### Vorbereitung am Drucker
1. Drucker mit einem **USB-Kabel** direkt an den PC anschließen und **einschalten**.
2. Sicherstellen, dass der normale Epson-Druckertreiber unter Windows installiert ist und **keine Druckaufträge** in der Windows-Druckerwarteschlange hängen (ggf. Warteschlange leeren und *Epson Status Monitor* schließen, damit der USB-Port frei ist).

### Option A: Doppelklick auf `start_windows.bat` (Empfohlen)
Voraussetzung: [Python 3.10+](https://www.python.org/downloads/) ist installiert (beim Setup Haken bei *„Add python.exe to PATH“* setzen).
1. Doppelklick auf **`start_windows.bat`**.
2. Beim ersten Start richtet das Skript automatisch eine saubere virtuelle Umgebung (`.venv_win`) ein, installiert `epson-usb` und öffnet die **grafische Oberfläche (GUI)**.

### Option B: Eigenständige `.exe` ohne Python-Installation bauen
Mit einem Doppelklick auf **`build_windows_exe.bat`** (oder automatisch über die enthaltene GitHub-Action [`.github/workflows/ci-and-release.yml`](.github/workflows/ci-and-release.yml)) wird per PyInstaller eine einzelne, portable Datei **`dist\xp7100-reset.exe`** erzeugt, die auf jedem Windows-PC ohne Python-Installation läuft.

---

## Bedienung über die Grafische Oberfläche (GUI)

```bash
python xp7100_reset_app.py
```

1. **Status & Zähler auslesen:** Liest Modell, Firmware, Status und den exakten Füllstand beider Resttintenkissen in Prozent sowie gedruckte Seiten aus.
2. **Trockenlauf (Dry-Run):** Optional aktivierbar, um den kompletten Ablauf gegen den echten Drucker zu testen, ohne ein einziges Byte im EEPROM zu verändern.
3. **Zähler auf 0% zurücksetzen:** Speichert automatisch eine Sicherungskopie (`xp7100_eeprom_backup_YYYYMMDD_HHMMSS.json`), setzt alle 10 Zähler-/Flag-Register des XP-7100 zurück und prüft jedes Byte per Read-Back.
4. **Drucker neu starten:** Nach erfolgreichem Reset den XP-7100 am Netzschalter **aus- und wieder einschalten**, damit die Firmware die neuen Zählerwerte übernimmt und der Fehler verschwindet.

*(Tipp: Über das Dropdown „USB-Anschluss“ steht jederzeit ein **Simulationsmodus** zur Verfügung, mit dem das Programm auch ohne angeschlossenen Drucker getestet werden kann.)*

---

## Bedienung über die Kommandozeile (CLI)

Nach der Installation (`pip install -e .`) steht der Befehl `xp7100-reset` bereit (alternativ `python xp7100_reset_app.py ...`):

```bash
# Erkannte Epson USB-Schnittstellen & Backends auflisten
xp7100-reset --list-usb

# Nur Status, Firmware, Statistiken und Resttintenzähler auslesen (100% lesend / sicher)
xp7100-reset --status

# Vollständiges EEPROM-Backup als JSON speichern
xp7100-reset --backup

# Trockenlauf (prüft USB-Verbindung & alle Zielregister ohne Schreibzugriff)
xp7100-reset --reset --dry-run

# Dauerhafter Reset auf 0% (legt vorher automatisch ein Backup an)
xp7100-reset --reset

# Temporärer Service-Reset ('rw'-Kommando, überbrückt Sperre bis zum nächsten Neustart)
xp7100-reset --temp-reset

# Wiederherstellung aus einer gespeicherten Backup-Datei
xp7100-reset --restore xp7100_eeprom_backup_20261125_193000.json

# Offline-Demonstration mit virtuellem XP-7100 (100% voller Zähler -> Reset auf 0%)
xp7100-reset --demo --status
xp7100-reset --demo --reset --yes
```

---

## Fehlerbehebung (Troubleshooting)

- **„DeviceBusyError“ / Port belegt unter Windows:**
  Beende im System-Tray (unten rechts neben der Uhr) den *Epson Status Monitor 3* und lösche eventuelle hängende Druckaufträge in der Windows-Druckerwarteschlange. Ziehe ggf. kurz das USB-Kabel ab und stecke es wieder ein.
- **Drucker zeigt nach dem Reset weiterhin den Fehler an:**
  Der Drucker liest die EEPROM-Werte erst beim **Kaltstart** neu ein. Schalte den XP-7100 über die Power-Taste komplett aus, warte 10 Sekunden und schalte ihn wieder ein. Prüfe danach erneut mit *Status & Zähler auslesen*.
- **Nutzung unter Linux:**
  Installiere `libusb-1.0-0` (`sudo apt install libusb-1.0-0 python3-tk`) und führe das Tool mit entsprechenden USB-Rechten (udev-Regel für Vendor `04b8` oder `sudo`) aus.

---

## Credits & Open-Source-Grundlagen

Dieses Projekt steht unter der **MIT-Lizenz** und baut auf der hervorragenden Vorarbeit der Open-Source-Community zur Epson-D4-/EPSON-CTRL-Protokollanalyse auf:
- **[`epson-usb`](https://pypi.org/project/epson-usb/)** von *Onur Kesim* & *Ircama* (MIT-Lizenz) — Reine Python-Implementierung des IEEE 1284.4 (D4) Protokolls und des treiberlosen Windows-`USBPRINT`-Transports.
- **[`Ircama/epson_print_conf`](https://github.com/Ircama/epson_print_conf)** — Dokumentation der `EPSON-CTRL`-Frames, `@BDC ST2`-Statuscodes und Read-Back-Verifikation.
- **[`atufi/reinkpy`](https://codeberg.org/atufi/reinkpy)** & **[`CiRIP/ez-reset`](https://github.com/CiRIP/ez-reset)** — Öffentliche Dokumentation der modellspezifischen EEPROM-Registerstrukturen.

---

## Lizenz & Haftungsausschluss

Veröffentlicht unter der [MIT License](LICENSE).
Dieses Projekt steht in keinerlei Verbindung zur Seiko Epson Corporation. Die Nutzung erfolgt auf eigene Gefahr; Änderungen am Drucker-EEPROM sollten stets zusammen mit einer physischen Wartung des Resttintenkissens durchgeführt werden.

## KI-Nutung bei der Erstellung
Dieses Tool wurde mithilfe von KI-Unterstützung erstellt und anschließend am echten Epson XP-7100 unter Windows 11 erfolgreich getestet. Der Zähler wurde zurück gesetzt und der Drucker druckt wieder.
