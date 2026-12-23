#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
"""Image sources: one loader per file family, all exposing the same API.

Every source has an intrinsic size (pixels, or dp for vector drawables), an
optional animation (``duration_ms`` > 0) and a ``paint(painter, target, t_ms)``
that draws the image at time ``t_ms`` into ``target`` (a QRectF in the
painter's coordinates).

  RasterSource  jpg / png / bmp / gif / webp   - all frames decoded up front
                ico / icns                     - largest of the embedded images
  SvgSource     svg / svgz                     - QSvgRenderer (SMIL animateTransform,
                                                  animateColor, animateMotion)
  VectorSource  Android <vector> / <animated-vector> (.vd .avd .xml)
"""

from __future__ import annotations

import bisect
import os

from PyQt6.QtCore import QRectF, QSizeF, Qt
from PyQt6.QtGui import QImage, QImageReader, QPainter, QTransform

RASTER_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".ico", ".icns"}
SVG_EXTS = {".svg", ".svgz"}
VECTOR_EXTS = {".vd", ".avd", ".xml"}
SUPPORTED_EXTS = RASTER_EXTS | SVG_EXTS | VECTOR_EXTS

# Stop decoding animation frames past this many bytes of pixels, so a huge
# animated file can't exhaust memory. The frames decoded so far still play.
MAX_FRAME_BYTES = 1536 * 1024 * 1024

# Browsers treat GIF/WebP frame delays <= 10 ms as "unset" and use 100 ms.
DEFAULT_FRAME_DELAY = 100


class LoadError(Exception):
    pass


def _sniff_vector_root(path: str) -> str | None:
    """'vector' / 'animated-vector' if the XML file is an Android drawable."""
    try:
        with open(path, "rb") as f:
            head = f.read(8192).decode("utf-8", "replace")
    except OSError:
        return None
    # Skip the XML declaration, comments and whitespace, then read the root tag.
    i = 0
    while True:
        i = head.find("<", i)
        if i < 0 or i + 1 >= len(head):
            return None
        if head.startswith("<?", i):
            i = head.find("?>", i) + 2
        elif head.startswith("<!--", i):
            j = head.find("-->", i)
            if j < 0:
                return None
            i = j + 3
        elif head.startswith("<!", i):
            i = head.find(">", i) + 1
        else:
            break
        if i <= 1:
            return None
    tag = head[i + 1:].split(None, 1)[0].rstrip(">/")
    return tag if tag in ("vector", "animated-vector") else None


def is_supported(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    if ext in RASTER_EXTS or ext in SVG_EXTS:
        return True
    if ext in VECTOR_EXTS:
        # .xml is generic (layouts, manifests ...): only list real drawables.
        return ext != ".xml" or _sniff_vector_root(path) is not None
    return False


def list_images(folder: str) -> list[str]:
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = []
    for n in names:
        if n.startswith("."):
            continue
        p = os.path.join(folder, n)
        if os.path.isfile(p) and is_supported(p):
            out.append(p)
    out.sort(key=lambda p: os.path.basename(p).lower())
    return out


def load(path: str) -> "ImageSource":
    ext = os.path.splitext(path)[1].lower()
    if ext in SVG_EXTS:
        return SvgSource(path)
    if ext in VECTOR_EXTS:
        return VectorSource(path)
    return RasterSource(path)


class ImageSource:
    kind = "?"
    is_vector = False

    def __init__(self, path: str):
        self.path = path
        self.size = QSizeF(1, 1)
        self.duration_ms = 0.0       # 0 = still image
        self.endless = False         # time keeps running past duration (AVD infinite repeats)
        self.frame_count = 1
        self.warnings: list[str] = []

    @property
    def animated(self) -> bool:
        return self.duration_ms > 0

    def paint(self, p: QPainter, target: QRectF, t_ms: float):
        raise NotImplementedError

    def frame_at(self, t_ms: float) -> int:
        return 0

    def step(self, t_ms: float, direction: int) -> float:
        """Time of the next (+1) / previous (-1) frame."""
        dt = 1000.0 / 30.0
        t = t_ms + direction * dt
        if self.endless:
            return max(0.0, t)
        return t % self.duration_ms if self.duration_ms else 0.0

    def describe(self) -> str:
        w, h = self.size.width(), self.size.height()
        unit = "dp" if isinstance(self, VectorSource) else "px"
        s = "%s  %g×%g %s" % (self.kind, round(w, 2), round(h, 2), unit)
        if self.frame_count > 1:
            s += "  %d frames" % self.frame_count
        if self.animated:
            s += "  %.2f s%s" % (self.duration_ms / 1000.0, " (repeats)" if self.endless else "")
        return s


# ----------------------------------------------------------------------
# Raster: jpg / png / gif / webp / ico / icns
# ----------------------------------------------------------------------


def is_icon(reader: QImageReader) -> bool:
    """True for icon containers: one picture stored at several sizes."""
    return bytes(reader.format()) in (b"ico", b"icns")


def read_icon(reader: QImageReader) -> tuple[QImage, list[tuple[int, int]]]:
    """The largest image in an icon file (null if none decode) and all its sizes.

    Qt's default is the first image, which in an .ico is usually the smallest.
    """
    best, best_key, sizes = QImage(), (0, 0), set()
    for i in range(max(1, reader.imageCount())):
        if i and not reader.jumpToImage(i):
            continue
        img = reader.read()
        if img.isNull():
            continue
        sizes.add((img.width(), img.height()))
        # Old .ico files repeat a size at several color depths: prefer the deepest.
        depth = img.text("_q_icoOrigDepth")
        key = (img.width() * img.height(), int(depth) if depth.isdigit() else 0)
        if key > best_key:
            best, best_key = img, key
    return best, sorted(sizes)


class RasterSource(ImageSource):
    def __init__(self, path: str):
        super().__init__(path)
        reader = QImageReader(path)
        reader.setAutoTransform(True)     # honour JPEG EXIF orientation
        fmt = bytes(reader.format()).decode().upper() or os.path.splitext(path)[1][1:].upper()
        self.kind = fmt
        self.frames: list[QImage] = []
        self.starts: list[float] = []    # start time of each frame (ms)
        self.icon_sizes: list[tuple[int, int]] = []    # sizes stored in an ico / icns
        t, total = 0.0, 0
        if is_icon(reader):
            img, self.icon_sizes = read_icon(reader)
            if not img.isNull():
                self.frames.append(img)
                self.starts.append(0.0)
        while not self.icon_sizes:
            img = reader.read()
            if img.isNull():
                break
            delay = reader.nextImageDelay()
            if delay <= 10:
                delay = DEFAULT_FRAME_DELAY
            self.frames.append(img)
            self.starts.append(t)
            t += delay
            total += img.sizeInBytes()
            if not reader.supportsAnimation() or total > MAX_FRAME_BYTES:
                if total > MAX_FRAME_BYTES:
                    self.warnings.append("stopped decoding after %d frames (memory limit)" % len(self.frames))
                break
        if not self.frames:
            raise LoadError(reader.errorString() or "can't decode image")
        self.size = QSizeF(self.frames[0].size())
        self.frame_count = len(self.frames)
        self.duration_ms = t if self.frame_count > 1 else 0.0

    def describe(self) -> str:
        s = super().describe()
        if len(self.icon_sizes) > 1:
            s += "  (largest of %d sizes)" % len(self.icon_sizes)
        return s

    def frame_at(self, t_ms: float) -> int:
        if self.frame_count == 1:
            return 0
        t = t_ms % self.duration_ms
        return max(0, bisect.bisect_right(self.starts, t) - 1)

    def step(self, t_ms: float, direction: int) -> float:
        if self.frame_count == 1:
            return 0.0
        i = (self.frame_at(t_ms) + direction) % self.frame_count
        return self.starts[i]

    def image_at(self, t_ms: float) -> QImage:
        return self.frames[self.frame_at(t_ms)]

    def paint(self, p: QPainter, target: QRectF, t_ms: float):
        img = self.image_at(t_ms)
        p.drawImage(target, img, QRectF(img.rect()))


# ----------------------------------------------------------------------
# SVG
# ----------------------------------------------------------------------


class SvgSource(ImageSource):
    kind = "SVG"
    is_vector = True
    # QSvgRenderer.setCurrentFrame() maps frames to time at a fixed 30 fps
    # (setFramesPerSecond() doesn't change that), so time resolution is 1/30 s.
    FPS = 30

    def __init__(self, path: str):
        super().__init__(path)
        from PyQt6.QtSvg import QSvgRenderer
        self.renderer = QSvgRenderer()
        if not self.renderer.load(path) or not self.renderer.isValid():
            raise LoadError("not a valid SVG file")
        # We pick the frame ourselves before every render, so the renderer's
        # own wall-clock animation never shows.
        self.renderer.setAnimationEnabled(False)
        size = QSizeF(self.renderer.defaultSize())
        if size.isEmpty():
            size = self.renderer.viewBoxF().size()
        if size.isEmpty():
            size = QSizeF(256, 256)
        self.size = size
        if self.renderer.animated():
            dur = self.renderer.animationDuration()
            self.duration_ms = float(dur) if dur > 0 else 0.0

    def paint(self, p: QPainter, target: QRectF, t_ms: float):
        if self.animated:
            self.renderer.setCurrentFrame(int((t_ms % self.duration_ms) * self.FPS / 1000.0))
        self.renderer.render(p, target)


# ----------------------------------------------------------------------
# Android VectorDrawable / AnimatedVectorDrawable
# ----------------------------------------------------------------------


class VectorSource(ImageSource):
    is_vector = True

    def __init__(self, path: str):
        super().__init__(path)
        from .vector import io_android
        try:
            self.doc = io_android.load(path)
        except (io_android.ImportError_, OSError, UnicodeDecodeError) as e:
            raise LoadError(str(e)) from e
        self.warnings = list(self.doc.warnings)
        animated = self.doc.source_format == "animated-vector" and bool(self.doc.blocks)
        self.kind = "Animated vector" if self.doc.source_format == "animated-vector" else "Vector drawable"
        w, h = self.doc.size_dp
        self.size = QSizeF(w, h)
        if animated:
            self.duration_ms = float(self.doc.auto_duration())
            self.endless = any(b.infinite for b in self.doc.blocks)

    def paint(self, p: QPainter, target: QRectF, t_ms: float):
        from .vector import animation, render
        ov = animation.evaluate(self.doc, t_ms) if self.animated else animation.Overrides()
        vw, vh = self.doc.viewport
        view = QTransform.fromScale(target.width() / vw, target.height() / vh)
        view *= QTransform.fromTranslate(target.x(), target.y())
        alpha = ov.float(self.doc.root, "alpha")
        p.save()
        if alpha < 1.0:
            p.setOpacity(p.opacity() * max(0.0, alpha))
        render.render(p, self.doc, ov, view)
        p.restore()


def render_to_image(src: ImageSource, width: int, height: int, t_ms: float = 0.0) -> QImage:
    """The image at ``t_ms`` scaled into a transparent width x height QImage."""
    img = QImage(max(1, width), max(1, height), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    src.paint(p, QRectF(0, 0, width, height), t_ms)
    p.end()
    return img
