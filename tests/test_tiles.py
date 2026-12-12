import io
import tempfile
import unittest
import warnings
from contextlib import closing
from pathlib import Path
from unittest import mock

import pypdfium2 as pdfium
from PIL import Image, ImageChops
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from pdf2pic.core import CancelledError, ConversionError, RenderOptions, inspect_pdf, render_pdf
from pdf2pic.tiles import _write_png, render_tiled_png
from tests.test_core import create_pdf


def _interrupted_worker(sender, pdf_path, page_index, partial, *args):
    partial.write_bytes(b"incomplete")
    raise SystemExit(13)


class TileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.pdf = self.root / "海报.pdf"
        self.out = self.root / "out"

    def test_raster_and_vector_crossing_strips_match_regular_render_in_both_orientations(self):
        writer = PdfWriter()
        for width, height, rotation in [(744, 2200, 0), (2200, 744, 90)]:
            page = writer.add_blank_page(width=width, height=height)
            # Inline gradient plus a diagonal line crossing both strip boundaries.
            content = DecodedStreamObject()
            content.set_data(
                f"q {width} 0 0 {height} 0 0 cm BI /W 8 /H 8 /CS /RGB /BPC 8 ID ".encode()
                + bytes(range(192)) + b" EI Q 0 0 1 RG 1.5 w 20 10 m 735 2190 l S"
            )
            page[NameObject("/Contents")] = writer._add_object(content)
            page.rotate(rotation)
        with self.pdf.open("wb") as stream:
            writer.write(stream)
        baseline = render_pdf(self.pdf, self.pdf, self.out, RenderOptions(dpi=72))
        actual = render_pdf(self.pdf, self.pdf, self.out, RenderOptions(dpi=72, tiled=True))
        self.assertEqual(actual.page_count, 2)
        images = list(actual.output_dir.glob("*.png"))
        self.assertEqual(len(images), 2)
        for png in images:
            with Image.open(png) as image, Image.open(baseline.output_dir / png.name) as regular:
                self.assertEqual(image.size, (744, 2200))
                self.assertAlmostEqual(image.info["dpi"][0], 72, delta=0.02)
                # PDFium's antialiasing can vary by one shade when clipped.
                with ImageChops.difference(image, regular) as delta:
                    self.assertLessEqual(max(high for low, high in delta.getextrema()), 1)

    def test_reuses_one_bounded_rgb_buffer(self):
        create_pdf(self.pdf, [(6000, 1600)])
        with closing(pdfium.PdfDocument(str(self.pdf))) as document, closing(document[0]) as page:
            with mock.patch.object(pdfium.PdfBitmap, "new_native", wraps=pdfium.PdfBitmap.new_native) as allocate:
                _write_png(page, io.BytesIO(), 6000, 1600, None)
        allocate.assert_called_once()
        width, rows, _ = allocate.call_args.args
        self.assertEqual(width, 6000)
        self.assertLessEqual(width * rows * 3, 12 * 1024 * 1024)

    def test_real_export_above_both_regular_limits(self):
        create_pdf(self.pdf, [(60_000, 500.5)])
        with self.assertRaises(ConversionError):
            inspect_pdf(self.pdf, RenderOptions(dpi=144))
        tiled = RenderOptions(dpi=144, tiled=True)
        self.assertEqual(inspect_pdf(self.pdf, tiled).estimated_pixels, 120_120_000)
        result = render_pdf(self.pdf, self.pdf, self.out, tiled)
        with warnings.catch_warnings():
            # Verify our own large PNG's CRCs without decoding the full bitmap.
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(next(result.output_dir.glob("*.png"))) as image:
                self.assertEqual(image.size, (120_000, 1001))
                image.verify()

    def test_tiled_mode_has_finite_limits_and_only_accepts_png(self):
        with self.assertRaisesRegex(ValueError, "PNG"):
            RenderOptions(tiled=True, output_format="jpeg")
        for page in [(12_501, 12_000), (60_001, 100)]:
            with self.subTest(page=page):
                create_pdf(self.pdf, [page])
                with self.assertRaisesRegex(ConversionError, "单页尺寸"):
                    inspect_pdf(self.pdf, RenderOptions(dpi=144, tiled=True))

    def test_cancel_after_child_starts_writing_removes_partial_png(self):
        create_pdf(self.pdf, [(12_500, 12_000)])
        cancel = mock.Mock()
        cancel.is_set.side_effect = lambda: any(self.out.rglob("page.png"))
        with self.assertRaises(CancelledError):
            render_pdf(self.pdf, self.pdf, self.out, RenderOptions(dpi=144, tiled=True), cancel_event=cancel)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_worker_exit_preserves_existing_result(self):
        create_pdf(self.pdf, [(144, 72)])
        old = render_pdf(self.pdf, self.pdf, self.out, RenderOptions(dpi=72))
        png = next(old.output_dir.glob("*.png"))
        original = png.read_bytes()
        with mock.patch("pdf2pic.tiles._render_worker", _interrupted_worker):
            with self.assertRaisesRegex(ConversionError, "进程异常退出.*13"):
                render_pdf(self.pdf, self.pdf, self.out, RenderOptions(tiled=True, conflict_policy="overwrite"))
        self.assertEqual(list(self.out.iterdir()), [old.output_dir])
        self.assertEqual(png.read_bytes(), original)

    def test_worker_reports_python_errors_to_the_parent(self):
        self.pdf.write_bytes(b"broken")
        with self.assertRaisesRegex(ConversionError, "分块渲染失败.*PDF"):
            render_tiled_png(self.pdf, 0, self.root / "out.png", 144, 72, 72, None)
        self.assertEqual(list(self.root.iterdir()), [self.pdf])
