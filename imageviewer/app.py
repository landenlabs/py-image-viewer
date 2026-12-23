#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
"""Main window: file navigation, animation playback, file actions, About."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import (
    QElapsedTimer, QEvent, QFileSystemWatcher, QSettings, QSize, Qt, QTimer,
)
from PyQt6.QtGui import (
    QAction, QActionGroup, QFont, QIcon, QImageReader, QKeySequence, QMovie,
)
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QSlider,
    QStyle, QToolBar, QVBoxLayout, QWidget,
)
from PyQt6.QtCore import QFile

from . import __version__, sources
from .browser import FileBrowser
from .openwith import OpenWithMenu
from .printing import PrintImageDialog
from .props import PropertiesPanel
from .canvas import BACKGROUNDS, FILTER_BICUBIC, FILTER_NAMES, configure_gl_surface, make_canvas
from .resources import resource_path

APP_NAME = "Image Viewer"
VERSION = "v" + __version__
SPEEDS = (0.25, 0.5, 1.0, 1.5, 2.0, 4.0)
CACHE_SIZE = 4           # decoded images kept for quick back/forward


def _build_date() -> str:
    """Release date: set-version.bash rewrites imageviewer/__init__.py on every
    release, so its mtime tracks the last publish."""
    try:
        from . import __file__ as init_file
        return datetime.fromtimestamp(Path(init_file).stat().st_mtime).strftime("%Y-%m-%d")
    except (OSError, ImportError):
        return "unknown"


def app_icon() -> QIcon:
    path = resource_path("icon.png")
    return QIcon(str(path)) if path.is_file() else QIcon()


def _fmt_time(ms: float) -> str:
    s = ms / 1000.0
    return "%d:%05.2f" % (int(s // 60), s % 60)


def _file_manager_name() -> str:
    return {"darwin": "Finder", "win32": "Explorer"}.get(sys.platform, "File Manager")


# ----------------------------------------------------------------------
# About dialog
# ----------------------------------------------------------------------

_DIALOG_WIDTH = 440
_ANIM_MAX_W = _DIALOG_WIDTH - 32

WEB_URL = "https://landenlabs.com"
GITHUB_URL = "https://github.com/landenlabs/py-image-viewer"
PRIVACY_URL = "https://landenlabs.github.io/py-image-viewer/privacy.html"
LICENSE_URL = "https://www.apache.org/licenses/LICENSE-2.0"


def _link_label(url: str, text: str = "") -> QLabel:
    lbl = QLabel('<a href="%s">%s</a>' % (url, text or url))
    lbl.setTextFormat(Qt.TextFormat.RichText)
    lbl.setOpenExternalLinks(True)
    return lbl


def _bold_label(text: str) -> QLabel:
    lbl = QLabel(text)
    f = lbl.font()
    f.setBold(True)
    lbl.setFont(f)
    return lbl


def _animation_display_size(path: Path) -> QSize:
    """Display size that preserves the animation's native aspect ratio."""
    native = QImageReader(str(path)).size()
    if not native.isValid() or native.width() == 0:
        return QSize(_ANIM_MAX_W, _ANIM_MAX_W)
    scale = min(1.0, _ANIM_MAX_W / native.width())
    return QSize(int(native.width() * scale), int(native.height() * scale))


class AboutDialog(QDialog):
    def __init__(self, parent=None, backend: str = ""):
        super().__init__(parent)
        self.setWindowTitle("About %s" % APP_NAME)
        self.setModal(True)
        self.setFixedWidth(_DIALOG_WIDTH)
        self._movie = None
        self._final_pixmap = None
        self._last_frame_num = -1

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(16, 16, 16, 16)

        # Animated logo (plays once, then freezes on the last frame).
        self._anim_label = QLabel()
        self._anim_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        anim_path = resource_path(os.path.join("screens", "landenlabs_400.webp"))
        if anim_path.exists():
            size = _animation_display_size(anim_path)
            self._anim_label.setFixedSize(size)
            self._movie = QMovie(str(anim_path))
            self._movie.setScaledSize(size)
            self._anim_label.setMovie(self._movie)
            self._movie.frameChanged.connect(self._on_frame_changed)
            root.addWidget(self._anim_label, alignment=Qt.AlignmentFlag.AlignCenter)

        header = QHBoxLayout()
        icon_lbl = QLabel()
        icon_lbl.setPixmap(app_icon().pixmap(48, 48))
        header.addWidget(icon_lbl)
        name_font = QFont()
        name_font.setPointSize(15)
        name_font.setBold(True)
        name_lbl = QLabel(APP_NAME)
        name_lbl.setFont(name_font)
        header.addWidget(name_lbl)
        header.addStretch(1)
        root.addLayout(header)

        desc = QLabel(
            "%s  —  Viewer for JPEG, PNG, GIF and WebP (with animation), ICO, ICNS, SVG, and "
            "Android VectorDrawable / AnimatedVectorDrawable files." % VERSION)
        desc.setWordWrap(True)
        root.addWidget(desc)

        form = QFormLayout()
        form.setSpacing(5)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.addRow(_bold_label("Author:"), QLabel("Dennis Lang"))
        form.addRow(_bold_label("Built:"), QLabel(_build_date()))
        if backend:
            form.addRow(_bold_label("Rendering:"), QLabel(backend))
        form.addRow(QLabel(""), QLabel("Created by LanDen Labs (2026)"))
        form.addRow(_bold_label("Copyright:"), QLabel("© 2026 LanDen Labs - Dennis Lang"))
        form.addRow(_bold_label("License:"), _link_label(LICENSE_URL, "Apache License 2.0"))
        form.addRow(_bold_label("Web:"), _link_label(WEB_URL))
        form.addRow(_bold_label("GitHub:"), _link_label(GITHUB_URL))
        form.addRow(_bold_label("Privacy:"), _link_label(PRIVACY_URL, "Privacy Policy"))
        root.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setDefault(True)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

    def showEvent(self, event):
        super().showEvent(event)
        if self._movie is not None:
            self._last_frame_num = -1
            self._final_pixmap = None
            self._movie.start()

    def _on_frame_changed(self, frame_num: int):
        # QMovie has no reliable "play once" for animated WebP; detect the
        # wrap back to frame 0 and freeze on the cached final frame.
        if self._movie is None:
            return
        if frame_num == 0 and self._last_frame_num > 0:
            self._movie.stop()
            if self._final_pixmap is not None:
                self._anim_label.setMovie(None)
                self._anim_label.setPixmap(self._final_pixmap)
            return
        self._final_pixmap = self._movie.currentPixmap()
        self._last_frame_num = frame_num


_SHORTCUTS_HTML = """
<h3>Navigation</h3>
<table cellspacing="4">
<tr><td><b>→</b> &nbsp; <b>Page Down</b></td><td>Next image</td></tr>
<tr><td><b>←</b> &nbsp; <b>Page Up</b></td><td>Previous image</td></tr>
<tr><td><b>Home</b> / <b>End</b></td><td>First / last image</td></tr>
</table>
<h3>View</h3>
<table cellspacing="4">
<tr><td><b>+</b> / <b>−</b>, mouse wheel, pinch</td><td>Zoom in / out (at the cursor)</td></tr>
<tr><td><b>0</b> &nbsp; <b>F</b></td><td>Zoom to fit (stays on for the next images)</td></tr>
<tr><td><b>1</b></td><td>Actual size (100%%)</td></tr>
<tr><td>Drag, trackpad scroll</td><td>Pan</td></tr>
<tr><td>Double-click</td><td>Toggle fit / 100%%</td></tr>
<tr><td><b>%s</b></td><td>Full screen</td></tr>
</table>
<h3>Animation</h3>
<table cellspacing="4">
<tr><td><b>Space</b></td><td>Play / pause</td></tr>
<tr><td><b>,</b> / <b>.</b></td><td>Step one frame back / forward</td></tr>
<tr><td><b>R</b></td><td>Rewind to the start</td></tr>
</table>
<h3>File</h3>
<table cellspacing="4">
<tr><td><b>%s</b></td><td>Print</td></tr>
<tr><td><b>F2</b></td><td>Rename</td></tr>
<tr><td><b>%s</b></td><td>Duplicate</td></tr>
<tr><td><b>Delete</b> / <b>%s</b></td><td>Move to Trash (all files selected in the Files panel)</td></tr>
</table>
<h3>Panels</h3>
<table cellspacing="4">
<tr><td><b>%s</b></td><td>Show / hide the Files panel (left)</td></tr>
<tr><td><b>%s</b></td><td>Show / hide the Properties panel (right)</td></tr>
<tr><td>⇧ / %s click</td><td>Select several files in the Files panel</td></tr>
<tr><td>Double-click a folder</td><td>Open it</td></tr>
</table>
"""


class RenameDialog(QDialog):
    """Asks for a new file name, with the name (not the extension) selected."""

    def __init__(self, parent, name: str):
        super().__init__(parent)
        self.setWindowTitle("Rename")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("New name for “%s”:" % name))
        self.edit = QLineEdit(name)
        self.edit.setMinimumWidth(360)
        stem = os.path.splitext(name)[0]
        self.edit.setSelection(0, len(stem))
        lay.addWidget(self.edit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def name(self) -> str:
        return self.edit.text().strip()


# ----------------------------------------------------------------------
# Main window
# ----------------------------------------------------------------------


class MainWindow(QMainWindow):
    def __init__(self, use_gl: bool = True):
        super().__init__()
        self.setWindowTitle("%s - %s - LanDen Labs 2026" % (APP_NAME, VERSION))
        self.setWindowIcon(app_icon())
        self.settings = QSettings("LanDenLabs", "ImageViewer")

        self.files: list[str] = []
        self.index = -1
        self.folder = ""
        self._cache: OrderedDict[str, tuple] = OrderedDict()   # path -> (stamp, source)

        self.canvas = make_canvas(use_gl, self)
        self.setCentralWidget(self.canvas)
        self.canvas.viewChanged.connect(self._update_status)
        self.canvas.cursorInfo.connect(self._on_cursor)
        self.canvas.fileDropped.connect(self.open_path)

        # Playback clock
        self.playing = False
        self.speed = 1.0
        self.t_ms = 0.0
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(15)
        self._timer.timeout.connect(self._tick)
        self._resume_after_scrub = False

        # Folder watcher: pick up files added / removed / renamed elsewhere.
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(lambda _p: self._rescan_timer.start())
        self._rescan_timer = QTimer(self)
        self._rescan_timer.setSingleShot(True)
        self._rescan_timer.setInterval(300)
        self._rescan_timer.timeout.connect(self._rescan)

        self._build_docks()
        self._build_actions()
        self._build_menus()
        self._build_toolbars()
        self._build_status()
        self._restore_settings()
        self._update_actions()
        self._update_status()

    # ---- UI construction -------------------------------------------------
    def _build_docks(self):
        self.setDockOptions(QMainWindow.DockOption.AnimatedDocks | QMainWindow.DockOption.AllowNestedDocks)
        self.browser = FileBrowser(self.settings, self)
        self.browser.fileSelected.connect(self._on_browser_file)
        self.browser.folderActivated.connect(self.open_path)
        self.browser.sortChanged.connect(self._on_sort_changed)
        self.browser.selectionChanged.connect(self._update_actions)
        self.browser_dock = QDockWidget("Files", self)
        self.browser_dock.setObjectName("files_dock")
        self.browser_dock.setWidget(self.browser)
        self.browser_dock.setMinimumWidth(150)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.browser_dock)

        self.props = PropertiesPanel(self.settings, self)
        self.props.message.connect(lambda m: self.statusBar().showMessage(m, 3000))
        self.props_dock = QDockWidget("Properties", self)
        self.props_dock.setObjectName("props_dock")
        self.props_dock.setWidget(self.props)
        self.props_dock.setMinimumWidth(180)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.props_dock)

    def _act(self, text, slot, shortcuts=(), checkable=False, icon=None, tip=None) -> QAction:
        a = QAction(text, self)
        if icon is not None:
            a.setIcon(self.style().standardIcon(icon))
        if shortcuts:
            a.setShortcuts([QKeySequence(s) for s in shortcuts])
        a.setCheckable(checkable)
        if tip:
            a.setToolTip(tip)
        a.triggered.connect(slot)
        self.addAction(a)     # shortcuts work in full screen without the menu bar
        return a

    def _build_actions(self):
        SP = QStyle.StandardPixmap
        self.a_open = self._act("&Open File…", self.open_file_dialog, [QKeySequence.StandardKey.Open],
                                icon=SP.SP_DialogOpenButton, tip="Open an image file (Ctrl+O)")
        self.a_open_dir = self._act("Open &Folder…", self.open_folder_dialog, ["Ctrl+Shift+O"],
                                    icon=SP.SP_DirOpenIcon, tip="Open a folder of images")
        self.a_print = self._act("&Print…", self.print_image, [QKeySequence.StandardKey.Print],
                                 tip="Print the image being viewed (Ctrl+P)")
        self.a_print.setIcon(QIcon.fromTheme(QIcon.ThemeIcon.DocumentPrint))   # text if there's none
        self.a_rename = self._act("&Rename…", self.rename_file, ["F2"])
        self.a_dup = self._act("D&uplicate", self.duplicate_file, ["Ctrl+D"])
        trash = "Recycle Bin" if sys.platform == "win32" else "Trash"
        self._delete_text = "Move to %s…" % trash
        self.a_delete = self._act(self._delete_text, self.delete_file,
                                  [QKeySequence.StandardKey.Delete, "Ctrl+Backspace"])
        self.a_reveal = self._act("Show in %s" % _file_manager_name(), self.reveal_file, ["Ctrl+Shift+R"])
        self.a_copy_path = self._act("Copy &Path", self.copy_path, ["Ctrl+Shift+C"])
        self.a_quit = self._act("&Quit", self.close, [QKeySequence.StandardKey.Quit])

        self.a_prev = self._act("&Previous Image", lambda: self.go(self.index - 1), ["Left", "PgUp"],
                                icon=SP.SP_ArrowBack, tip="Previous image (←)")
        self.a_next = self._act("&Next Image", lambda: self.go(self.index + 1), ["Right", "PgDown"],
                                icon=SP.SP_ArrowForward, tip="Next image (→)")
        self.a_first = self._act("&First Image", lambda: self.go(0), ["Home"])
        self.a_last = self._act("&Last Image", lambda: self.go(len(self.files) - 1), ["End"])
        self.a_refresh = self._act("&Refresh Folder", self._rescan, [QKeySequence.StandardKey.Refresh, "Ctrl+R"])

        self.a_zoom_in = self._act("Zoom &In", self.canvas.zoom_in, ["+", "=", QKeySequence.StandardKey.ZoomIn],
                                   tip="Zoom in (+)")
        self.a_zoom_out = self._act("Zoom &Out", self.canvas.zoom_out, ["-", QKeySequence.StandardKey.ZoomOut],
                                    tip="Zoom out (−)")
        self.a_fit = self._act("Zoom to &Fit", self.canvas.zoom_fit, ["0", "F", "Ctrl+0"],
                               tip="Zoom to fit the window (0)")
        self.a_actual = self._act("&Actual Size", self.canvas.zoom_actual, ["1", "Ctrl+1"],
                                  tip="Actual size, 100% (1)")
        self.a_full = self._act("&Full Screen", self.toggle_full_screen,
                                [QKeySequence.StandardKey.FullScreen, "F11"], checkable=True)
        self.a_files_panel = self.browser_dock.toggleViewAction()
        self.a_files_panel.setText("&Files Panel")
        self.a_files_panel.setShortcut(QKeySequence("Ctrl+Alt+1"))
        self.addAction(self.a_files_panel)
        self.a_props_panel = self.props_dock.toggleViewAction()
        self.a_props_panel.setText("&Properties Panel")
        self.a_props_panel.setShortcuts([QKeySequence("Ctrl+I"), QKeySequence("Ctrl+Alt+2")])
        self.addAction(self.a_props_panel)

        self.a_play = self._act("&Play", self.toggle_play, ["Space"], icon=SP.SP_MediaPlay,
                                tip="Play / pause (Space)")
        self.a_step_back = self._act("Step &Back", lambda: self.step(-1), [","], icon=SP.SP_MediaSeekBackward,
                                     tip="Previous frame (,)")
        self.a_step_fwd = self._act("Step &Forward", lambda: self.step(1), ["."], icon=SP.SP_MediaSeekForward,
                                    tip="Next frame (.)")
        self.a_rewind = self._act("&Rewind", self.rewind, ["R"], icon=SP.SP_MediaSkipBackward,
                                  tip="Rewind to the start (R)")
        self.a_loop = self._act("&Loop", lambda on: self.settings.setValue("loop", on), checkable=True)
        self.a_autoplay = self._act("&Auto-play Animations",
                                    lambda on: self.settings.setValue("autoplay", on), checkable=True)

        self.a_about = self._act("&About %s…" % APP_NAME, self.show_about)
        self.a_keys = self._act("&Keyboard Shortcuts…", self.show_shortcuts, ["F1"])

    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&File")
        # One menu object per place: a native menu bar can't share a submenu.
        self._open_with_menus = [OpenWithMenu(self.settings, self.selected_paths, self) for _ in range(2)]
        file_open_with, panel_open_with = (w.menuAction() for w in self._open_with_menus)
        for a in (self.a_open, self.a_open_dir, file_open_with, None, self.a_print, None,
                  self.a_rename, self.a_dup, self.a_delete, None,
                  self.a_reveal, self.a_copy_path, None, self.a_quit):
            m.addSeparator() if a is None else m.addAction(a)

        m = mb.addMenu("&View")
        for a in (self.a_files_panel, self.a_props_panel, None,
                  self.a_zoom_in, self.a_zoom_out, self.a_fit, self.a_actual, None):
            m.addSeparator() if a is None else m.addAction(a)
        im = m.addMenu("&Interpolation")
        self._filter_group = QActionGroup(self)
        self._filter_actions = {}
        for key, label in FILTER_NAMES.items():
            a = QAction(label, self, checkable=True)
            a.triggered.connect(lambda _c, k=key: self.set_filter(k))
            self._filter_group.addAction(a)
            im.addAction(a)
            self._filter_actions[key] = a
        bm = m.addMenu("&Background")
        self._bg_group = QActionGroup(self)
        self._bg_actions = {}
        for key, (label, _color) in BACKGROUNDS.items():
            a = QAction(label, self, checkable=True)
            a.triggered.connect(lambda _c, k=key: self.set_background(k))
            self._bg_group.addAction(a)
            bm.addAction(a)
            self._bg_actions[key] = a
        m.addSeparator()
        m.addAction(self.a_full)

        m = mb.addMenu("&Go")
        for a in (self.a_prev, self.a_next, self.a_first, self.a_last, None, self.a_refresh):
            m.addSeparator() if a is None else m.addAction(a)

        m = mb.addMenu("&Animation")
        for a in (self.a_play, self.a_step_back, self.a_step_fwd, self.a_rewind, None,
                  self.a_loop, self.a_autoplay):
            m.addSeparator() if a is None else m.addAction(a)

        m = mb.addMenu("&Help")
        m.addAction(self.a_keys)
        m.addAction(self.a_about)

        self.browser.set_context_actions([panel_open_with, None,
                                          self.a_rename, self.a_dup, self.a_delete, None,
                                          self.a_reveal, self.a_copy_path])

    def _build_toolbars(self):
        tb = QToolBar("Main", self)
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        tb.setIconSize(QSize(18, 18))
        self.addToolBar(tb)
        tb.addAction(self.a_open)
        tb.addAction(self.a_open_dir)
        tb.addAction(self.a_print)
        tb.addSeparator()
        tb.addAction(self.a_prev)
        tb.addAction(self.a_next)
        self.pos_label = QLabel("")
        self.pos_label.setMinimumWidth(56)
        self.pos_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tb.addWidget(self.pos_label)
        tb.addSeparator()
        for a, text in ((self.a_zoom_out, "−"), (self.a_zoom_in, "+"), (self.a_fit, "Fit"),
                        (self.a_actual, "1:1")):
            btn_action = QAction(text, self)
            btn_action.setToolTip(a.toolTip())
            btn_action.triggered.connect(a.trigger)
            tb.addAction(btn_action)
        self.zoom_label = QLabel("")
        self.zoom_label.setMinimumWidth(56)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tb.addWidget(self.zoom_label)

        # Animation toolbar (enabled only for animated images)
        at = QToolBar("Animation", self)
        at.setObjectName("anim_toolbar")
        at.setMovable(False)
        at.setIconSize(QSize(18, 18))
        self.addToolBarBreak()
        self.addToolBar(at)
        self.anim_toolbar = at
        at.addAction(self.a_rewind)
        at.addAction(self.a_step_back)
        at.addAction(self.a_play)
        at.addAction(self.a_step_fwd)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setMinimumWidth(200)
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderReleased.connect(self._on_slider_released)
        at.addWidget(self.slider)
        self.time_label = QLabel("")
        self.time_label.setMinimumWidth(170)
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        at.addWidget(self.time_label)
        self.speed_combo = QComboBox()
        for s in SPEEDS:
            self.speed_combo.addItem("%g×" % s, s)
        self.speed_combo.setCurrentIndex(SPEEDS.index(1.0))
        self.speed_combo.setToolTip("Playback speed")
        self.speed_combo.currentIndexChanged.connect(
            lambda i: setattr(self, "speed", self.speed_combo.itemData(i)))
        self.speed_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        at.addWidget(self.speed_combo)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def _build_status(self):
        sb = self.statusBar()
        self.info_label = QLabel("")
        self.cursor_label = QLabel("")
        self.cursor_label.setMinimumWidth(220)
        sb.addWidget(self.info_label, 1)
        sb.addPermanentWidget(self.cursor_label)

    def _restore_settings(self):
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1000, 760)
        self.a_loop.setChecked(self.settings.value("loop", True, type=bool))
        self.a_autoplay.setChecked(self.settings.value("autoplay", True, type=bool))
        self.set_filter(self.settings.value("filter", FILTER_BICUBIC, type=int))
        self.set_background(self.settings.value("background", "checker", type=str))
        state = self.settings.value("window_state")
        if state is None or not self.restoreState(state):
            # First run: docks only take a width once the window is laid out.
            QTimer.singleShot(0, lambda: self.resizeDocks(
                [self.browser_dock, self.props_dock], [270, 270], Qt.Orientation.Horizontal))

    def closeEvent(self, ev):
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("window_state", self.saveState())
        self.browser.shutdown()
        super().closeEvent(ev)

    # ---- settings-backed view options -----------------------------------
    def set_filter(self, key: int):
        if key not in FILTER_NAMES:
            key = FILTER_BICUBIC
        self.canvas.set_filter(key)
        self._filter_actions[key].setChecked(True)
        self.settings.setValue("filter", key)

    def set_background(self, key: str):
        if key not in BACKGROUNDS:
            key = "checker"
        self.canvas.set_background(key)
        self._bg_actions[key].setChecked(True)
        self.settings.setValue("background", key)

    def toggle_full_screen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()
        self.a_full.setChecked(self.isFullScreen())

    # ---- opening / navigation ----------------------------------------------
    def open_file_dialog(self):
        exts = " ".join("*" + e for e in sorted(sources.SUPPORTED_EXTS))
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Image", self.folder or self.settings.value("last_dir", str(Path.home())),
            "Images (%s);;All files (*)" % exts)
        if path:
            self.open_path(path)

    def open_folder_dialog(self):
        path = QFileDialog.getExistingDirectory(
            self, "Open Folder", self.folder or self.settings.value("last_dir", str(Path.home())))
        if path:
            self.open_path(path)

    def open_path(self, path: str):
        path = os.path.abspath(path)
        if os.path.isdir(path):
            folder, current = path, None
        elif os.path.isfile(path):
            folder, current = os.path.dirname(path), path
        else:
            QMessageBox.warning(self, APP_NAME, "Not found:\n%s" % path)
            return
        self._set_folder(folder)
        files = sources.list_images(folder)
        if current and current not in files:
            files.append(current)            # e.g. an .xml we didn't sniff as a drawable
        self.files = self.browser.sort_files(files)
        self.settings.setValue("last_dir", folder)
        self.browser.set_listing(folder, self.files, current or (self.files[0] if self.files else None))
        if not self.files:
            self.index = -1
            self._show(None, "No supported images in\n%s" % folder)
            return
        self.go(self.files.index(current) if current else 0)

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._reload_if_changed()

    def _reload_if_changed(self):
        """Show edits another program (Open With) saved to the current file."""
        path = self.current_path()
        hit = self._cache.get(path) if path else None
        try:
            if hit and hit[0] != self._stamp(path):
                self._rescan(select=path)
        except OSError:
            pass        # deleted: the folder watcher handles it

    def _on_browser_file(self, path: str):
        if path in self.files:
            self.go(self.files.index(path))

    def _on_sort_changed(self):
        """New sort order in the Files panel."""
        if not self.folder:
            return
        cur = self.current_path()
        self.files = self.browser.sort_files(self.files)
        if cur is not None:
            self.index = self.files.index(cur)
        self.browser.set_listing(self.folder, self.files, cur)
        self._update_actions()

    def _set_folder(self, folder: str):
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())
        self.folder = folder
        self._watcher.addPath(folder)

    def go(self, i: int):
        if not self.files:
            return
        i = max(0, min(len(self.files) - 1, i))
        self.index = i
        path = self.files[i]
        self.browser.set_current(path)
        try:
            src = self._load(path)
            self._show(src)
        except Exception as e:  # noqa: BLE001 - any decode error is shown in the canvas
            self._show(None, "Can't open %s\n\n%s" % (os.path.basename(path), e))

    def _stamp(self, path: str):
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)

    def _load(self, path: str):
        stamp = self._stamp(path)
        hit = self._cache.get(path)
        if hit and hit[0] == stamp:
            self._cache.move_to_end(path)
            return hit[1]
        # No QApplication.setOverrideCursor() wait cursor here: with PyQt6 6.11
        # on macOS 27 it aborts the process (SIGTRAP). Widget cursors are fine.
        src = sources.load(path)
        self._cache[path] = (stamp, src)
        while len(self._cache) > CACHE_SIZE:
            self._cache.popitem(last=False)
        return src

    def _show(self, src, message: str = ""):
        self.pause()
        self.t_ms = 0.0
        self.canvas.set_source(src, message)
        self.props.set_image(self.current_path(), src)
        if src is not None and src.warnings:
            self.statusBar().showMessage("; ".join(src.warnings), 8000)
        if src is not None and src.animated and self.a_autoplay.isChecked():
            self.play()
        self._update_actions()
        self._update_status()
        self._update_time()

    def current_path(self) -> str | None:
        if 0 <= self.index < len(self.files):
            return self.files[self.index]
        return None

    def _rescan(self, select: str | None = None):
        """Re-list the folder, keeping (or moving to) ``select`` / the current file."""
        if not self.folder:
            return
        keep = select or self.current_path()
        old_index = self.index
        self.files = self.browser.sort_files(sources.list_images(self.folder))
        self.browser.set_listing(self.folder, self.files, keep if keep in self.files else None)
        if keep in self.files:
            self.index = self.files.index(keep)
            if select:
                self.go(self.index)
            else:
                self._update_actions()
                self._update_status()
        elif self.files:
            self.go(min(max(old_index, 0), len(self.files) - 1))
        else:
            self.index = -1
            self._show(None, "No supported images in\n%s" % self.folder)

    # ---- file actions ------------------------------------------------------
    def _forget(self, path: str):
        self._cache.pop(path, None)

    def print_image(self):
        if self.source is None:
            return
        self.pause()        # print the frame on screen
        PrintImageDialog(self, self.settings, self.source, self.t_ms).exec()

    def rename_file(self):
        path = self.current_path()
        if not path:
            return
        old = os.path.basename(path)
        dlg = RenameDialog(self, old)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new = dlg.name()
        if not new or new == old:
            return
        if os.sep in new or (os.altsep and os.altsep in new) or new in (".", ".."):
            QMessageBox.warning(self, "Rename", "A file name can't contain “%s”." % os.sep)
            return
        dest = os.path.join(os.path.dirname(path), new)
        # A case-only rename on a case-insensitive disk "exists" but is the same file.
        if os.path.exists(dest) and not (new.lower() == old.lower() and os.path.samefile(path, dest)):
            QMessageBox.warning(self, "Rename", "“%s” already exists." % new)
            return
        try:
            os.rename(path, dest)
        except OSError as e:
            QMessageBox.warning(self, "Rename", "Can't rename “%s”:\n%s" % (old, e))
            return
        self._forget(path)
        self._rescan(select=dest)
        if dest not in self.files:     # renamed to an extension we don't list
            self.statusBar().showMessage("Renamed to %s (not a supported image, hidden)" % new, 6000)
        else:
            self.statusBar().showMessage("Renamed to %s" % new, 4000)

    def _copy_name(self, path: str) -> str:
        folder, name = os.path.split(path)
        stem, ext = os.path.splitext(name)
        n = 1
        while True:
            cand = os.path.join(folder, "%s copy%s%s" % (stem, "" if n == 1 else " %d" % n, ext))
            if not os.path.exists(cand):
                return cand
            n += 1

    def duplicate_file(self):
        path = self.current_path()
        if not path:
            return
        dest = self._copy_name(path)
        try:
            shutil.copy2(path, dest)
        except OSError as e:
            QMessageBox.warning(self, "Duplicate", "Can't duplicate “%s”:\n%s" % (os.path.basename(path), e))
            return
        self._rescan()
        self.statusBar().showMessage("Duplicated to %s" % os.path.basename(dest), 4000)

    def selected_paths(self) -> list[str]:
        """Files the File actions apply to: the Files panel selection when it's
        showing one, else the current image."""
        if self.browser_dock.isVisible():
            sel = [p for p in self.browser.selected_paths() if p in self.files]
            if sel:
                return sel
        cur = self.current_path()
        return [cur] if cur else []

    def delete_file(self):
        paths = self.selected_paths()
        if not paths:
            return
        trash = "Recycle Bin" if sys.platform == "win32" else "Trash"
        if len(paths) == 1:
            question = "Move “%s” to the %s?" % (os.path.basename(paths[0]), trash)
        else:
            names = "\n".join("  " + os.path.basename(p) for p in paths[:12])
            if len(paths) > 12:
                names += "\n  … and %d more" % (len(paths) - 12)
            question = "Move these %d files to the %s?\n\n%s" % (len(paths), trash, names)
        if QMessageBox.question(self, "Delete", question) != QMessageBox.StandardButton.Yes:
            return
        self.pause()
        cur = self.current_path()
        first = min(self.files.index(p) for p in paths)
        trashed, removed, failed = [], [], []
        for path in paths:
            result = QFile.moveToTrash(path)
            ok = result[0] if isinstance(result, tuple) else bool(result)
            (trashed if ok else failed).append(path)
        if failed:
            names = ", ".join("“%s”" % os.path.basename(p) for p in failed[:5])
            if len(failed) > 5:
                names += " and %d more" % (len(failed) - 5)
            if QMessageBox.warning(
                    self, "Delete", "Can't move %s to the %s.\nDelete permanently?" % (names, trash),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                for path in failed:
                    try:
                        os.remove(path)
                        removed.append(path)
                    except OSError as e:
                        QMessageBox.warning(self, "Delete", "Can't delete “%s”:\n%s" % (os.path.basename(path), e))
                        break
        gone = trashed + removed
        if not gone:
            return
        for path in gone:
            self._forget(path)
            self.files.remove(path)
        self.browser.set_listing(self.folder, self.files, None)
        if cur in self.files:
            self.index = self.files.index(cur)
            self.browser.set_current(cur)
            self._update_actions()
        elif self.files:
            # The file now at the position of the first deleted one becomes current.
            self.index = -1
            self.go(min(first, len(self.files) - 1))
        else:
            self.index = -1
            self._show(None, "No supported images in\n%s" % self.folder)
        what = os.path.basename(gone[0]) if len(gone) == 1 else "%d files" % len(gone)
        self.statusBar().showMessage(
            ("Moved %s to the %s" % (what, trash)) if trashed and not removed else "Deleted %s" % what, 4000)

    def reveal_file(self):
        path = self.current_path()
        if not path:
            return
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", "-R", path])
            elif sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(path)])
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, "Can't open the file manager:\n%s" % e)

    def copy_path(self):
        path = self.current_path()
        if path:
            QApplication.clipboard().setText(path)
            self.statusBar().showMessage("Copied %s" % path, 3000)

    # ---- playback ----------------------------------------------------------
    @property
    def source(self):
        return self.canvas.source

    def play(self):
        src = self.source
        if src is None or not src.animated:
            return
        if not src.endless and self.t_ms >= src.duration_ms:
            self.t_ms = 0.0
        self.playing = True
        self._clock.start()
        self._timer.start()
        self._update_play_icon()

    def pause(self):
        self.playing = False
        self._timer.stop()
        self._update_play_icon()

    def toggle_play(self):
        self.pause() if self.playing else self.play()

    def rewind(self):
        self._set_time(0.0)
        if self.playing:
            self._clock.restart()

    def step(self, direction: int):
        src = self.source
        if src is None or not src.animated:
            return
        self.pause()
        self._set_time(src.step(self.t_ms, direction))

    def _tick(self):
        src = self.source
        if src is None or not src.animated:
            self.pause()
            return
        t = self.t_ms + self._clock.restart() * self.speed
        if not src.endless and t >= src.duration_ms:
            if self.a_loop.isChecked():
                t %= src.duration_ms
            else:
                t = src.duration_ms
                self._set_time(t)
                self.pause()
                return
        self._set_time(t)

    def _set_time(self, t: float):
        src = self.source
        old_frame = src.frame_at(self.t_ms) if src else 0
        self.t_ms = t
        # Rasters only repaint when the frame changes; vectors every tick.
        if src is None or src.is_vector or src.frame_at(t) != old_frame or not self.playing:
            self.canvas.set_time(t)
        self._update_time()

    def _update_time(self):
        src = self.source
        if src is None or not src.animated:
            self.slider.blockSignals(True)
            self.slider.setRange(0, 0)
            self.slider.blockSignals(False)
            self.time_label.setText("")
            return
        dur = src.duration_ms
        pos = self.t_ms % dur if src.endless else min(self.t_ms, dur)
        self.slider.blockSignals(True)
        self.slider.setRange(0, int(dur))
        self.slider.setValue(int(pos))
        self.slider.blockSignals(False)
        if src.frame_count > 1:
            txt = "frame %d/%d   %s" % (src.frame_at(self.t_ms) + 1, src.frame_count, _fmt_time(pos))
        else:
            txt = "%s / %s" % (_fmt_time(self.t_ms if src.endless else pos), _fmt_time(dur))
        self.time_label.setText(txt)

    def _on_slider(self, v: int):
        self._set_time(float(v))
        self.canvas.set_time(float(v))

    def _on_slider_pressed(self):
        self._resume_after_scrub = self.playing
        self.pause()

    def _on_slider_released(self):
        if self._resume_after_scrub:
            self.play()

    def _update_play_icon(self):
        SP = QStyle.StandardPixmap
        self.a_play.setIcon(self.style().standardIcon(SP.SP_MediaPause if self.playing else SP.SP_MediaPlay))
        self.a_play.setText("&Pause" if self.playing else "&Play")

    # ---- status ------------------------------------------------------------
    def _update_actions(self):
        has = self.current_path() is not None
        n = len(self.files)
        for a in (self.a_rename, self.a_dup, self.a_reveal, self.a_copy_path):
            a.setEnabled(has)
        self.a_print.setEnabled(self.source is not None)
        n_sel = len(self.selected_paths())
        for w in self._open_with_menus:
            w.menuAction().setEnabled(n_sel > 0)
        self.a_delete.setEnabled(n_sel > 0)
        self.a_delete.setText(self._delete_text.replace("Move to", "Move %d Files to" % n_sel)
                              if n_sel > 1 else self._delete_text)
        self.a_prev.setEnabled(self.index > 0)
        self.a_next.setEnabled(0 <= self.index < n - 1)
        self.a_first.setEnabled(self.index > 0)
        self.a_last.setEnabled(0 <= self.index < n - 1)
        animated = bool(self.source and self.source.animated)
        for a in (self.a_play, self.a_step_back, self.a_step_fwd, self.a_rewind):
            a.setEnabled(animated)
        self.slider.setEnabled(animated)
        self.speed_combo.setEnabled(animated)
        self.pos_label.setText("%d / %d" % (self.index + 1, n) if n and self.index >= 0 else "")

    def _update_status(self):
        src = self.source
        self.zoom_label.setText("%d%%%s" % (round(self.canvas.zoom * 100), " fit" if self.canvas.fit_mode else "")
                                if src else "")
        path = self.current_path()
        if src is not None and path:
            self.info_label.setText("%s    %s" % (os.path.basename(path), src.describe()))
        elif path:
            self.info_label.setText(os.path.basename(path))
        else:
            self.info_label.setText("")

    def _on_cursor(self, text: str):
        self.cursor_label.setText(text)

    # ---- help --------------------------------------------------------------
    def show_about(self):
        AboutDialog(self, self.canvas.render_backend()).exec()

    def show_shortcuts(self):
        mac = sys.platform == "darwin"
        full = "Ctrl+⌘+F" if mac else "F11"
        print_key = "⌘P" if mac else "Ctrl+P"
        dup = "⌘D" if mac else "Ctrl+D"
        bksp = "⌘⌫" if mac else "Ctrl+Backspace"
        box = QMessageBox(self)
        box.setWindowTitle("%s Keyboard Shortcuts" % APP_NAME)
        box.setTextFormat(Qt.TextFormat.RichText)
        files_key = "⌥⌘1" if mac else "Ctrl+Alt+1"
        props_key = "⌘I" if mac else "Ctrl+I"
        multi = "⌘" if mac else "Ctrl"
        box.setText(_SHORTCUTS_HTML % (full, print_key, dup, bksp, files_key, props_key, multi))
        box.exec()


class ViewerApp(QApplication):
    """QApplication that forwards macOS "Open With" / Dock drops (QFileOpenEvent)."""

    def __init__(self, argv):
        super().__init__(argv)
        self.window: MainWindow | None = None
        self.pending: list[str] = []

    def event(self, ev):
        if ev.type() == ev.Type.FileOpen:
            path = ev.file() or ev.url().toLocalFile()
            if path:
                if self.window is not None:
                    self.window.open_path(path)
                else:
                    self.pending.append(path)
            return True
        return super().event(ev)


def _path_problem(path: str) -> str | None:
    """A readable reason ``path`` can't be opened, or None if it's fine."""
    if not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            return "no such folder (%s)" % parent
        return "no such file or folder"
    if os.path.isdir(path):
        if not os.access(path, os.R_OK | os.X_OK):
            return "permission denied (can't list this folder)"
    elif not os.path.isfile(path):
        return "not a regular file or folder"
    elif not os.access(path, os.R_OK):
        return "permission denied (can't read this file)"
    elif not sources.is_supported(path):
        return "not a supported image type (%s)" % (os.path.splitext(path)[1] or "no extension")
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="image-viewer",
        description="%s %s - view jpg, png, gif, webp, svg and Android vector drawables "
                    "(.vd .avd .xml)." % (APP_NAME, VERSION),
        epilog="A file opens with the rest of its folder available via Next / Previous. "
               "A folder opens at its first image.")
    ap.add_argument("path", nargs="?", help="image file to view, or folder to browse")
    ap.add_argument("--no-gl", action="store_true", help="draw with QPainter instead of OpenGL")
    ap.add_argument("--version", action="version", version="%s %s" % (APP_NAME, VERSION))
    args = ap.parse_args(argv)

    path = None
    if args.path:
        # Relative paths are taken from the current directory; ~ and ~user
        # are expanded here too, for when the shell didn't (e.g. quoted).
        path = os.path.abspath(os.path.expandvars(os.path.expanduser(args.path)))
        problem = _path_problem(path)
        if problem:
            print("image-viewer: %s: %s" % (args.path, problem), file=sys.stderr)
            return 2

    use_gl = not args.no_gl and not os.environ.get("IMAGEVIEWER_NO_GL")
    if use_gl:
        configure_gl_surface()
    app = ViewerApp(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("LanDen Labs")
    app.setWindowIcon(app_icon())
    win = MainWindow(use_gl=use_gl)
    app.window = win
    win.show()
    target = path or (app.pending[-1] if app.pending else None)
    if target:
        win.open_path(target)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
