<table border="0">
  <tr>
    <td>
      <!-- VERSION -->v6.12.20<br>
      <!-- DATE -->23-Dec-2026<br>
      macOS &nbsp;|&nbsp; Windows &nbsp;|&nbsp; Linux<br>
      <a href="https://landenlabs.com">Home</a>
    </td>
    <td>
      <a href="https://landenlabs.com">
        <img src="screens/landenlabs_400.webp" width="300" alt="LanDen Labs">
      </a>
    </td>
  </tr>
</table>

<img src="icon.png" width="72" align="left" alt="Image Viewer icon">

# Image Viewer

A Python + Qt (PyQt6) image viewer for raster images, SVG, and Android vector drawables, with
playback for the animated ones. It shows images only and has no editing tools.

**By [LanDen Labs](https://github.com/landenlabs) (2026)**

---

## Screenshots

<table border="0">
  <tr>
    <th>Main window</th>
    <th>About dialog</th>
  </tr>
  <tr>
    <td valign="top">
      <img src="screens/viewer-1.png" width="560" alt="Image Viewer main window">
    </td>
    <td valign="top">
      <img src="screens/about.png" width="260" alt="Image Viewer About dialog">
    </td>
  </tr>
  <tr>
    <td valign="top">
      An Android vector drawable (<code>images/vd.xml</code>, 108×108 dp) zoomed to fit at 508%
      over the checkerboard background, with the navigation and animation toolbars above and
      the file info in the status bar.
    </td>
    <td valign="top">
      Help → About, with the LanDen Labs animation, version, build date and the active
      rendering backend.
    </td>
  </tr>
  <tr>
    <th>Animated vector drawable</th>
    <th></th>
  </tr>
  <tr>
    <td valign="top">
      <img src="screens/viewer-2.png" width="560" alt="Image Viewer playing an animated vector drawable">
    </td>
    <td valign="top">
      An Android AnimatedVectorDrawable (<code>images/avd.xml</code>, 64×64 dp) playing at 858%
      fit: rain drops fall from the cloud on a 1.60 s loop that repeats forever. The timeline
      slider shows the position in the loop; because the animation repeats endlessly, the time
      label counts total elapsed time against the 1.60 s loop length.
    </td>
  </tr>
</table>

---

## Formats

| Type | Extensions | Animation |
|---|---|---|
| JPEG | `.jpg` `.jpeg` (EXIF orientation applied) | |
| PNG, BMP | `.png` `.bmp` | |
| GIF | `.gif` | ✓ per-frame delays |
| WebP | `.webp` | ✓ per-frame delays |
| Windows icon | `.ico` (shows the largest embedded size) | |
| macOS icon | `.icns` (shows the largest embedded size) | |
| SVG | `.svg` `.svgz` | ✓ SMIL `animateTransform`, `animateColor`, `animateMotion` (Qt SVG limits apply; plain `<animate>` is not drawn) |
| Android VectorDrawable | `.vd`, or `.xml` with a `<vector>` root | |
| Android AnimatedVectorDrawable | `.avd`, or `.xml` with an `<animated-vector>` root | ✓ `objectAnimator`, `set`, keyframes, path morphing, trim paths, interpolators, repeat / reverse |

Folders list only the supported files. An `.xml` file is listed only if its root element is
`<vector>` or `<animated-vector>`, so layouts and manifests don't show up. The vector-drawable
renderer comes from [EditMotion](../../projects-android/_all/all-EditMotion/py-editor) and draws
the same way Android does (group matrix order, stroke scaling, clip paths, trim paths).

---

## Features

- **Navigation.** Open a file (Ctrl+O) or a folder (Ctrl+Shift+O), or drop one on the window.
  Use ← → / Page Up / Page Down to step through the images in the folder, and Home / End for the
  first and last. The list follows files that are added, removed or renamed in the folder.
- **Zoom and pan.** Mouse wheel or pinch zooms at the cursor. `+` / `−` zoom in and out, `0` / `F`
  zooms to fit, and `1` shows actual size. Drag or scroll with the trackpad to pan, and
  double-click to switch between fit and 100%. Zoom to fit stays on as you move to other images.
  Vector images are redrawn at screen resolution, so they stay sharp at any zoom.
- **Animation.** GIF, WebP, animated SVG and AVD files play automatically (turn this off in the
  Animation menu). Space plays or pauses, `,` / `.` step one frame, and `R` rewinds. The timeline
  slider scrubs, and you can set the speed from 0.25× to 4× and turn looping on or off.
- **Files panel** (left, View → Files Panel, ⌥⌘1 / Ctrl+Alt+1). Lists the folder's images and
  sub-folders. Click an image to view it; ⇧-click or ⌘/Ctrl-click selects several. Three views:
  **List** (names), **Details** (name, type, date modified, size; click a header to sort) and
  **Icons** (thumbnails, drawn in the background, with a size slider). The Sort menu sets the
  order, which Next / Previous also follow. Sub-folders are listed first, under a `..` entry for the
  parent folder: double-click (or Enter) to open one, and Backspace, ⌥↑ / Alt+Up or the Up button to
  go back up.
  Right-click for Open With, Rename, Duplicate, Move to Trash (every selected file), Show in Finder and Copy
  Path. Drag the panel's edge to resize it, close it to collapse it, or drag its title to float it.
- **Properties panel** (right, View → Properties Panel, ⌘I / Ctrl+I). File name, folder, size,
  dates and permissions; image kind, dimensions, aspect, pixel format, bit depth, alpha, color
  space, resolution, frames and duration (viewport / view box for vectors); text metadata, plus
  camera EXIF when Pillow is installed. The **palette** comes from the best available source: the
  file's own color table for indexed GIF / PNG / BMP, the hex colors declared in SVG and Android
  vector files, otherwise 8–64 dominant colors estimated from the pixels (the clustering approach
  from py-color-picker). Hover a swatch for its hex, RGB and share; click to copy it, or Copy to
  copy them all.
- **Print** (File → Print, Ctrl+P / ⌘P, or the toolbar button). Prints the image being viewed (for
  an animation, the frame on screen). Choose the paper, portrait / landscape / automatic
  orientation, fit to page, fill page or a custom scale (100% = actual size), margins, and
  centering, with a live preview. **Print…** then opens the system print dialog for the printer,
  copies and other printer options.
- **File actions** (File menu):
  - **Open With** (also on the Files panel's right-click menu). Opens the selected files in another
    program, such as a paint program. macOS lists the applications for that file type, plus Other…
    to pick any application; Windows shows its own "open with" dialog (one file at a time); Linux
    lets you pick a program and remembers it. Edits saved there show when you return to the viewer.
  - **Rename** (F2). The name is selected without the extension. Existing names are rejected, and
    a case-only rename works on case-insensitive disks.
  - **Duplicate** (Ctrl+D). Copies to `name copy.ext`, then `name copy 2.ext`, and so on.
  - **Move to Trash** (Delete or Ctrl+Backspace, which is ⌘⌫ on a Mac). Asks first. Applies to every
    file selected in the Files panel, else the current image. On Windows the file goes to the
    Recycle Bin. If the Trash isn't available, it asks before deleting the file
    permanently.
  - **Show in Finder / Explorer** and **Copy Path**.
- **View options.** Interpolation can be Nearest (pixelated), Bilinear (mipmapped when shrinking)
  or Bicubic. The background can be checkerboard, dark, light, black or white. There is also a
  full-screen mode. The status bar shows the format, size, frame count and duration, plus the
  pixel color (`#AARRGGBB`) or vector viewport coordinates under the cursor.

---

## Rendering (OpenGL)

The image canvas is a `QOpenGLWidget` (the approach comes from `tile-viewer`). Images are drawn
by our own GLSL shader, [`imageviewer/shaders/image.frag`](imageviewer/shaders/image.frag):

- Raster frames are uploaded to the GPU once per frame change, so zooming and panning only move
  the quad.
- The fragment shader does the interpolation (nearest, hardware bilinear or trilinear, or a
  16-tap Catmull-Rom bicubic) and color adjustments. The brightness, contrast, saturation and
  gamma uniforms are already wired up at identity values. This is where future smoothing,
  interpolation or color work goes, and it only needs new uniforms and UI.
- Vector images are rasterized on the CPU at device resolution for just the visible area, then
  drawn 1:1.

Without OpenGL 4.1, or if the shader fails to build, the viewer falls back to QPainter. You can
force that with `--no-gl` or `IMAGEVIEWER_NO_GL=1`. Help → About shows which backend is active.

---

## Run

```
pip3 install -r requirements.txt
python3 image-viewer.py                  # empty window
python3 image-viewer.py images           # a folder
python3 image-viewer.py images/avd.xml   # a file (and its folder)
python3 -m imageviewer images            # same, as a package
python3 image-viewer.py --no-gl ~/Pictures   # QPainter instead of OpenGL
python3 image-viewer.py --help | --version
```

A file opens with the rest of its folder, so Next and Previous work. A folder opens at its first
image. A path that doesn't exist prints an error and exits with status 2. On macOS the app also
accepts files sent by Finder "Open With" or dropped on its Dock icon.

---

## Layout

| Path | What it is |
|---|---|
| `image-viewer.py` | Entry point (PyInstaller target) |
| `imageviewer/__init__.py` | `__version__` (updated by `set-version.bash`) |
| `imageviewer/app.py` | Main window, navigation, playback, file actions, About dialog |
| `imageviewer/browser.py` | Files panel: list / details / icon views, background thumbnails, sort order |
| `imageviewer/printing.py` | Print options dialog with preview, page layout |
| `imageviewer/openwith.py` | Open With menu: finds and launches other programs |
| `imageviewer/props.py` | Properties panel: file + image properties, palette extraction and swatches |
| `imageviewer/canvas.py` | Zoom/pan canvas: OpenGL shader path + QPainter fallback |
| `imageviewer/sources.py` | Loaders: raster (all frames + delays), icons (largest size), SVG, Android vector |
| `imageviewer/shaders/` | GLSL vertex / fragment shaders |
| `imageviewer/vector/` | Android VectorDrawable / AVD parser, animation evaluator and renderer (from EditMotion) |
| `images/` | Sample images, one per supported type |
| `build-macos.bash` / `build-windows.ps1` | PyInstaller packaging (used by the GitHub Action) |

---

## Install

Download from the [GitHub Releases](../../releases) page:

| File | What it is |
|---|---|
| `Image-Viewer-X.Y.Z-macos.dmg` | Open it and drag **Image Viewer** onto Applications |
| `Image-Viewer-X.Y.Z-macos.pkg` | Installer; puts **Image Viewer.app** in /Applications |
| `Image-Viewer-X.Y.Z-macos-app.zip` | The `.app` alone, to put anywhere |
| `image-viewer-X.Y.Z-macos-cli.tar.gz` | Single-file `image-viewer` program to copy onto your PATH (e.g. `~/opt/bin`) and run from Terminal: `image-viewer ~/Pictures` |
| `Image-Viewer-X.Y.Z-windows.exe` | Single-file Windows program; copy anywhere and run |
| `Image-Viewer-X.Y.Z-windows-portable.zip` | Windows folder build; unzip and run `Image Viewer.exe` (starts faster than the single file) |

The macOS builds are for Apple Silicon. They are ad-hoc signed, not notarized by Apple, so the
first time macOS may say it can't verify the app: right-click it and choose **Open**, or run
`xattr -dr com.apple.quarantine "/Applications/Image Viewer.app"`. Windows SmartScreen may
likewise ask you to choose **More info → Run anyway**.

To run from source on your PATH instead, symlink the launcher (don't copy it: it needs the
`imageviewer/` folder beside it):
`ln -s "$PWD/image-viewer.py" ~/opt/bin/image-viewer.py`

---

## Build and release

`./set-version.bash -version X.Y.Z -message "..."` updates `VERSION`,
`imageviewer/__init__.py` and the README markers, then commits, tags and pushes. A `v*` tag runs
`.github/workflows/build.yml`, which builds every file in the table above on GitHub's macOS and
Windows runners and publishes them as a GitHub Release. **Actions → Build and Release → Run
workflow** builds the same files as downloadable artifacts without making a release.

The workflow calls the same scripts you can run locally:

- `./build-macos.bash`: `.app`, `.dmg`, `.pkg`, zipped app and single-file binary into `dist/`
  (needs Xcode command-line tools for `codesign`, `pkgbuild`, `hdiutil`)
- `.\build-windows.ps1`: single-file `.exe` (with a version resource generated from `VERSION`)
  and the portable zip

Both run `pip install -r requirements.txt pyinstaller` first; pass `--no-install` /
`-NoInstall` to skip that. After changing `icon.png`, run `python3 make-icons.py` to regenerate
`icon.ico` / `icon.icns`.

---

## Privacy

Image Viewer collects no data and makes no network connections. See the
[Privacy Policy](https://landenlabs.github.io/py-image-viewer/privacy.html)
(source: [docs/privacy.html](docs/privacy.html)).

---

## License

Licensed under the [Apache License 2.0](LICENSE).

Apache 2.0 © [LanDen Labs](https://github.com/landenlabs) 2026 — Dennis Lang, <https://landenlabs.com>
