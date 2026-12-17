# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
# Build the Windows packages with PyInstaller. Used locally and by
# .github/workflows/build.yml. Outputs in dist\:
#
#   image-viewer.exe                         single-file program (copy anywhere)
#   Image-Viewer-<ver>-windows.exe           same file, versioned name for the release
#   Image-Viewer-<ver>-windows-portable.zip  folder build: starts faster than the single file
#
# Usage:  .\build-windows.ps1 [-NoInstall]

param([switch]$NoInstall)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$Version = (Get-Content VERSION -Raw).Trim().TrimStart("v")
$Py = if ($env:PYTHON) { $env:PYTHON } else { "python" }

if (-not $NoInstall) {
    & $Py -m pip install -r requirements.txt pyinstaller
    if ($LASTEXITCODE) { throw "pip install failed" }
}

$Root = (Get-Location).Path
$Data = @(
    "--add-data", "$Root\icon.png;.",
    "--add-data", "$Root\screens\landenlabs_400.webp;screens",
    "--add-data", "$Root\imageviewer\shaders;imageviewer\shaders"
)

Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force build | Out-Null

# Windows version resource (Explorer -> Properties -> Details), generated
# from VERSION so set-version.bash stays the single source of truth.
$Parts = @($Version.Split(".") | ForEach-Object { [int]$_ })
while ($Parts.Count -lt 4) { $Parts += 0 }
$Tuple = ($Parts[0..3] -join ", ")
$Dotted = ($Parts[0..3] -join ".")
$VersionFile = "$Root\build\windows_version_info.txt"
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($Tuple), prodvers=($Tuple), mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'LanDen Labs'),
      StringStruct('FileDescription', 'Image Viewer'),
      StringStruct('FileVersion', '$Dotted'),
      StringStruct('InternalName', 'image-viewer'),
      StringStruct('LegalCopyright', '(c) 2026 LanDen Labs - Dennis Lang'),
      StringStruct('OriginalFilename', 'image-viewer.exe'),
      StringStruct('ProductName', 'Image Viewer'),
      StringStruct('ProductVersion', '$Dotted')])]),
    VarFileInfo([VarStruct('Translation', [0x0409, 1200])])
  ]
)
"@ | Set-Content -Encoding UTF8 $VersionFile

# Single-file .exe
& $Py -m PyInstaller --noconfirm --onefile --windowed --name image-viewer `
    --icon "$Root\icon.ico" --version-file $VersionFile --workpath build\onefile --specpath build\onefile @Data image-viewer.py
if ($LASTEXITCODE) { throw "PyInstaller (onefile) failed" }
Copy-Item dist\image-viewer.exe "dist\Image-Viewer-$Version-windows.exe"

# Folder build, zipped (no unpack step at launch, so it opens faster)
& $Py -m PyInstaller --noconfirm --onedir --windowed --name "Image Viewer" `
    --icon "$Root\icon.ico" --version-file $VersionFile --workpath build\onedir --specpath build\onedir `
    --distpath build\onedir-dist @Data image-viewer.py
if ($LASTEXITCODE) { throw "PyInstaller (onedir) failed" }
Compress-Archive -Force -Path "build\onedir-dist\Image Viewer" `
    -DestinationPath "dist\Image-Viewer-$Version-windows-portable.zip"

Write-Host ""
Write-Host "Built (version $Version):"
Get-ChildItem dist | ForEach-Object { $_.Name }
