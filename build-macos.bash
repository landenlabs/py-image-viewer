#!/bin/bash
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
# Build the macOS packages with PyInstaller. Used locally and by
# .github/workflows/build.yml. Outputs in dist/:
#
#   Image Viewer.app                        the application bundle
#   Image-Viewer-<ver>-macos.dmg            drag-to-Applications disk image
#   Image-Viewer-<ver>-macos.pkg            installer, puts the app in /Applications
#   Image-Viewer-<ver>-macos-app.zip        the .app, zipped
#   image-viewer                            single-file command-line binary
#   image-viewer-<ver>-macos-cli.tar.gz     that binary, tarred (keeps the exec bit)
#
# Usage:  ./build-macos.bash [--no-install]   (--no-install skips pip install)

set -euo pipefail
cd "$(dirname "$0")"

APP_NAME="Image Viewer"
BUNDLE_ID="com.landenlabs.ImageViewer"
VERSION="$(tr -d ' \n\r' < VERSION)"
VERSION="${VERSION#v}"
PY="${PYTHON:-python3}"

if [[ "${1:-}" != "--no-install" ]]; then
    "$PY" -m pip install -r requirements.txt pyinstaller
fi

DATA=(
    --add-data "icon.png:."
    --add-data "screens/landenlabs_400.webp:screens"
    --add-data "imageviewer/shaders:imageviewer/shaders"
)

rm -rf build dist

# ---- 1. The .app bundle (onedir: fast start, proper Info.plist + Dock icon)
"$PY" -m PyInstaller --noconfirm --windowed --name "$APP_NAME" \
    --icon icon.icns --osx-bundle-identifier "$BUNDLE_ID" \
    "${DATA[@]}" image-viewer.py

APP="dist/$APP_NAME.app"
PLIST="$APP/Contents/Info.plist"
plutil -replace CFBundleShortVersionString -string "$VERSION" "$PLIST"
plutil -replace CFBundleVersion -string "$VERSION" "$PLIST"
plutil -replace NSHumanReadableCopyright -string "Copyright (c) 2026 LanDen Labs - Dennis Lang" "$PLIST"
plutil -replace NSHighResolutionCapable -bool true "$PLIST"
# Offer the app in Finder's "Open With" menu for the formats it views.
plutil -replace CFBundleDocumentTypes -json '[
  {"CFBundleTypeName": "Image", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
   "LSItemContentTypes": ["public.jpeg", "public.png", "com.compuserve.gif", "org.webmproject.webp",
                          "com.microsoft.bmp", "com.microsoft.ico", "com.apple.icns",
                          "public.svg-image"]},
  {"CFBundleTypeName": "Android Vector Drawable", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
   "CFBundleTypeExtensions": ["xml", "vd", "avd", "svgz"]}
]' "$PLIST"
# Ad-hoc sign after editing Info.plist (Apple Silicon refuses to run unsigned code).
codesign --force --deep --sign - "$APP"

# ---- 2. Zipped .app
ditto -c -k --sequesterRsrc --keepParent "$APP" "dist/Image-Viewer-$VERSION-macos-app.zip"

# ---- 3. .dmg with an Applications shortcut to drag onto
STAGE="build/dmg"
rm -rf "$STAGE"
mkdir -p "$STAGE"
ditto "$APP" "$STAGE/$APP_NAME.app"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "$APP_NAME $VERSION" -srcfolder "$STAGE" -ov -format UDZO \
    "dist/Image-Viewer-$VERSION-macos.dmg"

# ---- 4. .pkg installing to /Applications
# BundleIsRelocatable=false: otherwise Installer "upgrades" any other copy of
# the app it finds by bundle id (e.g. the one in dist/) instead of /Applications.
ROOT="build/pkgroot"
rm -rf "$ROOT"
mkdir -p "$ROOT"
ditto "$APP" "$ROOT/$APP_NAME.app"
pkgbuild --analyze --root "$ROOT" build/component.plist
plutil -replace 0.BundleIsRelocatable -bool false build/component.plist
pkgbuild --root "$ROOT" --component-plist build/component.plist \
    --identifier "$BUNDLE_ID" --version "$VERSION" --install-location /Applications \
    "dist/Image-Viewer-$VERSION-macos.pkg"

# ---- 5. Single-file command-line binary (copy anywhere, e.g. ~/opt/bin)
"$PY" -m PyInstaller --noconfirm --onefile --name image-viewer \
    --icon "$PWD/icon.icns" --workpath build/cli --specpath build/cli \
    --add-data "$PWD/icon.png:." \
    --add-data "$PWD/screens/landenlabs_400.webp:screens" \
    --add-data "$PWD/imageviewer/shaders:imageviewer/shaders" \
    image-viewer.py
tar -C dist -czf "dist/image-viewer-$VERSION-macos-cli.tar.gz" image-viewer

rm -f "$APP_NAME.spec"
echo
echo "Built (version $VERSION):"
ls -1 dist
