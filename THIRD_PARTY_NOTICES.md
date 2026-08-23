# Third-party notices

PDF2Pic is distributed under the MIT License. Its Windows binary distribution
contains third-party components under their own licenses. The upstream license
texts shipped by those components remain controlling.

| Component | Purpose | License |
| --- | --- | --- |
| CPython | Python runtime | Python Software Foundation License |
| Tcl/Tk | Desktop UI runtime | Tcl/Tk license |
| pypdfium2 | Python bindings for PDFium | Apache-2.0 OR BSD-3-Clause |
| PDFium and bundled dependencies | PDF rendering | BSD-style and component-specific licenses |
| Pillow | PNG/JPEG encoding and image inspection | HPND |
| pywin32 | Microsoft Office automation | Python Software Foundation License |
| tkinterdnd2 | Python Tk drag-and-drop wrapper | MIT |
| TkDND | Native drag-and-drop extension | Tcl/Tk-style license |
| PyInstaller bootloader | Windows application packaging | GPL-2.0-or-later with the PyInstaller bootloader exception |

Binary releases must include this file plus the complete license bundle supplied
by `pypdfium2`/PDFium. Dependency versions used for a release are recorded in
the release build log and generated package manifest.

LibreOffice and Microsoft Office are not bundled with the lightweight release.
If LibreOffice is bundled in a future edition, its MPL-2.0 and all included
third-party notices must be added to that edition.

Upstream projects:

- https://www.python.org/
- https://www.tcl.tk/
- https://github.com/pypdfium2-team/pypdfium2
- https://pdfium.googlesource.com/pdfium/
- https://python-pillow.github.io/
- https://github.com/mhammond/pywin32
- https://github.com/Eliav2/tkinterdnd2
- https://github.com/petasis/tkdnd
- https://pyinstaller.org/
