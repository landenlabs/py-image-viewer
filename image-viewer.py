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

import os
import sys

# Find the imageviewer/ package beside the real script, even when this file is
# run through a symlink (e.g. ~/opt/bin/image-viewer.py -> the project copy).
_HERE = os.path.dirname(os.path.realpath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    from imageviewer.app import main
except ModuleNotFoundError as e:
    if e.name == "imageviewer":
        sys.exit("image-viewer: can't find the 'imageviewer' package next to %s\n"
                 "This script is only a launcher; it needs the imageviewer/ folder beside it.\n"
                 "Symlink it instead of copying it, e.g.:\n"
                 "    ln -sf /path/to/py-image-viewer/image-viewer.py ~/opt/bin/image-viewer.py"
                 % os.path.realpath(__file__))
    if e.name and e.name.startswith("PyQt6"):
        sys.exit("image-viewer: PyQt6 is not installed. Run:  pip3 install -r requirements.txt")
    raise

if __name__ == "__main__":
    sys.exit(main())
