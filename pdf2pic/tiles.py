"""Render one page in a disposable process with bounded RGB strip buffers."""

from __future__ import annotations

import multiprocessing
import struct
import tempfile
import threading
import zlib
from contextlib import closing
from pathlib import Path
from typing import BinaryIO

from .core import ConversionError, _check_cancelled, _open_pdf


MAX_TILED_EDGE = 120_000
MAX_TILED_PIXELS = 600_000_000
_BITMAP_BYTES = 12 * 1024 * 1024
_OVERLAP = 2


def _chunk(stream: BinaryIO, tag: bytes, data: bytes) -> None:
    stream.write(struct.pack(">I", len(data)))
    stream.write(tag)
    stream.write(data)
    stream.write(struct.pack(">I", zlib.crc32(data, zlib.crc32(tag))))


def _write_png(page, stream: BinaryIO, width: int, height: int, dpi: int | None) -> None:
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    stream.write(b"\x89PNG\r\n\x1a\n")
    _chunk(stream, b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    if dpi is not None:
        ppm = round(dpi / 0.0254)
        _chunk(stream, b"pHYs", struct.pack(">IIB", ppm, ppm, 1))

    flags = raw.FPDF_ANNOT | raw.FPDF_REVERSE_BYTE_ORDER | raw.FPDF_RENDER_LIMITEDIMAGECACHE
    stride = width * 3
    rows = min(1024, _BITMAP_BYTES // stride - 2 * _OVERLAP)
    buffer_height = min(height, rows + 2 * _OVERLAP)
    compressor = zlib.compressobj()
    bitmap = pdfium.PdfBitmap.new_native(width, buffer_height, raw.FPDFBitmap_BGR, rev_byteorder=True)
    with closing(bitmap), memoryview(bitmap.buffer).cast("B") as pixels:
        for top in range(0, height, rows):
            end = min(top + rows, height)
            # Use an identical full-page transform for every strip. Render past
            # both seams and discard the overlap to avoid clipping antialiasing.
            y0 = max(0, top - _OVERLAP)
            bitmap.fill_rect(0, 0, width, buffer_height, (255, 255, 255, 255))
            raw.FPDF_RenderPageBitmap(bitmap, page, 0, -y0, width, height, 0, flags)
            for row in range(top - y0, end - y0):
                # PNG filter 0, with one continuous zlib stream across IDATs.
                data = compressor.compress(b"\0" + pixels[row * stride:(row + 1) * stride])
                if data:
                    _chunk(stream, b"IDAT", data)
    _chunk(stream, b"IDAT", compressor.flush())
    _chunk(stream, b"IEND", b"")


def _render_worker(sender, pdf_path, page_index, partial, width, height, dpi) -> None:
    try:
        with closing(_open_pdf(pdf_path)) as document:
            with closing(document[page_index]) as page, partial.open("xb") as stream:
                _write_png(page, stream, width, height, dpi)
    except Exception as exc:
        sender.send_bytes((str(exc)[:512] or type(exc).__name__).encode("utf-8", errors="replace"))
    else:
        sender.send_bytes(b"")


def render_tiled_png(
    pdf_path: Path,
    page_index: int,
    output: Path,
    width: int,
    height: int,
    dpi: int | None,
    cancel_event: threading.Event | None,
) -> None:
    """Publish only a closed PNG from a child that explicitly reported success."""
    _check_cancelled(cancel_event)
    if min(width, height) < 1 or max(width, height) > MAX_TILED_EDGE or width * height > MAX_TILED_PIXELS:
        raise ConversionError("分块渲染尺寸超出允许范围")
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    with receiver, sender, tempfile.TemporaryDirectory(dir=output.parent, prefix=".tile-") as temp:
        partial = Path(temp) / "page.png"
        worker = context.Process(
            target=_render_worker,
            args=(sender, pdf_path, page_index, partial, width, height, dpi),
            daemon=True,
        )
        worker.start()
        try:
            sender.close()
            while worker.is_alive():
                _check_cancelled(cancel_event)
                worker.join(0.05)
            _check_cancelled(cancel_event)
            if worker.exitcode != 0:
                raise ConversionError(f"第 {page_index + 1} 页分块渲染进程异常退出（代码 {worker.exitcode}）")
            try:
                error = receiver.recv_bytes(2048).decode("utf-8", errors="replace")
            except EOFError as exc:
                raise ConversionError("分块渲染进程没有返回结果") from exc
            if error:
                raise ConversionError(f"第 {page_index + 1} 页分块渲染失败：{error}")
            partial.rename(output)
        finally:
            if worker.is_alive():
                worker.terminate()
                worker.join()
            worker.close()
