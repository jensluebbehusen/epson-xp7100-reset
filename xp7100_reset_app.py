"""Standalone launcher script for PyInstaller and direct execution."""

import os
import sys

# Allow direct execution via `python xp7100_reset_app.py` without installing first
_SRC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
if os.path.isdir(_SRC_DIR) and _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from xp7100_reset.cli import run_cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(run_cli())
