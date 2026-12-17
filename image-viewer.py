#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
"""image-viewer.py - Qt image viewer for jpg / png / gif / webp / svg and
Android vector drawables (.vd / .avd / .xml), with animation playback.

Usage:
    python3 image-viewer.py [image-file | folder] [--no-gl]
"""

import sys

from imageviewer.app import main

if __name__ == "__main__":
    sys.exit(main())
