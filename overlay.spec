# PyInstaller spec for PoE2ShadeOverlay.exe (build on Windows: build.bat)
# Onefile, windowed (no console). config.json / templates / digits\
# are read from the folder the exe sits in (app_base_dir() in
# overlay.py), so copying the exe into an existing calibrated folder
# carries calibration over. defaults\ (author's calibration, captured
# by capture-defaults.bat) IS bundled: on first run in an empty folder
# the exe seeds config.json/templates/digits from it, never
# overwriting existing user files. fixtures\ (self-test) also bundled.
# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ["overlay.py"],
    pathex=[],
    binaries=[],
    datas=[("fixtures", "fixtures"), ("defaults", "defaults"),
           ("icon.png", "."), ("overlay.ico", ".")],
    hiddenimports=["keyboard", "mss", "pytesseract", "PIL.ImageTk",
                   "pystray", "pystray._win32", "PIL.Image",
                   "PIL.ImageDraw"],  # tray icon (programmatic image)
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PoE2ShadeOverlay",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX-packed exes trip antivirus more often
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,      # windowed; --debug/--self-test open a console,
                        # otherwise logs go to overlay.log next to the exe
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="overlay.ico",  # Seven Shades icon (1.2.4)
)
