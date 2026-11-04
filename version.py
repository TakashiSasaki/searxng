"""Identify the pinned backend and local adapter revision.

Copyright (c) 2026 佐々木隆志 (Takashi Sasaki) <takashi316@gmail.com> (https://x.com/TakashiSasaki)
"""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
BASE = "2026.10.30+ffa88e3ba"


def version():
    try:
        top = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "--show-toplevel"], text=True, stderr=subprocess.DEVNULL).strip()
        if Path(top).resolve() != ROOT:
            return BASE + ".local.archive"
        sha = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "--short=12", "HEAD"], text=True).strip()
        dirty = subprocess.check_output(["git", "-C", str(ROOT), "status", "--porcelain"], text=True).strip()
        return BASE + ".local." + sha + (".dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return BASE + ".local.archive"
