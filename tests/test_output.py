import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from pdf2pic.core import (
    CancelledError,
    ConversionError,
    PageSelection,
    RenderOptions,
    SkippedError,
    _desired_size,
    inspect_pdf,
    render_pdf,
    staged_output,
)
from tests.test_core import create_pdf


class OutputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.output = self.root / "out"
        self.pdf = self.root / "report.pdf"
        create_pdf(self.pdf, [(72, 72)])

    def render(self, **options):
        return render_pdf(self.pdf, self.pdf, self.output, RenderOptions(**options))

    def test_even_pages_do_not_replace_previous_result_with_empty_folder(self):
        previous = self.render(dpi=72).output_dir
        options = RenderOptions(page_selection=PageSelection("even"), conflict_policy="overwrite")
        with self.assertRaisesRegex(ConversionError, "偶数页"):
            inspect_pdf(self.pdf, options)
        with self.assertRaisesRegex(ConversionError, "偶数页"):
            render_pdf(self.pdf, self.pdf, self.output, options)
        self.assertTrue((previous / "report_page_0001.png").is_file())

    def test_cancellation_after_last_page_keeps_old_result(self):
        previous = self.render(dpi=72).output_dir
        cancelled = threading.Event()
        with self.assertRaises(CancelledError):
            render_pdf(
                self.pdf,
                self.pdf,
                self.output,
                RenderOptions(conflict_policy="overwrite", output_format="jpeg"),
                progress=lambda *_: cancelled.set(),
                cancel_event=cancelled,
            )
        self.assertEqual(list(self.output.iterdir()), [previous])
        self.assertTrue((previous / "report_page_0001.png").is_file())
        self.assertFalse(list(previous.glob("*.jpg")))

    def test_partial_save_failure_cleans_up_staging_only(self):
        previous = self.render(dpi=72).output_dir
        original = (previous / "report_page_0001.png").read_bytes()

        def partial_save(_image, filename, **kwargs):
            filename.write_bytes(b"partial")
            raise OSError("disk full")

        with mock.patch.object(Image.Image, "save", partial_save):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.render(conflict_policy="overwrite")
        self.assertEqual(list(self.output.iterdir()), [previous])
        self.assertEqual((previous / "report_page_0001.png").read_bytes(), original)

    def test_failed_publish_restores_previous_directory(self):
        previous = self.render(dpi=72).output_dir
        rename = Path.rename

        def fail_publish(path, target):
            if target == previous and path.suffix != ".bak":
                raise PermissionError("locked")
            return rename(path, target)

        with mock.patch.object(Path, "rename", fail_publish):
            with self.assertRaisesRegex(PermissionError, "locked"):
                self.render(conflict_policy="overwrite", output_format="jpeg")
        self.assertEqual(list(self.output.iterdir()), [previous])
        self.assertTrue((previous / "report_page_0001.png").is_file())

    def test_skip_and_overwrite_find_result_after_sanitized_name_collisions(self):
        first = self.render(dpi=72).output_dir
        for filename in ("report .pdf", "report..pdf"):
            self.pdf = self.root / filename
            create_pdf(self.pdf, [(72, 72)])
            second = self.render(dpi=72).output_dir
            self.assertNotEqual(first, second)
            with self.assertRaises(SkippedError):
                self.render(conflict_policy="skip")
            replacement = self.render(conflict_policy="overwrite", output_format="jpeg")
            self.assertEqual(replacement.output_dir, second)
            self.assertFalse(list(second.glob("*.png")))
            self.assertTrue((first / "report_page_0001.png").is_file())
        self.assertEqual(len(list(self.output.iterdir())), 3)

    def test_foreign_media_folder_is_preserved_and_new_result_is_reusable(self):
        foreign = self.output / "report_原始媒体"
        foreign.mkdir(parents=True)
        personal = foreign / "notes.txt"
        personal.write_text("keep")
        (foreign / ".pdf2pic-source").write_bytes(b"\xff")
        source = self.pdf.with_suffix(".pptx")
        with staged_output(self.output, source, "overwrite", media=True) as (staging, final):
            self.assertNotEqual(final, foreign)
            (staging / "example").write_bytes(b"file")
        with staged_output(self.output, source, "overwrite", media=True) as (staging, target):
            self.assertEqual(target, final)
            (staging / "example").write_bytes(b"replacement")
        self.assertEqual((final / "example").read_bytes(), b"replacement")
        self.assertEqual(personal.read_text(), "keep")

    def test_overwrite_protects_modified_outputs_and_extra_files_or_directories(self):
        previous = self.render(dpi=72).output_dir
        extra = previous / "report_page_0002.png"
        extra.write_bytes(b"personal")
        second = self.render(dpi=72, conflict_policy="overwrite").output_dir
        self.assertNotEqual(previous, second)
        self.assertEqual(extra.read_bytes(), b"personal")
        (second / "archive").mkdir()
        third = self.render(dpi=72, conflict_policy="overwrite").output_dir
        self.assertNotEqual(second, third)
        self.assertTrue((second / "archive").is_dir())
        edited = third / "report_page_0001.png"
        edited.write_bytes(b"edited")
        fourth = self.render(dpi=72, conflict_policy="overwrite").output_dir
        self.assertNotEqual(third, fourth)
        self.assertEqual(edited.read_bytes(), b"edited")
        self.assertEqual(self.render(dpi=72, conflict_policy="overwrite").output_dir, fourth)

    def test_overwrite_protects_user_files_inside_a_media_category(self):
        source = self.pdf.with_suffix(".pptx")
        with staged_output(self.output, source, "overwrite", media=True) as (staging, previous):
            (staging / "图片").mkdir()
            (staging / "图片" / "image.png").write_bytes(b"image")
        extra = previous / "图片" / "my-notes.txt"
        extra.write_bytes(b"keep")
        with staged_output(self.output, source, "overwrite", media=True) as (staging, target):
            self.assertNotEqual(target, previous)
            (staging / "example").write_bytes(b"replacement")
        self.assertEqual(extra.read_bytes(), b"keep")

    def test_overwrite_protects_hard_links_even_when_metadata_is_unchanged(self):
        previous = self.render(dpi=72).output_dir
        image = previous / "report_page_0001.png"
        link = self.root / "shared.png"
        try:
            link.hardlink_to(image)
        except OSError:
            self.skipTest("File system does not support hard links")
        result = self.render(dpi=72, conflict_policy="overwrite")
        self.assertNotEqual(result.output_dir, previous)
        self.assertTrue(link.samefile(image))

    def test_legacy_source_marker_supports_skip_but_does_not_authorize_removal(self):
        previous = self.output / self.pdf.stem
        previous.mkdir(parents=True)
        (previous / ".pdf2pic-source").write_text(str(self.pdf), encoding="utf-8")
        with self.assertRaises(SkippedError):
            self.render(conflict_policy="skip")
        self.assertNotEqual(self.render(conflict_policy="overwrite").output_dir, previous)
        self.assertTrue(previous.is_dir())

    def test_new_files_added_during_render_abort_replacement(self):
        previous = self.render(dpi=72).output_dir
        extra = previous / "notes.txt"
        with self.assertRaisesRegex(ConversionError, "已中止覆盖"):
            render_pdf(
                self.pdf,
                self.pdf,
                self.output,
                RenderOptions(conflict_policy="overwrite"),
                progress=lambda *_: extra.write_bytes(b"keep"),
            )
        self.assertEqual(extra.read_bytes(), b"keep")
        self.assertEqual(list(self.output.iterdir()), [previous])

    def test_inspection_observes_cancellation_between_pages(self):
        cancelled = threading.Event()
        document = mock.MagicMock()
        document.__len__.return_value = 3

        def first_page(index):
            cancelled.set()
            return 72, 72

        document.get_page_size.side_effect = first_page
        with mock.patch("pdf2pic.core._open_pdf", return_value=document):
            with self.assertRaises(CancelledError):
                inspect_pdf(self.pdf, RenderOptions(), cancel_event=cancelled)
        document.get_page_size.assert_called_once_with(0)
        document.close.assert_called_once()

    def test_size_limits_are_checked_before_bitmap_allocation(self):
        for page, target in [((72, 72), 30_000), ((10, 700), 1_000)]:
            with self.subTest(page=page):
                create_pdf(self.pdf, [page])
                options = RenderOptions(sizing_mode="width", target_pixels=target)
                with self.assertRaisesRegex(ConversionError, "单页尺寸"):
                    inspect_pdf(self.pdf, options)
                with mock.patch("pypdfium2.PdfPage.render") as render:
                    with self.assertRaisesRegex(ConversionError, "单页尺寸"):
                        render_pdf(self.pdf, self.pdf, self.output, options)
                    render.assert_not_called()
                self.assertEqual(list(self.output.iterdir()), [])

    def test_print_dpi_is_saved_for_both_formats(self):
        for output_format, extension in [("png", "png"), ("jpeg", "jpg")]:
            result = self.render(dpi=300, output_format=output_format)
            with Image.open(result.output_dir / f"report_page_0001.{extension}") as image:
                self.assertEqual(image.size, (300, 300))
                for value in image.info["dpi"]:
                    self.assertAlmostEqual(value, 300, delta=0.02)

    def test_pdfium_renders_a4_directly_at_the_requested_size(self):
        create_pdf(self.pdf, [(595.276, 841.89)])
        with mock.patch.object(Image.Image, "resize", side_effect=AssertionError("redundant resize")):
            result = self.render(dpi=300)
        with Image.open(result.output_dir / "report_page_0001.png") as image:
            self.assertEqual(image.size, (2480, 3508))

    def test_extreme_aspect_ratios_preserve_the_original_render_scale(self):
        options = RenderOptions(dpi=72)
        self.assertEqual(_desired_size(1.4, 7000, options), (1, 7000, 1.0))
        self.assertEqual(_desired_size(7000, 1.4, options), (7000, 1, 1.0))
