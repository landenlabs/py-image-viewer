#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
"""Left side panel: the images (and sub-folders) of the current folder.

Three views over one model:
  List     names with a small file-type icon
  Details  name, type, date modified and size columns (click a header to sort)
  Icons    thumbnails, rendered on a background thread pool

The panel owns the sort order (``sort_files``) so Next / Previous in the main
window walk the images in the same order the panel shows them.
"""

from __future__ import annotations

import os
from datetime import datetime

from PyQt6.QtCore import (
    QAbstractTableModel, QFileInfo, QItemSelection, QItemSelectionModel, QModelIndex,
    QObject, QRunnable, QSettings, QSize, Qt, QThreadPool, pyqtSignal,
)
from PyQt6.QtGui import QAction, QActionGroup, QIcon, QImage, QImageReader, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QFileIconProvider, QHBoxLayout, QHeaderView, QLabel, QListView,
    QMenu, QSlider, QStackedWidget, QStyle, QToolButton, QTreeView, QVBoxLayout, QWidget,
)

from . import sources

MODE_LIST, MODE_DETAILS, MODE_ICONS = "list", "details", "icons"
MODES = (MODE_LIST, MODE_DETAILS, MODE_ICONS)

COL_NAME, COL_TYPE, COL_DATE, COL_SIZE = range(4)
COLUMNS = ("Name", "Type", "Date Modified", "Size")
SORT_KEYS = ("name", "type", "date", "size")      # indexed by column

THUMB_MIN, THUMB_MAX, THUMB_DEFAULT = 48, 256, 96

PathRole = Qt.ItemDataRole.UserRole + 1

_TYPE_NAMES = {
    ".jpg": "JPEG image", ".jpeg": "JPEG image", ".png": "PNG image", ".gif": "GIF image",
    ".webp": "WebP image", ".bmp": "BMP image", ".svg": "SVG image", ".svgz": "SVG image (gzip)",
    ".ico": "Windows icon", ".icns": "macOS icon",
    ".vd": "Vector drawable", ".avd": "Animated vector", ".xml": "Android drawable",
}


def human_size(n: int) -> str:
    if n < 1024:
        return "%d B" % n
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return ("%.0f %s" if n >= 100 else "%.1f %s") % (n, unit)
    return ""


def type_name(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return _TYPE_NAMES.get(ext, (ext[1:].upper() + " file") if ext else "File")


def make_thumbnail(path: str, size: int) -> QImage:
    """A thumbnail no larger than size x size (first frame of animations).

    Runs on a worker thread: only QImage / QImageReader / QPainter-on-QImage here.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext in sources.RASTER_EXTS:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        if sources.is_icon(reader):
            img, _sizes = sources.read_icon(reader)
        else:
            native = reader.size()
            if native.isValid() and (native.width() > size or native.height() > size):
                # Decoding straight to the small size is much faster for JPEG.
                reader.setScaledSize(native.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio))
            img = reader.read()
        if not img.isNull() and (img.width() > size or img.height() > size):
            img = img.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        return img
    src = sources.load(path)
    w, h = src.size.width(), src.size.height()
    scale = size / max(w, h, 1e-6)
    return sources.render_to_image(src, max(1, round(w * scale)), max(1, round(h * scale)))


class _ThumbSignals(QObject):
    done = pyqtSignal(str, object, QImage)      # path, cache key, image (null on failure)


class _ThumbJob(QRunnable):
    def __init__(self, path: str, key, size: int, signals: _ThumbSignals):
        super().__init__()
        self.path, self.key, self.size, self.signals = path, key, size, signals

    def run(self):
        try:
            img = make_thumbnail(self.path, self.size)
        except Exception:  # noqa: BLE001 - a bad file just keeps its generic icon
            img = QImage()
        self.signals.done.emit(self.path, self.key, img)


class _Entry:
    __slots__ = ("path", "name", "is_dir", "is_parent", "size", "mtime", "mtime_ns", "type")

    def __init__(self, path: str, is_dir: bool, is_parent: bool = False):
        self.path = path
        self.is_parent = is_parent
        self.name = ".." if is_parent else (os.path.basename(path) or path)
        self.is_dir = is_dir or is_parent
        try:
            st = os.stat(path)
            self.size, self.mtime, self.mtime_ns = st.st_size, st.st_mtime, st.st_mtime_ns
        except OSError:
            self.size, self.mtime, self.mtime_ns = 0, 0.0, 0
        self.type = "Parent folder" if is_parent else "Folder" if self.is_dir else type_name(path)


class FolderModel(QAbstractTableModel):
    """Rows are ".." (parent), sub-folders, then image files, in the order given."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries: list[_Entry] = []
        self._rows: dict[str, int] = {}
        self._icons = QFileIconProvider()
        self._ext_icons: dict[str, QIcon] = {}
        self._dir_icon = self._icons.icon(QFileIconProvider.IconType.Folder)
        self._up_icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogToParent)
        self.icon_mode = False
        self.thumb_size = THUMB_DEFAULT
        self._thumbs: dict[str, tuple] = {}         # path -> (key, QIcon)
        self._pending: set = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, min(4, (os.cpu_count() or 2) - 1)))
        self._signals = _ThumbSignals(self)
        self._signals.done.connect(self._on_thumb)

    # ---- content ---------------------------------------------------------
    def set_entries(self, entries: list[_Entry], new_folder: bool):
        self.beginResetModel()
        if new_folder:
            self._pool.clear()
            self._thumbs.clear()
            self._pending.clear()
        self.entries = entries
        self._rows = {e.path: i for i, e in enumerate(entries)}
        self.endResetModel()

    def row_of(self, path: str) -> int:
        return self._rows.get(path, -1)

    def entry(self, row: int) -> _Entry | None:
        return self.entries[row] if 0 <= row < len(self.entries) else None

    def set_icon_mode(self, on: bool, size: int):
        changed = on != self.icon_mode or size != self.thumb_size
        self.icon_mode, self.thumb_size = on, size
        if changed and self.entries:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.entries) - 1, 0),
                                  [Qt.ItemDataRole.DecorationRole])

    # ---- QAbstractTableModel -------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        e = self.entry(index.row())
        if e is None:
            return None
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_NAME:
                return e.name
            if col == COL_TYPE:
                return e.type
            if col == COL_DATE:
                return datetime.fromtimestamp(e.mtime).strftime("%Y-%m-%d %H:%M") if e.mtime else ""
            if col == COL_SIZE:
                return "" if e.is_dir else human_size(e.size)
        elif role == Qt.ItemDataRole.DecorationRole and col == COL_NAME:
            return self._decoration(e)
        elif role == Qt.ItemDataRole.TextAlignmentRole and col == COL_SIZE:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif role == Qt.ItemDataRole.ToolTipRole:
            if e.is_parent:
                return "Up to %s" % e.path
            if e.is_dir:
                return e.name
            return "%s\n%s  ·  %s\n%s" % (
                e.name, e.type, human_size(e.size),
                datetime.fromtimestamp(e.mtime).strftime("%Y-%m-%d %H:%M:%S") if e.mtime else "")
        elif role == PathRole:
            return e.path
        return None

    # ---- icons / thumbnails --------------------------------------------------
    def _decoration(self, e: _Entry) -> QIcon:
        if e.is_parent:
            return self._up_icon
        if e.is_dir:
            return self._dir_icon
        if self.icon_mode:
            key = (e.mtime_ns, e.size, self.thumb_size)
            hit = self._thumbs.get(e.path)
            if hit is not None and hit[0] == key:
                return hit[1]
            if (e.path, key) not in self._pending:
                self._pending.add((e.path, key))
                self._pool.start(_ThumbJob(e.path, key, self.thumb_size, self._signals))
            if hit is not None:
                return hit[1]          # stale (other size) until the new one lands
        ext = os.path.splitext(e.name)[1].lower()
        icon = self._ext_icons.get(ext)
        if icon is None:
            icon = self._icons.icon(QFileInfo(e.path))
            if icon.isNull():
                icon = self._icons.icon(QFileIconProvider.IconType.File)
            self._ext_icons[ext] = icon
        return icon

    def _on_thumb(self, path: str, key, img: QImage):
        self._pending.discard((path, key))
        row = self._rows.get(path, -1)
        if row < 0 or key[2] != self.thumb_size:
            return
        if img.isNull():
            icon = self._ext_icons.get(os.path.splitext(path)[1].lower()) or QIcon()
        else:
            icon = QIcon(QPixmap.fromImage(img))
        self._thumbs[path] = (key, icon)
        idx = self.index(row, COL_NAME)
        self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])

    def shutdown(self):
        self._pool.clear()
        self._pool.waitForDone(2000)


class ElidedLabel(QLabel):
    """Shows the start and end of a long path, eliding the middle."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ""
        self.setMinimumWidth(20)

    def set_full_text(self, text: str):
        self._full = text
        self.setToolTip(text)
        self._elide()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._elide()

    def _elide(self):
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, self.width()))


class FileBrowser(QWidget):
    fileSelected = pyqtSignal(str)          # user moved the current item to an image
    folderActivated = pyqtSignal(str)       # user opened a folder (double-click / Enter / Up)
    sortChanged = pyqtSignal()
    selectionChanged = pyqtSignal()

    def __init__(self, settings: QSettings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.folder = ""
        self._syncing = False
        self._context_actions: list[QAction | None] = []
        self.sort_key = settings.value("browser/sort_key", "name", type=str)
        if self.sort_key not in SORT_KEYS:
            self.sort_key = "name"
        self.sort_ascending = settings.value("browser/sort_ascending", True, type=bool)

        self.model = FolderModel(self)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)

        # Row 1: Up, folder path
        SP = QStyle.StandardPixmap
        row = QHBoxLayout()
        row.setSpacing(2)
        self.up_btn = self._tool_button(SP.SP_FileDialogToParent, "Parent folder (Backspace)")
        self.up_btn.clicked.connect(self._go_up)
        row.addWidget(self.up_btn)
        self.path_label = ElidedLabel()
        row.addWidget(self.path_label, 1)
        lay.addLayout(row)

        # Row 2: view mode buttons, sort menu, thumbnail size
        row = QHBoxLayout()
        row.setSpacing(2)
        self._mode_buttons: dict[str, QToolButton] = {}
        for mode, icon, tip in ((MODE_LIST, SP.SP_FileDialogListView, "List"),
                                (MODE_DETAILS, SP.SP_FileDialogDetailedView, "Details (name, type, date, size)"),
                                (MODE_ICONS, SP.SP_FileDialogContentsView, "Icons (thumbnails)")):
            b = self._tool_button(icon, tip)
            b.setCheckable(True)
            b.clicked.connect(lambda _c, m=mode: self.set_mode(m))
            row.addWidget(b)
            self._mode_buttons[mode] = b

        self.sort_btn = QToolButton()
        self.sort_btn.setText("Sort")
        self.sort_btn.setToolTip("Sort order (also used by Next / Previous)")
        self.sort_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.sort_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.sort_btn.setMenu(self._build_sort_menu())
        row.addWidget(self.sort_btn)

        self.thumb_slider = QSlider(Qt.Orientation.Horizontal)
        self.thumb_slider.setRange(THUMB_MIN, THUMB_MAX)
        self.thumb_slider.setSingleStep(8)
        self.thumb_slider.setPageStep(32)
        self.thumb_slider.setToolTip("Thumbnail size")
        self.thumb_slider.setMinimumWidth(60)
        self.thumb_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.thumb_slider.setValue(settings.value("browser/thumb_size", THUMB_DEFAULT, type=int))
        self.thumb_slider.valueChanged.connect(self._on_thumb_size)
        row.addWidget(self.thumb_slider, 1)
        row.addStretch(0)
        lay.addLayout(row)

        # Views
        self.list_view = QListView()
        self.list_view.setModel(self.model)
        self.list_view.setModelColumn(COL_NAME)
        self.list_view.setUniformItemSizes(True)

        self.tree_view = QTreeView()
        self.tree_view.setModel(self.model)
        self.tree_view.setRootIsDecorated(False)
        self.tree_view.setItemsExpandable(False)
        self.tree_view.setUniformRowHeights(True)
        self.tree_view.setAllColumnsShowFocus(True)
        self.tree_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        hdr = self.tree_view.header()
        hdr.setStretchLastSection(True)
        for c in range(len(COLUMNS)):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
        hdr.resizeSection(COL_NAME, 180)
        hdr.resizeSection(COL_TYPE, 110)
        hdr.resizeSection(COL_DATE, 125)
        hdr.resizeSection(COL_SIZE, 70)
        hdr.setSectionsClickable(True)
        hdr.setSortIndicatorShown(True)
        hdr.sectionClicked.connect(self._on_header_clicked)

        for v in (self.list_view, self.tree_view):
            v.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            v.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            v.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            v.customContextMenuRequested.connect(lambda pos, view=v: self._context_menu(view, pos))
            v.activated.connect(self._on_activated)
            v.selectionModel().currentChanged.connect(self._on_current_changed)
            v.selectionModel().selectionChanged.connect(lambda *_a: self.selectionChanged.emit())

        self.stack = QStackedWidget()
        self.stack.addWidget(self.list_view)
        self.stack.addWidget(self.tree_view)
        lay.addWidget(self.stack, 1)

        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color: gray;")
        lay.addWidget(self.count_label)

        # Backspace / Alt+Up: parent folder (while the panel has focus).
        for keys in (QKeySequence(Qt.Key.Key_Backspace), QKeySequence("Alt+Up")):
            sc = QShortcut(keys, self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(self._go_up)

        self.mode = ""
        mode = settings.value("browser/mode", MODE_LIST, type=str)
        self.set_mode(mode if mode in MODES else MODE_LIST)
        self._sync_sort_ui()

    def _tool_button(self, icon, tip: str) -> QToolButton:
        b = QToolButton()
        b.setIcon(self.style().standardIcon(icon))
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return b

    # ---- mode ------------------------------------------------------------
    def view(self) -> QAbstractItemView:
        return self.tree_view if self.mode == MODE_DETAILS else self.list_view

    def set_mode(self, mode: str):
        if mode not in MODES:
            return
        old_view = self.view() if self.mode else None
        rows = self._selected_rows(old_view) if old_view else []
        cur = old_view.currentIndex().row() if old_view else -1
        self.mode = mode
        for m, b in self._mode_buttons.items():
            b.setChecked(m == mode)
        icons = mode == MODE_ICONS
        lv = self.list_view
        if icons:
            s = self.thumb_slider.value()
            lv.setViewMode(QListView.ViewMode.IconMode)
            lv.setIconSize(QSize(s, s))
            lv.setGridSize(QSize(s + 24, s + 40))
            lv.setResizeMode(QListView.ResizeMode.Adjust)
            lv.setMovement(QListView.Movement.Static)
            lv.setWordWrap(True)
            lv.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        else:
            lv.setViewMode(QListView.ViewMode.ListMode)
            lv.setIconSize(QSize(16, 16))
            lv.setGridSize(QSize())
            lv.setWordWrap(False)
            lv.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.model.set_icon_mode(icons, self.thumb_slider.value())
        self.thumb_slider.setVisible(icons)
        self.stack.setCurrentWidget(self.view())
        if old_view is not None and old_view is not self.view():
            self._restore_selection(rows, cur)
        self.settings.setValue("browser/mode", mode)

    def _on_thumb_size(self, s: int):
        self.settings.setValue("browser/thumb_size", s)
        if self.mode == MODE_ICONS:
            self.list_view.setIconSize(QSize(s, s))
            self.list_view.setGridSize(QSize(s + 24, s + 40))
            self.model.set_icon_mode(True, s)

    # ---- sorting -------------------------------------------------------------
    def _build_sort_menu(self) -> QMenu:
        m = QMenu(self)
        self._sort_group = QActionGroup(self)
        self._sort_actions = {}
        for key, label in zip(SORT_KEYS, ("Name", "Type", "Date Modified", "Size")):
            a = QAction(label, self, checkable=True)
            a.triggered.connect(lambda _c, k=key: self.set_sort(k, self.sort_ascending))
            self._sort_group.addAction(a)
            m.addAction(a)
            self._sort_actions[key] = a
        m.addSeparator()
        self._order_group = QActionGroup(self)
        self.a_ascending = QAction("Ascending", self, checkable=True)
        self.a_descending = QAction("Descending", self, checkable=True)
        for a, asc in ((self.a_ascending, True), (self.a_descending, False)):
            a.triggered.connect(lambda _c, up=asc: self.set_sort(self.sort_key, up))
            self._order_group.addAction(a)
            m.addAction(a)
        return m

    def set_sort(self, key: str, ascending: bool):
        if key not in SORT_KEYS:
            return
        self.sort_key, self.sort_ascending = key, ascending
        self.settings.setValue("browser/sort_key", key)
        self.settings.setValue("browser/sort_ascending", ascending)
        self._sync_sort_ui()
        self.sortChanged.emit()

    def _on_header_clicked(self, col: int):
        key = SORT_KEYS[col]
        # Same column flips the order; a new column starts ascending
        # (except dates and sizes, where newest / largest first is more useful).
        asc = (not self.sort_ascending) if key == self.sort_key else key in ("name", "type")
        self.set_sort(key, asc)

    def _sync_sort_ui(self):
        self._sort_actions[self.sort_key].setChecked(True)
        (self.a_ascending if self.sort_ascending else self.a_descending).setChecked(True)
        hdr = self.tree_view.header()
        hdr.blockSignals(True)
        hdr.setSortIndicator(SORT_KEYS.index(self.sort_key),
                             Qt.SortOrder.AscendingOrder if self.sort_ascending else Qt.SortOrder.DescendingOrder)
        hdr.blockSignals(False)

    def sort_files(self, paths: list[str]) -> list[str]:
        """``paths`` in the panel's sort order (name breaks ties)."""
        def stat_key(p):
            try:
                st = os.stat(p)
            except OSError:
                return 0
            return st.st_mtime if self.sort_key == "date" else st.st_size

        rev = not self.sort_ascending
        out = sorted(paths, key=lambda p: os.path.basename(p).lower(), reverse=rev)
        if self.sort_key == "type":
            out.sort(key=lambda p: type_name(p).lower(), reverse=rev)      # stable: name breaks ties
        elif self.sort_key in ("date", "size"):
            out.sort(key=stat_key, reverse=rev)
        return out

    # ---- content ---------------------------------------------------------
    def _list_subfolders(self, folder: str) -> list[str]:
        if not folder:
            return []
        try:
            names = [n for n in os.listdir(folder) if not n.startswith(".")]
        except OSError:
            return []
        dirs = [os.path.join(folder, n) for n in names if os.path.isdir(os.path.join(folder, n))]
        dirs.sort(key=lambda p: os.path.basename(p).lower())
        return dirs

    def set_listing(self, folder: str, files: list[str], current: str | None):
        """Show ``folder``: its sub-folders, then ``files`` (already sorted)."""
        new_folder = folder != self.folder
        keep = set() if new_folder else set(self.selected_paths())
        self.folder = folder
        self.path_label.set_full_text(folder)
        parent = self._parent_of(folder)
        self.up_btn.setEnabled(bool(parent))
        entries = [_Entry(parent, True, is_parent=True)] if parent else []
        entries += [_Entry(d, True) for d in self._list_subfolders(folder)]
        entries += [_Entry(f, False) for f in files]
        self._syncing = True
        try:
            self.model.set_entries(entries, new_folder)
            view = self.view()
            sm = view.selectionModel()
            cur_row = self.model.row_of(current) if current else -1
            if cur_row >= 0:
                sm.setCurrentIndex(self.model.index(cur_row, 0),
                                   QItemSelectionModel.SelectionFlag.NoUpdate)
            sel = QItemSelection()
            for p in keep | ({current} if current else set()):
                r = self.model.row_of(p)
                if r >= 0:
                    sel.select(self.model.index(r, 0), self.model.index(r, len(COLUMNS) - 1))
            sm.select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            if cur_row >= 0:
                view.scrollTo(self.model.index(cur_row, 0))
        finally:
            self._syncing = False
        n, d = len(files), len(entries) - len(files) - (1 if parent else 0)
        text = "%d image%s" % (n, "" if n == 1 else "s")
        if d:
            text = "%d folder%s, %s" % (d, "" if d == 1 else "s", text)
        self.count_label.setText(text)
        self.selectionChanged.emit()

    def set_current(self, path: str | None):
        """Follow the main window's current image (doesn't emit fileSelected)."""
        view = self.view()
        row = self.model.row_of(path) if path else -1
        if row < 0 or view.currentIndex().row() == row:
            return              # already there (keeps a multi-selection the user just made)
        self._syncing = True
        try:
            idx = self.model.index(row, 0)
            view.selectionModel().setCurrentIndex(
                idx, QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
            view.scrollTo(idx)
        finally:
            self._syncing = False

    def selected_paths(self) -> list[str]:
        """Selected image files (not folders), in display order."""
        out = []
        for r in self._selected_rows(self.view()):
            e = self.model.entry(r)
            if e is not None and not e.is_dir:
                out.append(e.path)
        return out

    def set_context_actions(self, actions: list[QAction | None]):
        self._context_actions = actions

    def shutdown(self):
        self.model.shutdown()

    # ---- internals -------------------------------------------------------
    @staticmethod
    def _selected_rows(view: QAbstractItemView) -> list[int]:
        return sorted({i.row() for i in view.selectionModel().selectedIndexes()})

    def _restore_selection(self, rows: list[int], cur: int):
        view = self.view()
        sm = view.selectionModel()
        self._syncing = True
        try:
            if 0 <= cur < self.model.rowCount():
                sm.setCurrentIndex(self.model.index(cur, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
            sel = QItemSelection()
            for r in rows:
                sel.select(self.model.index(r, 0), self.model.index(r, len(COLUMNS) - 1))
            sm.select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            if 0 <= cur < self.model.rowCount():
                view.scrollTo(self.model.index(cur, 0))
        finally:
            self._syncing = False

    def _on_current_changed(self, cur: QModelIndex, _prev: QModelIndex):
        if self._syncing or self.sender() is not self.view().selectionModel():
            return
        e = self.model.entry(cur.row())
        if e is not None and not e.is_dir:
            self.fileSelected.emit(e.path)

    def _on_activated(self, idx: QModelIndex):
        e = self.model.entry(idx.row())
        if e is not None and e.is_dir:
            self.folderActivated.emit(e.path)

    @staticmethod
    def _parent_of(folder: str) -> str:
        if not folder:
            return ""
        parent = os.path.dirname(folder)
        return parent if parent and parent != folder else ""

    def _go_up(self):
        parent = self._parent_of(self.folder)
        if parent:
            self.folderActivated.emit(parent)

    def _context_menu(self, view: QAbstractItemView, pos):
        idx = view.indexAt(pos)
        if idx.isValid() and not view.selectionModel().isSelected(idx):
            view.selectionModel().setCurrentIndex(
                idx, QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        e = self.model.entry(idx.row()) if idx.isValid() else None
        m = QMenu(self)
        if e is not None and e.is_dir:
            m.addAction("Open Folder").triggered.connect(lambda: self.folderActivated.emit(e.path))
        else:
            for a in self._context_actions:
                m.addSeparator() if a is None else m.addAction(a)
        if not m.isEmpty():
            m.exec(view.viewport().mapToGlobal(pos))
