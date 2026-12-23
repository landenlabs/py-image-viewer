#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
""""Open With" menu: send image files to another program (paint, editor ...).

  macOS    the applications registered for the file type, then Other…
  Windows  the system's own "How do you want to open this file?" dialog
  Linux    programs picked before, then Other…

Programs picked with Other… are remembered and listed next time.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from typing import Callable

from PyQt6.QtCore import QFileInfo, QProcess, QSettings
from PyQt6.QtWidgets import QFileDialog, QFileIconProvider, QMenu, QMessageBox

MAX_REMEMBERED = 6
_KEY = "open_with/apps"


def app_name(app: str) -> str:
    name = os.path.basename(app.rstrip("/"))
    return name[:-4] if name.endswith(".app") else name


def _launch_services_apps(path: str) -> tuple[list[str], str | None]:
    """(application bundles that can open ``path``, the default one). macOS only."""
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ls = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    ref, idx, boolean = ctypes.c_void_p, ctypes.c_long, ctypes.c_ubyte

    def bind(lib, name, res, *args):
        f = getattr(lib, name)
        f.restype, f.argtypes = res, args
        return f

    make_url = bind(cf, "CFURLCreateFromFileSystemRepresentation", ref, ref, ctypes.c_char_p, idx, boolean)
    url_path = bind(cf, "CFURLGetFileSystemRepresentation", boolean, ref, boolean, ctypes.c_char_p, idx)
    count = bind(cf, "CFArrayGetCount", idx, ref)
    item = bind(cf, "CFArrayGetValueAtIndex", ref, ref, idx)
    release = bind(cf, "CFRelease", None, ref)
    apps_for = bind(ls, "LSCopyApplicationURLsForURL", ref, ref, ctypes.c_uint32)
    default_for = bind(ls, "LSCopyDefaultApplicationURLForURL", ref, ref, ctypes.c_uint32, ref)
    ROLES_ALL = 0xFFFFFFFF

    def to_path(url) -> str:
        buf = ctypes.create_string_buffer(4096)
        return os.fsdecode(buf.value) if url_path(url, 1, buf, len(buf)) else ""

    raw = os.fsencode(path)
    url = make_url(None, raw, len(raw), 0)
    if not url:
        return [], None
    apps, default = [], None
    try:
        arr = apps_for(url, ROLES_ALL)
        if arr:
            apps = [to_path(item(arr, i)) for i in range(count(arr))]
            release(arr)
        d = default_for(url, ROLES_ALL, None)
        if d:
            default = to_path(d) or None
            release(d)
    finally:
        release(url)
    return [a for a in apps if a], default


def system_apps(path: str) -> tuple[list[str], str | None]:
    if sys.platform != "darwin":
        return [], None
    try:
        return _launch_services_apps(path)
    except (OSError, AttributeError):       # a future macOS without these calls
        return [], None


class OpenWithMenu(QMenu):
    """Submenu filled each time it opens. ``get_paths`` returns the files to open."""

    def __init__(self, settings: QSettings, get_paths: Callable[[], list[str]], parent):
        super().__init__("Open &With", parent)
        self.settings = settings
        self.get_paths = get_paths
        self._icons = QFileIconProvider()
        self.aboutToShow.connect(self.refresh)
        self.refresh()      # never empty: some platforms skip empty submenus

    def _remembered(self) -> list[str]:
        v = self.settings.value(_KEY) or []
        v = [v] if isinstance(v, str) else list(v)     # QSettings unwraps 1-item lists
        return [a for a in v if os.path.exists(a)]

    def refresh(self):
        self.clear()
        paths = self.get_paths()
        if sys.platform == "win32":
            self.addAction("Choose Application…").triggered.connect(lambda: self._windows_dialog())
            return
        apps, default = system_apps(paths[0]) if paths else ([], None)
        by_name: dict[str, str] = {}         # one entry per name (old copies, disk images ...)
        for a in ([default] if default else []) + self._remembered() + apps:
            by_name.setdefault(app_name(a), a)
        if default:
            by_name.pop(app_name(default))
            self._add_app(default, app_name(default) + " (default)")
            self.addSeparator()
        for name in sorted(by_name, key=str.lower):
            self._add_app(by_name[name], name)
        self.addSeparator()
        self.addAction("Other…").triggered.connect(lambda: self._choose())

    def _add_app(self, app: str, label: str):
        a = self.addAction(self._icons.icon(QFileInfo(app)), label.replace("&", "&&"))
        a.setToolTip(app)
        a.triggered.connect(lambda _c=False: self.open_in(app))

    def _choose(self):
        mac = sys.platform == "darwin"
        app, _ = QFileDialog.getOpenFileName(
            self.parentWidget(), "Open With", "/Applications" if mac else "/usr/bin",
            "Applications (*.app)" if mac else "All files (*)")
        if not app:
            return
        apps = [app] + [a for a in self._remembered() if a != app]
        self.settings.setValue(_KEY, apps[:MAX_REMEMBERED])
        self.open_in(app)

    def _fail(self, what: str, why: str = ""):
        QMessageBox.warning(self.parentWidget(), "Open With", ("Can't open %s.\n%s" % (what, why)).strip())

    def open_in(self, app: str):
        paths = self.get_paths()
        if not paths:
            return
        if sys.platform != "darwin":
            ok = QProcess.startDetached(app, paths)
            if not (ok[0] if isinstance(ok, tuple) else ok):
                self._fail(app_name(app))
            return
        # "open" exits once the app has been told; report its error if it fails.
        proc = QProcess(self)

        def done(code, _status):
            if code:
                self._fail(app_name(app), bytes(proc.readAllStandardError()).decode("utf-8", "replace"))
            proc.deleteLater()

        proc.finished.connect(done)
        proc.start("/usr/bin/open", ["-a", app] + paths)

    def _windows_dialog(self):
        paths = self.get_paths()
        if not paths:
            return
        # The system dialog takes one file. OpenAs_RunDLL reads the rest of the
        # command line as the path, so it must not be quoted.
        try:
            subprocess.Popen("rundll32.exe shell32.dll,OpenAs_RunDLL " + os.path.normpath(paths[0]))
        except OSError as e:
            self._fail(os.path.basename(paths[0]), str(e))
