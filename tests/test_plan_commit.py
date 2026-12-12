import os
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from queue import Queue
from threading import Event
from unittest.mock import patch

from PIL import Image

from pdf2pic.core import ConversionError, RenderOptions, extract_pptx_media, staged_output
from pdf2pic.jobs import JobItem, JobRequest, run_batch
from pdf2pic.planning import build_plan
from tests.test_core import create_pdf


class PlanCommitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.output = self.root / "out"
        self.doc = self.root / "same.docx"
        self.doc.write_bytes(b"word")
        self.request = JobRequest(
            "conversion", (JobItem("office", self.doc),), self.output,
            RenderOptions(dpi=72, conflict_policy="overwrite"),
        )

    def execute(self, request, rows, expected):
        events = Queue()
        run_batch(request, events, Event(), plan=rows)
        messages = list(events.queue)
        self.assertEqual(messages[-1], ("done", expected), messages)
        return str(messages)

    def test_failed_office_export_does_not_renumber_or_fail_a_later_pdf(self):
        pdf = self.doc.with_suffix(".pdf")
        create_pdf(pdf, [(72, 72)])
        request = replace(self.request, items=self.request.items + (JobItem("pdf", pdf),))
        rows = build_plan(request, Event())
        self.assertEqual([row.directory.name for row in rows], ["same", "same_pdf"])
        with patch("pdf2pic.core.convert_to_pdf", side_effect=ConversionError("Office 导出失败")):
            self.execute(request, rows, (1, 1, 0, False))
        self.assertFalse(rows[0].directory.exists())
        self.assertTrue((rows[1].directory / "same_page_0001.png").is_file())

    def test_preflight_can_skip_a_reserved_fallback_before_first_item_runs(self):
        pdf = self.doc.with_suffix(".pdf")
        create_pdf(pdf, [(72, 72)])
        existing = self.output / "same_pdf"
        existing.mkdir(parents=True)
        (existing / ".pdf2pic-source").write_text(str(pdf.resolve()), encoding="utf-8")
        request = replace(self.request, items=self.request.items + (JobItem("pdf", pdf),),
                          options=RenderOptions(conflict_policy="skip"))
        rows = build_plan(request, Event())
        self.assertEqual(rows[1].action, "跳过")
        with patch("pdf2pic.core.convert_to_pdf", side_effect=ConversionError("Office 导出失败")):
            self.execute(request, rows, (0, 1, 1, False))

    def test_office_export_cannot_turn_creation_into_overwrite(self):
        rows = build_plan(self.request, Event())
        self.assertEqual(rows[0].action, "新建")

        def export(source, pdf, *_):
            create_pdf(pdf, [(72, 72)])
            with staged_output(self.output, source, "new") as (staging, _):
                (staging / "concurrent.txt").write_bytes(b"keep")
            return "office"

        with patch("pdf2pic.core.convert_to_pdf", export):
            messages = self.execute(self.request, rows, (0, 1, 0, False))
        self.assertIn("输出目录在预览后已变化", messages)
        self.assertEqual((rows[0].directory / "concurrent.txt").read_bytes(), b"keep")

    def test_office_source_replaced_with_same_size_and_timestamp_is_detected(self):
        rows = build_plan(self.request, Event())

        def export(source, pdf, *_):
            create_pdf(pdf, [(72, 72)])
            replacement = self.root / "replacement.docx"
            replacement.write_bytes(b"edit")
            old = source.stat()
            os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
            replacement.replace(source)
            return "office"

        with patch("pdf2pic.core.convert_to_pdf", export):
            messages = self.execute(self.request, rows, (0, 1, 0, False))
        self.assertIn("源文件在预览后已变化", messages)
        self.assertFalse(rows[0].directory.exists())

    def test_source_rechecked_after_the_last_page_has_been_saved(self):
        rows = build_plan(self.request, Event())
        save = Image.Image.save

        def export(source, pdf, *_):
            create_pdf(pdf, [(72, 72)])
            return "office"

        def save_and_edit(image, filename, **kwargs):
            save(image, filename, **kwargs)
            self.doc.write_bytes(b"updated after export")

        with patch("pdf2pic.core.convert_to_pdf", export), patch.object(Image.Image, "save", save_and_edit):
            messages = self.execute(self.request, rows, (0, 1, 0, False))
        self.assertIn("源文件在预览后已变化", messages)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_concurrent_media_result_is_protected_even_with_a_valid_new_marker(self):
        slides = self.doc.with_suffix(".pptx")
        with zipfile.ZipFile(slides, "w") as archive:
            archive.writestr("ppt/media/movie.mp4", b"data")
        extract_pptx_media(slides, self.output)
        request = JobRequest("media", (JobItem("media", slides),), self.output, overwrite=True)
        rows = build_plan(request, Event())
        self.assertEqual(rows[0].action, "覆盖")

        def write_manifest(path, records):
            path.write_bytes(b"completed")
            with staged_output(self.output, slides, "overwrite", media=True) as (staging, _):
                (staging / "concurrent.txt").write_bytes(b"keep")

        with patch("pdf2pic.core._write_media_manifest", write_manifest):
            messages = self.execute(request, rows, (0, 1, 0, False))
        self.assertIn("输出目录在预览后已变化", messages)
        self.assertEqual((rows[0].directory / "concurrent.txt").read_bytes(), b"keep")
