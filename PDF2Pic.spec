# -*- mode: python ; coding: utf-8 -*-

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

hiddenimports = ["pythoncom", "pywintypes", "win32com.client"]
binaries = []
datas = collect_data_files("tkinterdnd2")
for distribution in ("pypdfium2", "Pillow", "pywin32", "tkinterdnd2", "pyinstaller"):
    datas += copy_metadata(distribution)
python_license = Path(sys.base_prefix) / "LICENSE.txt"
if python_license.is_file():
    datas.append((str(python_license), "licenses/Python"))
datas += [
    ("LICENSE", "."),
    ("THIRD_PARTY_NOTICES.md", "."),
    ("README.md", "."),
    ("docs/简明使用说明.md", "."),
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["numpy", "pypdf", "PIL.AvifImagePlugin"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PDF2Pic",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    name="PDF2Pic",
)
