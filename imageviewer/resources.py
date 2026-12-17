#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
"""Locate bundled files (icon, About animation, shaders) both from source and
when frozen by PyInstaller, which unpacks --add-data into sys._MEIPASS."""

import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def resource_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", _PROJECT_ROOT))
    return base / name


def load_shader(name: str) -> str:
    return resource_path("imageviewer/shaders/" + name).read_text(encoding="utf-8")
