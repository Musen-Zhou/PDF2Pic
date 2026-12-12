# -*- mode: python ; coding: utf-8 -*-

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata
from PyInstaller.utils.win32 import versioninfo as vi
from pdf2pic.artwork import logo
from pdf2pic.metadata import APP_METADATA

# Windows Explorer, --version and the About dialog use the same release number.
version = APP_METADATA.version
version_parts = (*map(int, version.split(".")), 0)
windows_version = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=version_parts, prodvers=version_parts),
    kids=[
        vi.StringFileInfo([vi.StringTable("080404B0", [
            vi.StringStruct("ProductName", APP_METADATA.app_name),
            vi.StringStruct("FileDescription", "PDF2Pic 文档图片工具"),
            vi.StringStruct("OriginalFilename", "PDF2Pic.exe"),
            vi.StringStruct("FileVersion", version),
            vi.StringStruct("ProductVersion", version),
        ])]),
        vi.VarFileInfo([vi.VarStruct("Translation", [0x0804, 1200])]),
    ],
)

app_icon = Path(workpath) / "PDF2Pic.ico"
logo(256).save(app_icon, format="ICO")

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
    icon=str(app_icon),
    version=windows_version,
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
