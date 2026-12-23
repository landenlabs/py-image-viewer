#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
"""Right side panel: file and image properties, plus the color palette.

Palette, best source first:
  Indexed palette   the image's own color table (GIF, 8-bit PNG / BMP)
  Declared colors   hex colors written in an SVG / Android vector file
  Dominant colors   histogram + fuzzy-merge clustering of the pixels
                    (same approach as py-color-picker's _extract_palette_histogram)
Click a swatch to copy its hex value.
"""

from __future__ import annotations

import math
import os
import re
import stat as stat_mod
from array import array
from collections import Counter
from datetime import datetime

from PyQt6.QtCore import QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QImageReader, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QToolTip, QVBoxLayout, QWidget,
)

from . import sources
from .browser import ElidedLabel, human_size, type_name

PALETTE_SIZES = (8, 16, 32, 64)
PALETTE_DEFAULT = 16
_SAMPLE_DIM = 160        # dominant colors are computed on an image scaled to this


# ----------------------------------------------------------------------
# Palette extraction
# ----------------------------------------------------------------------


def color_hex(c: QColor) -> str:
    fmt = QColor.NameFormat.HexArgb if c.alpha() < 255 else QColor.NameFormat.HexRgb
    return c.name(fmt).upper()


def indexed_palette(img: QImage) -> list[QColor]:
    """The color table of an indexed image (duplicates removed), else []."""
    if img.format() not in (QImage.Format.Format_Indexed8, QImage.Format.Format_Mono,
                            QImage.Format.Format_MonoLSB):
        return []
    seen, out = set(), []
    for rgba in img.colorTable():
        if rgba not in seen:
            seen.add(rgba)
            out.append(QColor.fromRgba(rgba))
    return out


def dominant_colors(img: QImage, max_colors: int = PALETTE_DEFAULT,
                    merge_threshold: float = 28.0) -> list[tuple[QColor, float]]:
    """Up to ``max_colors`` (color, fraction-of-pixels) pairs, most common first.

    Downscales, buckets pixels to 5 bits per channel, then greedily merges
    buckets closer than ``merge_threshold`` (RGB distance) into weighted
    clusters. Nearly transparent pixels are skipped.
    """
    if img.isNull():
        return []
    if img.width() > _SAMPLE_DIM or img.height() > _SAMPLE_DIM:
        img = img.scaled(_SAMPLE_DIM, _SAMPLE_DIM, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.FastTransformation)
    img = img.convertToFormat(QImage.Format.Format_ARGB32)
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    px = array("I")
    px.frombytes(bytes(ptr))          # native-endian 0xAARRGGBB, rows have no padding
    # 5-bit buckets, each keeping the exact sum of its pixels' channels.
    buckets: dict[int, list[int]] = {}
    for p in px:
        if (p >> 24) < 16:
            continue
        acc = buckets.get(p & 0xF8F8F8)
        if acc is None:
            buckets[p & 0xF8F8F8] = [1, (p >> 16) & 0xFF, (p >> 8) & 0xFF, p & 0xFF]
        else:
            acc[0] += 1
            acc[1] += (p >> 16) & 0xFF
            acc[2] += (p >> 8) & 0xFF
            acc[3] += p & 0xFF
    total = sum(acc[0] for acc in buckets.values())
    if not total:
        return []

    threshold_sq = merge_threshold ** 2
    clusters: list[list[float]] = []      # [r, g, b, count]
    for n, rs, gs, bs in sorted(buckets.values(), key=lambda a: -a[0]):
        r, g, b = rs / n, gs / n, bs / n
        best, best_d = None, threshold_sq
        for c in clusters:
            d = (r - c[0]) ** 2 + (g - c[1]) ** 2 + (b - c[2]) ** 2
            if d < best_d:
                best, best_d = c, d
        if best is None:
            clusters.append([float(r), float(g), float(b), float(n)])
        else:
            m = best[3] + n
            best[0] = (best[0] * best[3] + r * n) / m
            best[1] = (best[1] * best[3] + g * n) / m
            best[2] = (best[2] * best[3] + b * n) / m
            best[3] = m
    clusters.sort(key=lambda c: -c[3])
    return [(QColor(round(c[0]), round(c[1]), round(c[2])), c[3] / total)
            for c in clusters[:max_colors]]


_DECLARED_RE = re.compile(
    r"""(?:fill|stroke|stop-color|flood-color|color|fillColor|strokeColor|tint|"""
    r"""startColor|centerColor|endColor|valueFrom|valueTo|value)"""
    r"""\s*[=:]\s*["']?\s*(#[0-9a-fA-F]{3,8})\b""")


def declared_colors(path: str, android: bool) -> list[tuple[QColor, float]]:
    """Hex colors written in an SVG or Android vector file, most used first."""
    try:
        with open(path, "rb") as f:
            data = f.read(4 * 1024 * 1024)
    except OSError:
        return []
    if data[:2] == b"\x1f\x8b":           # .svgz
        import gzip
        try:
            data = gzip.decompress(data)
        except OSError:
            return []
    text = data.decode("utf-8", "replace")
    counts: Counter[int] = Counter()
    for h in _DECLARED_RE.findall(text):
        c = _parse_hex(h[1:], android)
        if c is not None:
            counts[c.rgba()] += 1
    total = sum(counts.values())
    return [(QColor.fromRgba(rgba), n / total) for rgba, n in counts.most_common()]


def _parse_hex(d: str, android: bool) -> QColor | None:
    """#RGB #ARGB/#RGBA #RRGGBB #AARRGGBB/#RRGGBBAA (Android puts alpha first)."""
    if len(d) in (3, 4):
        d = "".join(ch * 2 for ch in d)
    if len(d) == 6:
        return QColor("#" + d)
    if len(d) == 8:
        if android:
            a, rgb = d[:2], d[2:]
        else:
            rgb, a = d[:6], d[6:]
        c = QColor("#" + rgb)
        c.setAlpha(int(a, 16))
        return c
    return None


# ----------------------------------------------------------------------
# Swatch grid
# ----------------------------------------------------------------------


class PaletteView(QWidget):
    """Grid of color cells; hover for hex / share, click to copy."""

    colorCopied = pyqtSignal(str)
    CELL, GAP = 22, 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.colors: list[tuple[QColor, float | None]] = []
        self.setMouseTracking(True)
        sp = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)

    def set_colors(self, colors: list[tuple[QColor, float | None]]):
        self.colors = colors
        self.updateGeometry()
        self.update()

    def _cols(self, w: int) -> int:
        return max(1, (w + self.GAP) // (self.CELL + self.GAP))

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        rows = math.ceil(len(self.colors) / self._cols(w)) if self.colors else 0
        return max(0, rows * (self.CELL + self.GAP) - self.GAP)

    def sizeHint(self) -> QSize:
        w = 8 * (self.CELL + self.GAP)
        return QSize(w, self.heightForWidth(w))

    def minimumSizeHint(self) -> QSize:
        return QSize(self.CELL, self.heightForWidth(self.width() or self.sizeHint().width()))

    def _cell_rect(self, i: int) -> QRect:
        cols = self._cols(self.width())
        step = self.CELL + self.GAP
        return QRect((i % cols) * step, (i // cols) * step, self.CELL, self.CELL)

    def _index_at(self, pos) -> int:
        cols = self._cols(self.width())
        step = self.CELL + self.GAP
        c, r = pos.x() // step, pos.y() // step
        if c >= cols or pos.x() % step >= self.CELL or pos.y() % step >= self.CELL:
            return -1
        i = r * cols + c
        return i if 0 <= i < len(self.colors) else -1

    def paintEvent(self, _ev):
        p = QPainter(self)
        border = QPen(self.palette().mid().color())
        for i, (c, _w) in enumerate(self.colors):
            rect = self._cell_rect(i)
            if c.alpha() < 255:
                half = self.CELL // 2
                for yy in range(2):
                    for xx in range(2):
                        p.fillRect(rect.x() + xx * half, rect.y() + yy * half, half, half,
                                   QColor(220, 220, 220) if (xx + yy) % 2 == 0 else QColor(160, 160, 160))
            p.fillRect(rect, c)
            p.setPen(border)
            p.drawRect(rect.adjusted(0, 0, -1, -1))

    def mouseMoveEvent(self, ev):
        i = self._index_at(ev.position().toPoint())
        if i < 0:
            QToolTip.hideText()
            return
        c, w = self.colors[i]
        tip = "%s   rgb(%d, %d, %d%s)" % (color_hex(c), c.red(), c.green(), c.blue(),
                                          ", %d" % c.alpha() if c.alpha() < 255 else "")
        if w is not None:
            tip += "\n%.1f%%" % (w * 100)
        tip += "\nClick to copy"
        QToolTip.showText(ev.globalPosition().toPoint(), tip, self)

    def mousePressEvent(self, ev):
        i = self._index_at(ev.position().toPoint())
        if i >= 0 and ev.button() == Qt.MouseButton.LeftButton:
            h = color_hex(self.colors[i][0])
            QApplication.clipboard().setText(h)
            self.colorCopied.emit(h)


# ----------------------------------------------------------------------
# Properties panel
# ----------------------------------------------------------------------


def _heading(text: str) -> QLabel:
    lbl = QLabel(text)
    f = lbl.font()
    f.setBold(True)
    lbl.setFont(f)
    lbl.setContentsMargins(0, 6, 0, 0)
    return lbl


def _fmt_dt(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _ratio(w: float, h: float) -> str:
    if w <= 0 or h <= 0:
        return ""
    if w == int(w) and h == int(h):
        g = math.gcd(int(w), int(h))
        a, b = int(w) // g, int(h) // g
        if a <= 50 and b <= 50:
            return "%d:%d  (%.3f)" % (a, b, w / h)
    return "%.3f" % (w / h)


_EXIF_TAGS = ("Make", "Model", "LensModel", "DateTimeOriginal", "ExposureTime", "FNumber",
              "ISOSpeedRatings", "FocalLength", "Software", "Artist", "Copyright")


def _exif(path: str) -> list[tuple[str, str]]:
    """Camera EXIF fields when Pillow is installed (optional dependency)."""
    try:
        from PIL import ExifTags, Image
    except ImportError:
        return []
    try:
        with Image.open(path) as im:
            exif = im.getexif()
            merged = dict(exif)
            try:
                merged.update(exif.get_ifd(ExifTags.IFD.Exif))
            except (AttributeError, KeyError):
                pass
            has_gps = bool(exif.get_ifd(ExifTags.IFD.GPSInfo)) if hasattr(ExifTags, "IFD") else False
    except Exception:  # noqa: BLE001 - unreadable metadata is just not shown
        return []
    names = {v: k for k, v in ExifTags.TAGS.items()}
    out = []
    for tag in _EXIF_TAGS:
        v = merged.get(names.get(tag, -1))
        if v is None or v == "":
            continue
        if tag == "ExposureTime":
            v = ("1/%d s" % round(1 / float(v))) if 0 < float(v) < 1 else "%g s" % float(v)
        elif tag == "FNumber":
            v = "f/%g" % float(v)
        elif tag == "FocalLength":
            v = "%g mm" % float(v)
        out.append((tag, str(v).strip("\x00 ")))
    if has_gps:
        out.append(("GPS", "present"))
    return out


class PropertiesPanel(QWidget):
    message = pyqtSignal(str)       # short status text (e.g. "Copied #FF8800")

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.path: str | None = None
        self.src = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        self._lay = QVBoxLayout(body)
        self._lay.setContentsMargins(8, 4, 8, 8)
        self._lay.setSpacing(4)

        self._file_form = self._section("File")
        self._image_form = self._section("Image")
        self._meta_heading = _heading("Metadata")
        self._lay.addWidget(self._meta_heading)
        self._meta_form = QFormLayout()
        self._setup_form(self._meta_form)
        self._lay.addLayout(self._meta_form)

        # Palette header: title, count, copy
        self._pal_heading = _heading("Palette")
        row = QHBoxLayout()
        row.addWidget(self._pal_heading, 1)
        self.count_combo = QComboBox()
        for n in PALETTE_SIZES:
            self.count_combo.addItem("%d" % n, n)
        n = settings.value("props/palette_size", PALETTE_DEFAULT, type=int)
        self.count_combo.setCurrentIndex(PALETTE_SIZES.index(n) if n in PALETTE_SIZES else 1)
        self.count_combo.setToolTip("Number of dominant colors")
        self.count_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.count_combo.currentIndexChanged.connect(self._on_count)
        row.addWidget(self.count_combo)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setToolTip("Copy all palette colors as hex, one per line")
        self.copy_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.copy_btn.clicked.connect(self._copy_all)
        row.addWidget(self.copy_btn)
        self._lay.addLayout(row)
        self.pal_note = QLabel("")
        self.pal_note.setWordWrap(True)
        self.pal_note.setStyleSheet("color: gray;")
        self._lay.addWidget(self.pal_note)
        self.palette_view = PaletteView()
        self.palette_view.colorCopied.connect(lambda h: self.message.emit("Copied %s" % h))
        self._lay.addWidget(self.palette_view)
        self._lay.addStretch(1)

        # Palette work is deferred so flicking through a folder stays quick.
        self._pal_timer = QTimer(self)
        self._pal_timer.setSingleShot(True)
        self._pal_timer.setInterval(120)
        self._pal_timer.timeout.connect(self._compute_palette)
        self._pal_done_for = None

        self.set_image(None, None)

    # ---- layout helpers ----------------------------------------------------
    def _section(self, title: str) -> QFormLayout:
        self._lay.addWidget(_heading(title))
        form = QFormLayout()
        self._setup_form(form)
        self._lay.addLayout(form)
        return form

    @staticmethod
    def _setup_form(form: QFormLayout):
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(2)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

    @staticmethod
    def _fill(form: QFormLayout, rows: list[tuple[str, str]]):
        while form.rowCount():
            form.removeRow(0)
        for k, v in rows:
            key = QLabel(k + ":")
            key.setStyleSheet("color: gray;")
            if len(v) <= 24:
                val = QLabel(v)
            elif any(ch.isspace() for ch in v):
                val = QLabel(v)
                val.setWordWrap(True)
            else:                   # a long name or path can't wrap: elide the middle
                val = ElidedLabel()
                val.set_full_text(v)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            form.addRow(key, val)

    # ---- content -----------------------------------------------------------
    def set_image(self, path: str | None, src):
        self.path, self.src = path, src
        self._pal_done_for = None
        self._fill(self._file_form, self._file_rows(path))
        image_rows, meta_rows = self._image_rows(path, src)
        self._fill(self._image_form, image_rows)
        self._fill(self._meta_form, meta_rows)
        self._meta_heading.setVisible(bool(meta_rows))
        self.palette_view.set_colors([])
        self.pal_note.setText("" if src is not None else "No image")
        self.copy_btn.setEnabled(False)
        self.count_combo.setEnabled(False)
        if src is not None:
            self.refresh_palette()

    def refresh_palette(self):
        """(Re)compute the palette if the panel is on screen."""
        if self.src is not None and self.isVisible() and self._pal_done_for is not self.src:
            self._pal_timer.start()

    def showEvent(self, ev):
        super().showEvent(ev)
        self.refresh_palette()

    def _file_rows(self, path: str | None) -> list[tuple[str, str]]:
        if not path:
            return []
        rows = [("Name", os.path.basename(path)), ("Folder", os.path.dirname(path)),
                ("Type", type_name(path))]
        try:
            st = os.stat(path)
        except OSError as e:
            return rows + [("Error", str(e))]
        rows.append(("Size", "%s  (%s bytes)" % (human_size(st.st_size), format(st.st_size, ","))))
        rows.append(("Modified", _fmt_dt(st.st_mtime)))
        born = getattr(st, "st_birthtime", None)
        if born:
            rows.append(("Created", _fmt_dt(born)))
        rows.append(("Permissions", stat_mod.filemode(st.st_mode)))
        return rows

    def _image_rows(self, path, src) -> tuple[list, list]:
        if src is None:
            return [], []
        rows, meta = [("Kind", src.kind)], []
        w, h = src.size.width(), src.size.height()
        if isinstance(src, sources.RasterSource):
            img = src.frames[0]
            rows.append(("Dimensions", "%d × %d px" % (w, h)))
            rows.append(("Megapixels", "%.2f MP" % (w * h / 1e6)))
            rows.append(("Aspect", _ratio(w, h)))
            rows.append(("Pixel format", img.format().name.replace("Format_", "")))
            rows.append(("Bit depth", "%d bpp" % img.depth()))
            rows.append(("Alpha", "yes" if img.hasAlphaChannel() else "no"))
            if img.colorCount():
                rows.append(("Color table", "%d entries" % img.colorCount()))
            cs = img.colorSpace()
            if cs.isValid() and cs.description():
                rows.append(("Color space", cs.description()))
            dpm_x, dpm_y = img.dotsPerMeterX(), img.dotsPerMeterY()
            if dpm_x > 0 and dpm_y > 0:
                dx, dy = dpm_x * 0.0254, dpm_y * 0.0254
                rows.append(("Resolution", ("%.0f dpi" % dx) if round(dx) == round(dy)
                             else "%.0f × %.0f dpi" % (dx, dy)))
            if src.icon_sizes:
                rows.append(("Icon sizes", ", ".join("%d×%d" % s for s in src.icon_sizes)))
            native = QImageReader(path).size()
            if not src.icon_sizes and native.isValid() and (native.width(), native.height()) != (int(w), int(h)):
                rows.append(("Stored as", "%d × %d px (EXIF rotated)" % (native.width(), native.height())))
            for k in img.textKeys():
                if k.startswith("_q_"):         # Qt-internal, e.g. _q_icoOrigDepth
                    continue
                v = img.text(k).strip()
                if v:
                    meta.append((k, v if len(v) <= 300 else v[:300] + "…"))
            meta += _exif(path)
        else:
            rows.append(("Size", "%g × %g %s" % (round(w, 2), round(h, 2),
                                                 "dp" if isinstance(src, sources.VectorSource) else "px")))
            rows.append(("Aspect", _ratio(w, h)))
            if isinstance(src, sources.VectorSource):
                vw, vh = src.doc.viewport
                rows.append(("Viewport", "%g × %g" % (vw, vh)))
            elif isinstance(src, sources.SvgSource):
                vb = src.renderer.viewBoxF()
                if not vb.isEmpty():
                    rows.append(("View box", "%g %g %g %g" % (vb.x(), vb.y(), vb.width(), vb.height())))
        if src.frame_count > 1:
            rows.append(("Frames", "%d" % src.frame_count))
        if src.animated:
            rows.append(("Duration", "%.2f s%s" % (src.duration_ms / 1000.0,
                                                   " (repeats forever)" if src.endless else "")))
        return rows, meta

    # ---- palette -----------------------------------------------------------
    def _on_count(self, _i: int):
        self.settings.setValue("props/palette_size", self.count_combo.currentData())
        self._pal_done_for = None
        self.refresh_palette()

    def _compute_palette(self):
        src, path = self.src, self.path
        if src is None or not path:
            return
        self._pal_done_for = src
        n = self.count_combo.currentData()
        colors: list = []
        note = ""
        dominant = True
        try:
            if isinstance(src, sources.RasterSource):
                table = indexed_palette(src.frames[0])
                if table:
                    colors = [(c, None) for c in table]
                    note = "Indexed palette: %d colors (from the file)" % len(colors)
                    dominant = False
                else:
                    colors = dominant_colors(src.frames[0], n)
            else:
                colors = declared_colors(path, android=isinstance(src, sources.VectorSource))
                if colors:
                    note = "%d color%s declared in the file" % (len(colors), "" if len(colors) == 1 else "s")
                    dominant = False
                else:
                    w, h = src.size.width(), src.size.height()
                    s = _SAMPLE_DIM / max(w, h, 1e-6)
                    img = sources.render_to_image(src, max(1, round(w * s)), max(1, round(h * s)))
                    colors = dominant_colors(img, n)
        except Exception as e:  # noqa: BLE001 - palette is best-effort
            colors, note = [], "Can't compute palette: %s" % e
        if dominant and colors:
            note = "%d dominant color%s (estimated, first frame)" % (len(colors), "" if len(colors) == 1 else "s") \
                if src.frame_count > 1 or src.animated else \
                "%d dominant color%s (estimated)" % (len(colors), "" if len(colors) == 1 else "s")
        self.count_combo.setEnabled(dominant)
        self.copy_btn.setEnabled(bool(colors))
        self.pal_note.setText(note or "No colors")
        self.palette_view.set_colors(colors)

    def _copy_all(self):
        if self.palette_view.colors:
            QApplication.clipboard().setText("\n".join(color_hex(c) for c, _w in self.palette_view.colors))
            self.message.emit("Copied %d colors" % len(self.palette_view.colors))
