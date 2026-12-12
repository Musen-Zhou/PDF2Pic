from __future__ import annotations

import argparse
import base64
import os
import sys

from .metadata import APP_METADATA


def _attach_parent_console() -> None:
    """Make output visible when the frozen windowed executable is called by a shell."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes
        import msvcrt

        kernel32 = ctypes.windll.kernel32
        kernel32.AttachConsole(-1)
        kernel32.SetConsoleOutputCP(65001)
        for attribute, handle_id in (("stdout", -11), ("stderr", -12)):
            handle = kernel32.GetStdHandle(handle_id)
            if handle not in (0, -1):
                descriptor = msvcrt.open_osfhandle(handle, os.O_WRONLY)
                stream = os.fdopen(
                    descriptor,
                    "w",
                    encoding="utf-8",
                    errors="replace",
                    closefd=False,
                )
                setattr(sys, attribute, stream)
    except (OSError, AttributeError):
        # Exit codes remain usable even if the parent process has no console.
        pass


def self_test() -> tuple[bool, str]:
    try:
        import pypdfium2 as pdfium
        from tkinterdnd2 import TkinterDnD

        sample = base64.b64decode(
            "JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoK"
            "MiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVu"
            "ZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoK"
            "NCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Cj4+Ci9NZWRpYUJveCBbIDAu"
            "MCAwLjAgNzIgNzIgXQovUGFyZW50IDIgMCBSCj4+CmVuZG9iagp4cmVmCjAgNQowMDAwMDAw"
            "MDAwIDY1NTM1IGYgCjAwMDAwMDAwMTUgMDAwMDAgbiAKMDAwMDAwMDA1NCAwMDAwMCBuIAow"
            "MDAwMDAwMTEzIDAwMDAwIG4gCjAwMDAwMDAxNjIgMDAwMDAgbiAKdHJhaWxlcgo8PAovU2l6"
            "ZSA1Ci9Sb290IDMgMCBSCi9JbmZvIDEgMCBSCj4+CnN0YXJ0eHJlZgoyNTQKJSVFT0YK"
        )
        document = pdfium.PdfDocument(sample)
        page = document[0]
        bitmap = page.render(scale=1)
        image = bitmap.to_pil()
        try:
            if image.size != (72, 72):
                raise RuntimeError(f"PDFium 测试页尺寸异常：{image.size}")
        finally:
            image.close()
            bitmap.close()
            page.close()
            document.close()

        # Exercise the actual spawn path as well as the in-process renderer.
        # A frozen Windows executable needs its own multiprocessing bootstrap.
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PIL import Image
        from .core import RenderOptions, render_pdf

        with TemporaryDirectory(prefix="pdf2pic-check-") as folder:
            source = Path(folder) / "sample.pdf"
            source.write_bytes(sample)
            result = render_pdf(source, source, source.parent, RenderOptions(dpi=72, tiled=True))
            with Image.open(result.output_dir / "sample_page_0001.png") as tiled:
                if tiled.size != (72, 72):
                    raise RuntimeError(f"分块渲染尺寸异常：{tiled.size}")
                tiled.verify()

        root = TkinterDnD.Tk()
        root.withdraw()
        try:
            root.tk.call("package", "require", "tkdnd")
        finally:
            root.destroy()
        return True, "PDFium 渲染、分块子进程、Pillow、Tk 和拖拽组件自检正常"
    except Exception as exc:
        return False, f"自检失败：{exc}"


def run(argv: list[str] | None = None) -> int:
    arguments = list(argv) if argv is not None else sys.argv[1:]
    if arguments:
        _attach_parent_console()
    parser = argparse.ArgumentParser(add_help=True, prog=APP_METADATA.app_name)
    parser.add_argument("--version", action="store_true", help="显示版本")
    parser.add_argument("--self-test", action="store_true", help="执行运行环境自检")
    args = parser.parse_args(arguments)
    if args.version:
        print(f"{APP_METADATA.app_name} {APP_METADATA.version}")
        return 0
    if args.self_test:
        passed, message = self_test()
        print(message)
        return 0 if passed else 1

    from .app import main

    main()
    return 0


def main() -> None:
    raise SystemExit(run(sys.argv[1:]))
