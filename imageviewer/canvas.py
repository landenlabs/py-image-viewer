#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
"""Image canvas: zoom / pan / fit, drawn with OpenGL when available.

GL path (GLCanvas, a QOpenGLWidget):
  * The background is drawn with QPainter.
  * The image goes through our own shader (shaders/image.vert + image.frag)
    as a premultiplied RGBA texture, so interpolation (nearest, bilinear with
    mipmaps, bicubic) and colour adjustments (brightness, contrast, saturation,
    gamma) run on the GPU and only change uniforms.
  * Raster frames are uploaded once per frame change; zoom and pan only move
    the quad. Vector images (SVG, Android drawables) are rasterised on the CPU
    at screen resolution for just the visible part, then drawn 1:1.

CPU path (CPUCanvas, a QWidget; also used if the shader fails to build):
  the same drawing done with QPainter. Colour adjustments are GPU-only.
"""

from __future__ import annotations

import sys

from PyQt6.QtCore import QPointF, QRectF, QSize, QSizeF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

from . import resources
from .sources import ImageSource, RasterSource, VectorSource

try:
    from PyQt6.QtOpenGL import (
        QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture, QOpenGLVersionFunctionsFactory,
        QOpenGLVersionProfile, QOpenGLVertexArrayObject,
    )
    from PyQt6.QtOpenGLWidgets import QOpenGLWidget
    HAS_GL = True
except ImportError:  # pragma: no cover - PyQt6 built without OpenGL
    HAS_GL = False

_GL_BLEND = 0x0BE2
_GL_ONE = 1
_GL_ONE_MINUS_SRC_ALPHA = 0x0303
_GL_TRIANGLE_STRIP = 0x0005

FILTER_NEAREST, FILTER_BILINEAR, FILTER_BICUBIC = 0, 1, 2
FILTER_NAMES = {FILTER_NEAREST: "Nearest (pixelated)", FILTER_BILINEAR: "Bilinear",
                FILTER_BICUBIC: "Bicubic"}

BACKGROUNDS = {
    "checker": ("Checkerboard", QColor("#2b2b2b")),
    "dark": ("Dark gray", QColor("#2b2b2b")),
    "light": ("Light gray", QColor("#d8d8d8")),
    "black": ("Black", QColor("#000000")),
    "white": ("White", QColor("#ffffff")),
}

MIN_ZOOM, MAX_ZOOM = 0.01, 64.0
ZOOM_STEP = 1.25

IDENTITY_ADJUST = {"brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "gamma": 1.0}


def _checker_tile(cell: int = 8) -> QPixmap:
    pm = QPixmap(cell * 2, cell * 2)
    pm.fill(QColor("#9a9a9a"))
    p = QPainter(pm)
    p.fillRect(0, 0, cell, cell, QColor("#6e6e6e"))
    p.fillRect(cell, cell, cell, cell, QColor("#6e6e6e"))
    p.end()
    return pm


class _CanvasMixin:
    """Zoom/pan state, input handling and painting shared by both canvases."""

    # Signals (declared on each QObject subclass): viewChanged, cursorInfo(str), fileDropped(str)

    def _init_state(self):
        self.setMinimumSize(200, 150)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.source: ImageSource | None = None
        self.message = ""
        self.t_ms = 0.0
        self.zoom = 1.0
        self.pan = QPointF(0, 0)         # widget position of the image's top-left
        self.fit_mode = True
        self.filter = FILTER_BICUBIC
        self.background = "checker"
        self.adjust = dict(IDENTITY_ADJUST)
        self._drag_start = None
        self._checker = _checker_tile()

    # ---- public API ----------------------------------------------------
    def set_source(self, src: ImageSource | None, message: str = ""):
        self.source = src
        self.message = message
        self.t_ms = 0.0
        self._source_changed()
        if self.fit_mode:
            self.zoom_fit()
        else:
            self._center()
        self.update()

    def set_time(self, t_ms: float):
        self.t_ms = t_ms
        self.update()

    def set_filter(self, f: int):
        self.filter = f
        self.update()

    def set_background(self, key: str):
        self.background = key if key in BACKGROUNDS else "checker"
        self.update()

    def set_adjust(self, **kw):
        self.adjust.update(kw)
        self.update()

    def image_size(self) -> QSizeF:
        return self.source.size if self.source else QSizeF(1, 1)

    def image_rect(self) -> QRectF:
        s = self.image_size()
        return QRectF(self.pan, QSizeF(s.width() * self.zoom, s.height() * self.zoom))

    def fit_zoom(self) -> float:
        s = self.image_size()
        if s.isEmpty():
            return 1.0
        return max(MIN_ZOOM, min(MAX_ZOOM, min(self.width() / s.width(), self.height() / s.height())))

    def zoom_fit(self):
        self.fit_mode = True
        self.zoom = self.fit_zoom()
        self._center()

    def zoom_actual(self):
        self.set_zoom(1.0)

    def zoom_in(self):
        self.set_zoom(self.zoom * ZOOM_STEP)

    def zoom_out(self):
        self.set_zoom(self.zoom / ZOOM_STEP)

    def set_zoom(self, z: float, anchor: QPointF | None = None):
        """Zoom keeping the image point under ``anchor`` (default: centre) still."""
        z = max(MIN_ZOOM, min(MAX_ZOOM, z))
        if anchor is None:
            anchor = QPointF(self.width() / 2, self.height() / 2)
        ix = (anchor.x() - self.pan.x()) / self.zoom
        iy = (anchor.y() - self.pan.y()) / self.zoom
        self.zoom = z
        self.fit_mode = False
        self.pan = QPointF(anchor.x() - ix * z, anchor.y() - iy * z)
        self._emit_view()

    def _center(self):
        s = self.image_size()
        self.pan = QPointF((self.width() - s.width() * self.zoom) / 2,
                           (self.height() - s.height() * self.zoom) / 2)
        self._emit_view()

    def _emit_view(self):
        self.update()
        self.viewChanged.emit()

    def render_backend(self) -> str:
        return "CPU (QPainter)"

    # ---- events ----------------------------------------------------------
    def resizeEvent(self, ev):
        old = ev.oldSize()
        super().resizeEvent(ev)
        if self.fit_mode:
            self.zoom_fit()
        elif old.isValid():
            self.pan += QPointF((self.width() - old.width()) / 2, (self.height() - old.height()) / 2)
            self._emit_view()

    def wheelEvent(self, ev):
        pd, ad = ev.pixelDelta(), ev.angleDelta()
        ctrl = bool(ev.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))
        if not pd.isNull() and not ctrl:
            # Trackpad two-finger scroll pans; pinch (native gesture) zooms.
            self.pan += QPointF(pd)
            self.fit_mode = False
            self._emit_view()
        elif ad.y() or ad.x():
            steps = (ad.y() or ad.x()) / 120.0
            self.set_zoom(self.zoom * (ZOOM_STEP ** steps), ev.position())
        ev.accept()

    def event(self, ev):
        if ev.type() == ev.Type.NativeGesture:
            if ev.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self.set_zoom(self.zoom * (1.0 + ev.value()), ev.position())
                return True
            if ev.gestureType() == Qt.NativeGestureType.SmartZoomNativeGesture:
                self._toggle_fit(ev.position())
                return True
        return super().event(ev)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton and self.source:
            self._drag_start = (ev.position(), QPointF(self.pan))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, ev):
        if self._drag_start is not None:
            p0, pan0 = self._drag_start
            self.pan = pan0 + (ev.position() - p0)
            self.fit_mode = False
            self._emit_view()
        self._report_cursor(ev.position())

    def mouseReleaseEvent(self, ev):
        if self._drag_start is not None:
            self._drag_start = None
            self.unsetCursor()

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self._toggle_fit(ev.position())

    def _toggle_fit(self, pos: QPointF):
        if self.fit_mode or abs(self.zoom - self.fit_zoom()) < 1e-6:
            self.set_zoom(1.0, pos)
        else:
            self.zoom_fit()

    def leaveEvent(self, ev):
        self.cursorInfo.emit("")
        super().leaveEvent(ev)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        for url in ev.mimeData().urls():
            if url.isLocalFile():
                self.fileDropped.emit(url.toLocalFile())
                break

    def _report_cursor(self, pos: QPointF):
        src = self.source
        if src is None:
            return
        x = (pos.x() - self.pan.x()) / self.zoom
        y = (pos.y() - self.pan.y()) / self.zoom
        s = src.size
        if not (0 <= x < s.width() and 0 <= y < s.height()):
            self.cursorInfo.emit("")
            return
        if isinstance(src, RasterSource):
            img = src.image_at(self.t_ms)
            c = img.pixelColor(int(x), int(y))
            self.cursorInfo.emit("x %d  y %d   #%02X%02X%02X%02X" % (
                int(x), int(y), c.alpha(), c.red(), c.green(), c.blue()))
        elif isinstance(src, VectorSource):
            vw, vh = src.doc.viewport
            self.cursorInfo.emit("viewport x %.2f  y %.2f" % (x * vw / s.width(), y * vh / s.height()))
        else:
            self.cursorInfo.emit("x %.1f  y %.1f" % (x, y))

    # ---- painting --------------------------------------------------------
    def _source_changed(self):
        pass

    def _paint_background(self, p: QPainter):
        label, color = BACKGROUNDS[self.background]
        p.fillRect(self.rect(), color)
        if self.background == "checker" and self.source is not None:
            r = self.image_rect().intersected(QRectF(self.rect()))
            if not r.isEmpty():
                p.drawTiledPixmap(r, self._checker, r.topLeft() - self.pan)

    def _paint_message(self, p: QPainter):
        p.setPen(QColor("#9a9a9a") if self.background in ("checker", "dark", "black") else QColor("#444"))
        text = self.message or ("Open an image or folder (Ctrl+O), or drop one here.\n\n"
                                "jpg  png  gif  webp  svg  vd  avd  xml")
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)

    def _visible_vector_image(self) -> tuple[QImage, QRectF] | None:
        """Rasterise the visible part of a vector image at device resolution."""
        rect = self.image_rect()
        vis = rect.intersected(QRectF(self.rect())).toAlignedRect()
        if vis.isEmpty():
            return None
        dpr = self.devicePixelRatioF()
        img = QImage(QSize(max(1, round(vis.width() * dpr)), max(1, round(vis.height() * dpr))),
                     QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.scale(dpr, dpr)
        p.translate(-vis.x(), -vis.y())
        self.source.paint(p, rect, self.t_ms)
        p.end()
        return img, QRectF(vis)

    def _paint_cpu_image(self, p: QPainter):
        src = self.source
        if src.is_vector:
            out = self._visible_vector_image()
            if out:
                p.drawImage(out[1], out[0])
            return
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.filter != FILTER_NEAREST)
        src.paint(p, self.image_rect(), self.t_ms)


class CPUCanvas(_CanvasMixin, QWidget):
    viewChanged = pyqtSignal()            # zoom / pan / fit changed
    cursorInfo = pyqtSignal(str)          # pixel readout under the mouse
    fileDropped = pyqtSignal(str)

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self._init_state()

    def paintEvent(self, _ev):
        p = QPainter(self)
        self._paint_background(p)
        if self.source is None:
            self._paint_message(p)
        else:
            self._paint_cpu_image(p)
        p.end()


if HAS_GL:
    class GLCanvas(_CanvasMixin, QOpenGLWidget):
        viewChanged = pyqtSignal()            # zoom / pan / fit changed
        cursorInfo = pyqtSignal(str)          # pixel readout under the mouse
        fileDropped = pyqtSignal(str)
    
        def __init__(self, parent=None):
            QOpenGLWidget.__init__(self, parent)
            self._init_state()
            self._gl_ok = True
            self._gl_ready = False
            self._f = None
            self._prog = None
            self._vao = None
            self._tex = None
            self._tex_key = None
            self.gl_error = ""

        def render_backend(self) -> str:
            if self._gl_ok and self._gl_ready:
                fmt = self.context().format()
                return "OpenGL %d.%d shader" % (fmt.majorVersion(), fmt.minorVersion())
            return "CPU (QPainter)" + (" - %s" % self.gl_error if self.gl_error else "")

        def initializeGL(self):
            try:
                ctx = self.context()
                self._f = QOpenGLVersionFunctionsFactory.get(QOpenGLVersionProfile(ctx.format()), ctx)
                if self._f is None:
                    raise RuntimeError("no OpenGL 4.1 functions (context is %d.%d)" % (
                        ctx.format().majorVersion(), ctx.format().minorVersion()))
                self._f.initializeOpenGLFunctions()
                prog = QOpenGLShaderProgram(self)
                if (not prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex,
                                                     resources.load_shader("image.vert"))
                        or not prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment,
                                                            resources.load_shader("image.frag"))
                        or not prog.link()):
                    raise RuntimeError("shader build failed:\n%s" % prog.log())
                self._prog = prog
                self._loc = {n: prog.uniformLocation(n) for n in (
                    "uRect", "uTex", "uFilter", "uScale",
                    "uBrightness", "uContrast", "uSaturation", "uGamma")}
                self._vao = QOpenGLVertexArrayObject(self)
                self._vao.create()
                ctx.aboutToBeDestroyed.connect(self._release_gl)
                self._gl_ready = True
            except Exception as exc:  # noqa: BLE001 - any GL failure -> CPU fallback
                self.gl_error = str(exc).splitlines()[0]
                print("image-viewer: OpenGL rendering disabled, using CPU: %s" % exc, file=sys.stderr)
                self._gl_ok = False
            self.viewChanged.emit()

        def _release_gl(self):
            if not self._gl_ready:
                return
            self.makeCurrent()
            self._drop_texture()
            self._gl_ready = False
            self.doneCurrent()

        def _drop_texture(self):
            if self._tex is not None:
                self._tex.destroy()
            self._tex = None
            self._tex_key = None

        def _source_changed(self):
            self._tex_key = None     # texture rebuilt on next paint

        def paintGL(self):
            p = QPainter(self)
            self._paint_background(p)
            if self.source is None:
                self._paint_message(p)
            elif self._gl_ok and self._gl_ready:
                self._paint_gl_image(p)
            else:
                self._paint_cpu_image(p)
            p.end()

        def _upload(self, img: QImage, key):
            """Upload img as the current texture; key=None always re-uploads."""
            if key is not None and key == self._tex_key and self._tex is not None:
                return
            self._drop_texture()
            img = img.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
            T = QOpenGLTexture
            tex = T(T.Target.Target2D)
            tex.setFormat(T.TextureFormat.RGBA8_UNorm)
            tex.setSize(img.width(), img.height())
            tex.setMipLevels(tex.maximumMipLevels())
            tex.setMinMagFilters(T.Filter.LinearMipMapLinear, T.Filter.Linear)
            tex.setWrapMode(T.WrapMode.ClampToEdge)
            tex.allocateStorage(T.PixelFormat.RGBA, T.PixelType.UInt8)
            tex.setData(T.PixelFormat.RGBA, T.PixelType.UInt8, img.constBits().asstring(img.sizeInBytes()))
            self._tex, self._tex_key = tex, key

        def _paint_gl_image(self, p: QPainter):
            src = self.source
            if src.is_vector:
                out = self._visible_vector_image()
                if out is None:
                    return
                img, rect = out
                # Rasterised at screen resolution: a 1:1 copy, never resampled.
                self._upload(img, None)
                filt, scale = FILTER_NEAREST, 1.0
            else:
                img = src.image_at(self.t_ms)
                self._upload(img, (id(src), src.frame_at(self.t_ms)))
                rect = self.image_rect()
                filt, scale = self.filter, self.zoom * self.devicePixelRatioF()
            p.beginNativePainting()
            try:
                self._draw_quad(rect, filt, scale)
            finally:
                p.endNativePainting()

        def _draw_quad(self, rect: QRectF, filt: int, scale: float):
            f, L, a = self._f, self._loc, self.adjust
            W, H = max(1, self.width()), max(1, self.height())
            dpr = self.devicePixelRatioF()
            f.glViewport(0, 0, int(round(W * dpr)), int(round(H * dpr)))
            f.glEnable(_GL_BLEND)
            f.glBlendFunc(_GL_ONE, _GL_ONE_MINUS_SRC_ALPHA)   # shader outputs premultiplied
            self._prog.bind()
            self._tex.bind(0)
            f.glUniform4f(L["uRect"], 2.0 * rect.left() / W - 1.0, 1.0 - 2.0 * rect.top() / H,
                          2.0 * rect.right() / W - 1.0, 1.0 - 2.0 * rect.bottom() / H)
            f.glUniform1i(L["uTex"], 0)
            f.glUniform1i(L["uFilter"], int(filt))
            f.glUniform1f(L["uScale"], float(scale))
            f.glUniform1f(L["uBrightness"], float(a["brightness"]))
            f.glUniform1f(L["uContrast"], float(a["contrast"]))
            f.glUniform1f(L["uSaturation"], float(a["saturation"]))
            f.glUniform1f(L["uGamma"], float(a["gamma"]))
            self._vao.bind()
            f.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
            self._vao.release()
            self._tex.release(0)
            self._prog.release()


def make_canvas(use_gl: bool, parent=None):
    if use_gl and HAS_GL:
        return GLCanvas(parent)
    return CPUCanvas(parent)


def configure_gl_surface():
    """Request an OpenGL 4.1 core context (needed on macOS). Call before QApplication."""
    if not HAS_GL:
        return
    from PyQt6.QtGui import QSurfaceFormat
    fmt = QSurfaceFormat()
    fmt.setVersion(4, 1)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
