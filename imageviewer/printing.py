#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
"""Print one image: layout options with a live preview, then the system print dialog.

The options here (orientation, scaling, margins, position) decide where the
image goes on the paper. The printer, copies, colour, tray etc. are chosen in
the system's own print dialog, which opens from the Print button. Paper size and
orientation can be changed in both; the system dialog has the last word.
"""

from __future__ import annotations

import os

from PyQt6.QtCore import QLocale, QMarginsF, QRectF, QSettings, QSizeF, Qt
from PyQt6.QtGui import QImage, QPageLayout, QPageSize, QPainter
from PyQt6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo, QPrintPreviewWidget
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QMessageBox, QSpinBox, QVBoxLayout,
)

from .sources import ImageSource, RasterSource, VectorSource, render_to_image

ORIENT_AUTO, ORIENT_PORTRAIT, ORIENT_LANDSCAPE = "auto", "portrait", "landscape"
SCALE_FIT, SCALE_FILL, SCALE_CUSTOM = "fit", "fill", "custom"

MM_PER_INCH = 25.4
MAX_MARGIN_MM = 50.0
DEFAULT_MARGIN_MM = 12.7
PREVIEW_DPI, PRINT_DPI = 150, 600      # resolution vector images are rasterised at

_COMMON_SIZES = (QPageSize.PageSizeId.Letter, QPageSize.PageSizeId.Legal, QPageSize.PageSizeId.Tabloid,
                 QPageSize.PageSizeId.A3, QPageSize.PageSizeId.A4, QPageSize.PageSizeId.A5)


def natural_size_inches(src: ImageSource, t_ms: float = 0.0) -> QSizeF:
    """Printed size at 100%: the file's own resolution for rasters, 160 dp or
    96 CSS px per inch for vectors."""
    xdpi = ydpi = 160.0 if isinstance(src, VectorSource) else 96.0
    if isinstance(src, RasterSource):
        img = src.image_at(t_ms)
        if img.dotsPerMeterX() > 0 and img.dotsPerMeterY() > 0:
            xdpi, ydpi = img.dotsPerMeterX() * 0.0254, img.dotsPerMeterY() * 0.0254
    return QSizeF(src.size.width() / xdpi, src.size.height() / ydpi)


def image_rect(area: QRectF, natural: QSizeF, mode: str, percent: float, center: bool) -> QRectF:
    """Where the image goes. ``area`` (inside the margins) and ``natural`` (size
    at 100%) are in the same unit; the result may be larger than ``area``."""
    sx, sy = area.width() / natural.width(), area.height() / natural.height()
    scale = {SCALE_FIT: min(sx, sy), SCALE_FILL: max(sx, sy)}.get(mode, percent / 100.0)
    w, h = natural.width() * scale, natural.height() * scale
    if center:
        return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)
    return QRectF(area.x(), area.y(), w, h)


def _on_white(img: QImage) -> QImage:
    """Flatten transparency: not every printer driver supports alpha."""
    if not img.hasAlphaChannel():
        return img
    out = QImage(img.size(), QImage.Format.Format_RGB32)
    out.fill(Qt.GlobalColor.white)
    p = QPainter(out)
    p.drawImage(out.rect(), img, img.rect())
    p.end()
    return out


class PrintImageDialog(QDialog):
    def __init__(self, parent, settings: QSettings, src: ImageSource, t_ms: float,
                 printer: QPrinter | None = None):
        super().__init__(parent)
        self.settings = settings
        self.src = src
        self.t_ms = t_ms
        self.natural = natural_size_inches(src, t_ms)
        self.printer = printer or QPrinter(QPrinter.PrinterMode.HighResolution)
        self.printer.setDocName(os.path.basename(src.path))
        # We place the image ourselves, measured from the paper's edge.
        self.printer.setFullPage(True)
        self.setWindowTitle("Print - %s" % os.path.basename(src.path))
        self.resize(820, 600)

        self.paper = QComboBox()
        self._fill_papers()

        self.orient = QComboBox()
        for label, key in (("Automatic (match image)", ORIENT_AUTO), ("Portrait", ORIENT_PORTRAIT),
                           ("Landscape", ORIENT_LANDSCAPE)):
            self.orient.addItem(label, key)
        self._select(self.orient, settings.value("print/orientation", ORIENT_AUTO, type=str))

        self.scale = QComboBox()
        for label, key in (("Fit to page", SCALE_FIT), ("Fill page (crops)", SCALE_FILL),
                           ("Custom (100% = actual size)", SCALE_CUSTOM)):
            self.scale.addItem(label, key)
        self._select(self.scale, settings.value("print/scale", SCALE_FIT, type=str))

        self.percent = QSpinBox()
        self.percent.setRange(1, 5000)
        self.percent.setSuffix(" %")
        self.percent.setValue(settings.value("print/percent", 100, type=int))

        self._metric = QLocale.system().measurementSystem() == QLocale.MeasurementSystem.MetricSystem
        unit_mm = 1.0 if self._metric else MM_PER_INCH
        self._unit_mm = unit_mm
        self.margin = QDoubleSpinBox()
        self.margin.setDecimals(1 if self._metric else 2)
        self.margin.setSingleStep(1.0 if self._metric else 0.05)
        self.margin.setSuffix(" mm" if self._metric else " in")
        self.margin.setRange(0.0, MAX_MARGIN_MM / unit_mm)
        self.margin.setValue(settings.value("print/margin_mm", DEFAULT_MARGIN_MM, type=float) / unit_mm)
        self.margin.setToolTip("Space on all four sides. Never less than the printer's own minimum.")

        self.center = QCheckBox("Center on page")
        self.center.setChecked(settings.value("print/center", True, type=bool))

        self.size_label = QLabel("")

        for spin in (self.percent, self.margin):
            spin.setMinimumWidth(90)

        form = QFormLayout()
        form.addRow("Paper:", self.paper)
        form.addRow("Orientation:", self.orient)
        form.addRow("Scaling:", self.scale)
        form.addRow("Scale:", self.percent)
        form.addRow("Margins:", self.margin)
        form.addRow("", self.center)
        form.addRow("Printed size:", self.size_label)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.print_btn = bb.addButton("Print…", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.accepted.connect(self._print)
        bb.rejected.connect(self.reject)

        left = QVBoxLayout()
        left.addLayout(form)
        left.addStretch(1)
        left.addWidget(bb)

        self.preview = QPrintPreviewWidget(self.printer, self)
        self.preview.paintRequested.connect(lambda pr: self.paint(pr, PREVIEW_DPI))
        root = QHBoxLayout(self)
        root.addLayout(left)
        root.addWidget(self.preview, 1)
        self.print_btn.setDefault(True)      # once in the dialog, or Cancel takes it
        self.print_btn.setFocus()

        self._apply()
        for signal in (self.paper.currentIndexChanged, self.orient.currentIndexChanged,
                       self.scale.currentIndexChanged, self.percent.valueChanged,
                       self.margin.valueChanged, self.center.toggled):
            signal.connect(self._changed)

    # ---- options -----------------------------------------------------------
    @staticmethod
    def _select(combo: QComboBox, key: str):
        combo.setCurrentIndex(max(0, combo.findData(key)))

    def _fill_papers(self):
        current = self.printer.pageLayout().pageSize()
        sizes = QPrinterInfo(self.printer).supportedPageSizes() or [QPageSize(i) for i in _COMMON_SIZES]
        if not any(s.isEquivalentTo(current) for s in sizes):
            sizes.insert(0, current)
        for s in sizes:
            self.paper.addItem(s.name(), s)
        self.paper.setCurrentIndex(next(i for i, s in enumerate(sizes) if s.isEquivalentTo(current)))

    def _apply(self):
        """Options -> printer page layout and enabled state."""
        self.printer.setPageSize(self.paper.currentData())
        key = self.orient.currentData()
        landscape = key == ORIENT_LANDSCAPE or (
            key == ORIENT_AUTO and self.natural.width() > self.natural.height())
        self.printer.setPageOrientation(
            QPageLayout.Orientation.Landscape if landscape else QPageLayout.Orientation.Portrait)
        self.percent.setEnabled(self.scale.currentData() == SCALE_CUSTOM)
        _area, rect = self.placement(self.printer)
        k = MM_PER_INCH if self._metric else 1.0
        self.size_label.setText("%.*f × %.*f %s" % (
            0 if self._metric else 2, rect.width() * k, 0 if self._metric else 2, rect.height() * k,
            "mm" if self._metric else "in"))

    def _changed(self, *_a):
        self._apply()
        self.preview.updatePreview()

    def _save(self):
        s = self.settings
        s.setValue("print/orientation", self.orient.currentData())
        s.setValue("print/scale", self.scale.currentData())
        s.setValue("print/percent", self.percent.value())
        s.setValue("print/margin_mm", self.margin.value() * self._unit_mm)
        s.setValue("print/center", self.center.isChecked())

    # ---- drawing -----------------------------------------------------------
    def placement(self, printer: QPrinter) -> tuple[QRectF, QRectF]:
        """(area inside the margins, image rectangle), in inches from the paper corner."""
        layout = printer.pageLayout()
        page = layout.fullRect(QPageLayout.Unit.Inch)
        layout.setUnits(QPageLayout.Unit.Inch)
        low = layout.minimumMargins()
        m = self.margin.value() * self._unit_mm / MM_PER_INCH
        area = page.marginsRemoved(QMarginsF(max(m, low.left()), max(m, low.top()),
                                             max(m, low.right()), max(m, low.bottom())))
        if area.width() <= 0 or area.height() <= 0:      # tiny label paper
            area = page
        return area, image_rect(area, self.natural, self.scale.currentData(), self.percent.value(),
                                self.center.isChecked())

    def paint(self, printer: QPrinter, vector_dpi: int) -> bool:
        area, rect = self.placement(printer)
        p = QPainter()
        if not p.begin(printer):
            return False
        dpi = printer.resolution()

        def dev(r: QRectF) -> QRectF:
            return QRectF(r.x() * dpi, r.y() * dpi, r.width() * dpi, r.height() * dpi)

        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setClipRect(dev(area))
        if isinstance(self.src, RasterSource):
            img = self.src.image_at(self.t_ms)
        else:
            # Cap the pixels: a large custom scale would need gigabytes.
            k = min(vector_dpi, 7000 / max(rect.width(), rect.height()))
            img = render_to_image(self.src, round(rect.width() * k), round(rect.height() * k), self.t_ms)
        img = _on_white(img)
        p.drawImage(dev(rect), img, QRectF(img.rect()))
        return p.end()

    def _print(self):
        if self.printer.outputFormat() != QPrinter.OutputFormat.NativeFormat:
            QMessageBox.warning(self, "Print", "No printer is set up on this computer.")
            return
        self._save()
        dlg = QPrintDialog(self.printer, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return                                   # back to the options
        self.printer.setFullPage(True)
        if self.paint(self.printer, PRINT_DPI):
            self.accept()
        else:
            QMessageBox.warning(self, "Print", "Can't print to “%s”." % self.printer.printerName())
