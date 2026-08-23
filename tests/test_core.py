import csv
import io
import tempfile
import threading
import unittest
import hashlib
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image
from pypdf import PdfWriter

from pdf2pic.core import (
    ConversionResult,
    MediaFilter,
    PageSelection,
    RenderOptions,
    SkippedError,
    convert_document,
    discover_documents,
    extract_pptx_media,
    render_pdf,
    sanitize_windows_component,
    sanitize_windows_filename,
    unique_output_dir,
    validate_output_location,
)


def create_pdf(path: Path, pages: list[tuple[float, float]]) -> None:
    writer = PdfWriter()
    for width, height in pages:
        writer.add_blank_page(width=width, height=height)
    with path.open("wb") as stream:
        writer.write(stream)


def png_bytes(width: int = 16, height: int = 8) -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (width, height), "red").save(stream, format="PNG")
    return stream.getvalue()


class CoreTests(unittest.TestCase):
    def test_render_options_validation(self):
        with self.assertRaises(ValueError):
            RenderOptions(dpi=700)
        with self.assertRaises(ValueError):
            RenderOptions(jpeg_quality=0)
        with self.assertRaises(ValueError):
            RenderOptions(sizing_mode="width", target_pixels=50)

    def test_page_selection_modes_and_custom_normalization(self):
        self.assertEqual(PageSelection("all").resolve(5), [0, 1, 2, 3, 4])
        self.assertEqual(PageSelection("odd").resolve(5), [0, 2, 4])
        self.assertEqual(PageSelection("even").resolve(5), [1, 3])
        self.assertEqual(PageSelection("custom", "3,1-2,2").resolve(5), [0, 1, 2])
        with self.assertRaises(ValueError):
            PageSelection("custom", "4-2").resolve(5)
        with self.assertRaises(ValueError):
            PageSelection("custom", "6").resolve(5)

    def test_discover_documents_filters_temp_and_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("a.pdf", "B.DOCX", "~$draft.docx", "notes.txt"):
                (root / name).touch()
            self.assertEqual([path.name for path in discover_documents(root)], ["a.pdf", "B.DOCX"])

    def test_unique_output_dir_separates_same_stem(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "same.pdf"
            source.touch()
            output = root / "out"
            (output / "same").mkdir(parents=True)
            self.assertEqual(unique_output_dir(output, source).name, "same_pdf")

    def test_windows_component_sanitization(self):
        self.assertEqual(sanitize_windows_component("报告 脚本 ."), "报告 脚本")
        self.assertEqual(sanitize_windows_component("CON"), "_CON")
        self.assertEqual(sanitize_windows_component("com1.txt"), "_com1.txt")
        sanitized = sanitize_windows_component('项目<脚本>:"测试"?*')
        self.assertFalse(any(character in sanitized for character in '<>:"/\\|?*'))
        long_name = sanitize_windows_component("长" * 200, max_length=40)
        self.assertEqual(len(long_name), 40)
        self.assertRegex(long_name, r"_[0-9a-f]{8}$")
        self.assertEqual(sanitize_windows_filename("CON.png"), "_CON.png")

    def test_output_location_rejects_a_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "not-a-folder"
            target.write_text("x", encoding="utf-8")
            with self.assertRaisesRegex(Exception, "不是文件夹"):
                validate_output_location(target)

    def test_extract_pptx_classifies_maps_and_marks_duplicates(self):
        rels = """<?xml version="1.0" encoding="UTF-8"?>
        <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
          <Relationship Id="rId1" Type="x" Target="../media/image1.png"/>
          <Relationship Id="rId2" Type="x" Target="../media/clip.mp4"/>
        </Relationships>"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pptx = root / "slides.pptx"
            image_data = png_bytes()
            with zipfile.ZipFile(pptx, "w") as archive:
                archive.writestr("ppt/media/image1.png", image_data)
                archive.writestr("ppt/media/image2.png", image_data)
                archive.writestr("ppt/media/clip.mp4", b"video")
                archive.writestr("ppt/slides/_rels/slide1.xml.rels", rels)
                archive.writestr("ppt/slides/_rels/slide2.xml.rels", rels)
            result = extract_pptx_media(pptx, root / "out", MediaFilter(images=True, audio=False, video=True))
            self.assertEqual(result.count, 3)
            self.assertTrue((result.output_dir / "图片" / "image1.png").is_file())
            self.assertTrue((result.output_dir / "视频" / "clip.mp4").is_file())
            image_records = [record for record in result.records if record.media_type == "image"]
            self.assertEqual(image_records[0].slide_numbers, (1, 2))
            self.assertEqual(image_records[1].slide_numbers, ())
            self.assertEqual({record.duplicate_group for record in image_records}, {"DUP-001"})
            self.assertEqual((image_records[0].width, image_records[0].height), (16, 8))
            self.assertEqual(
                image_records[0].sha256,
                hashlib.sha256((result.output_dir / image_records[0].extracted_path).read_bytes()).hexdigest(),
            )
            self.assertTrue(result.manifest_path.read_bytes().startswith(b"\xef\xbb\xbf"))
            with result.manifest_path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["源PPTX"], "slides.pptx")

    def test_render_pdf_to_png_and_conflict_policies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / "sample.pdf"
            create_pdf(pdf, [(200, 100)])
            result = render_pdf(pdf, pdf, root / "output", RenderOptions(dpi=150))
            self.assertEqual((result.page_count, result.source_page_count), (1, 1))
            image = result.output_dir / "sample_page_0001.png"
            self.assertTrue(image.is_file())
            with Image.open(image) as output:
                self.assertEqual(output.size, (417, 208))
            second = render_pdf(pdf, pdf, root / "output", RenderOptions(dpi=150))
            self.assertEqual(second.output_dir.name, "sample_2")
            with self.assertRaises(SkippedError):
                render_pdf(
                    pdf,
                    pdf,
                    root / "output",
                    RenderOptions(dpi=150, conflict_policy="skip"),
                )
            overwritten = render_pdf(
                pdf,
                pdf,
                root / "output",
                RenderOptions(dpi=150, conflict_policy="overwrite"),
            )
            self.assertEqual(overwritten.output_dir.name, "sample")

    def test_render_source_with_space_or_dot_before_extension(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spaced = root / "影片执行脚本 .pdf"
            dotted = root / "项目脚本..pdf"
            create_pdf(spaced, [(100, 100)])
            create_pdf(dotted, [(100, 100)])
            spaced_result = render_pdf(
                spaced,
                spaced,
                root / "output",
                RenderOptions(dpi=72),
            )
            dotted_result = render_pdf(
                dotted,
                dotted,
                root / "output",
                RenderOptions(dpi=72),
            )
            self.assertEqual(spaced_result.output_dir.name, "影片执行脚本")
            self.assertEqual(dotted_result.output_dir.name, "项目脚本")
            self.assertTrue(
                (spaced_result.output_dir / ".pdf2pic-source").is_file()
            )
            self.assertTrue(
                (dotted_result.output_dir / ".pdf2pic-source").is_file()
            )

    def test_sanitized_output_names_still_avoid_collisions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plain = root / "report.pdf"
            spaced = root / "report .pdf"
            create_pdf(plain, [(100, 100)])
            create_pdf(spaced, [(100, 100)])
            first = render_pdf(
                plain,
                plain,
                root / "output",
                RenderOptions(dpi=72),
            )
            second = render_pdf(
                spaced,
                spaced,
                root / "output",
                RenderOptions(dpi=72),
            )
            self.assertEqual(first.output_dir.name, "report")
            self.assertNotEqual(first.output_dir, second.output_dir)
            self.assertTrue(second.output_dir.is_dir())

    def test_office_conversion_uses_a_short_temporary_pdf_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / ("很长的文档名称 " * 10 + ".docx")
            source.touch()
            expected = ConversionResult(
                source=source.resolve(),
                output_dir=root / "output",
                page_count=1,
                backend="pdfium",
                source_page_count=1,
            )
            with mock.patch(
                "pdf2pic.core.convert_to_pdf",
                return_value="office",
            ) as convert_mock, mock.patch(
                "pdf2pic.core.render_pdf",
                return_value=expected,
            ):
                convert_document(
                    source,
                    root / "output",
                    RenderOptions(dpi=72),
                    "office",
                )
            temporary_pdf = convert_mock.call_args.args[1]
            self.assertEqual(temporary_pdf.name, "document.pdf")

    def test_render_pdf_by_target_width_keeps_ratio(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / "wide.pdf"
            create_pdf(pdf, [(200, 100)])
            options = RenderOptions(sizing_mode="width", target_pixels=1920)
            result = render_pdf(pdf, pdf, root / "output", options)
            image = next(result.output_dir.glob("*.png"))
            with Image.open(image) as output:
                self.assertEqual(output.size, (1920, 960))

    def test_render_pdf_by_target_height_and_jpeg(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / "portrait.pdf"
            create_pdf(pdf, [(100, 200)])
            options = RenderOptions(
                sizing_mode="height",
                target_pixels=1200,
                output_format="jpeg",
                jpeg_quality=75,
            )
            result = render_pdf(pdf, pdf, root / "output", options)
            image = next(result.output_dir.glob("*.jpg"))
            with Image.open(image) as output:
                self.assertEqual((output.size, output.format), ((600, 1200), "JPEG"))

    def test_render_mixed_sizes_and_rotated_page(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / "混合 页面.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=100, height=200)
            rotated = writer.add_blank_page(width=100, height=200)
            rotated.rotate(90)
            with pdf.open("wb") as stream:
                writer.write(stream)
            result = render_pdf(
                pdf,
                pdf,
                root / "输出 目录",
                RenderOptions(sizing_mode="width", target_pixels=1000),
            )
            images = sorted(result.output_dir.glob("*.png"))
            with Image.open(images[0]) as portrait, Image.open(images[1]) as landscape:
                self.assertEqual(portrait.size, (1000, 2000))
                self.assertEqual(landscape.size, (1000, 500))

    def test_cancelled_render_removes_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / "cancel.pdf"
            create_pdf(pdf, [(100, 100), (100, 100)])
            cancelled = threading.Event()
            cancelled.set()
            with self.assertRaisesRegex(Exception, "取消"):
                render_pdf(pdf, pdf, root / "output", RenderOptions(), cancel_event=cancelled)
            self.assertFalse((root / "output" / "cancel").exists())

    def test_render_selected_pages_uses_source_page_numbers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / "pages.pdf"
            create_pdf(pdf, [(100, 100)] * 4)
            options = RenderOptions(page_selection=PageSelection("custom", "2,4"))
            result = render_pdf(pdf, pdf, root / "output", options)
            self.assertEqual(result.page_count, 2)
            self.assertEqual(
                sorted(path.name for path in result.output_dir.glob("*.png")),
                ["pages_page_0002.png", "pages_page_0004.png"],
            )


if __name__ == "__main__":
    unittest.main()
