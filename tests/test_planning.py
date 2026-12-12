import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from queue import Queue
from threading import Event
from unittest.mock import patch

from pdf2pic.core import CancelledError, PageSelection, RenderOptions, page_filename
from pdf2pic.jobs import JobItem, JobRequest, run_batch
from pdf2pic.planning import build_plan, plan_worker
from tests.test_core import create_pdf, png_bytes


class PlanningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "画册.pdf"
        create_pdf(self.source, [(80, 60)] * 3)
        self.request = JobRequest("conversion", (JobItem("a", self.source),), self.root / "统一输出")

    def execute(self, request, rows, expected=(1, 0, 0, False)):
        events = Queue()
        run_batch(request, events, Event(), plan=rows)
        messages = list(events.queue)
        self.assertEqual(messages[-1], ("done", expected), messages)
        return messages

    def test_plan_reserves_names_without_writing_and_matches_selected_pages(self):
        other = self.root / "other" / self.source.name
        other.parent.mkdir()
        other.write_bytes(self.source.read_bytes())
        options = RenderOptions(dpi=72, output_format="jpeg", page_selection=PageSelection("custom", "3,1"),
                                naming="leading")
        request = replace(self.request, items=self.request.items + (JobItem("b", other),), options=options)
        rows = build_plan(request, Event())
        self.assertFalse(request.output.exists())
        self.assertEqual([r.action for r in rows], ["新建", "另建"])
        self.assertNotEqual(rows[0].directory, rows[1].directory)
        self.assertEqual(rows[0].count, 2)
        self.assertGreater(rows[1].size, 0)
        with patch("pdf2pic.jobs.inspect_pdf", side_effect=AssertionError("重复解析")):
            self.execute(request, rows, (2, 0, 0, False))
        for row in rows:
            names = sorted(file.name for file in row.directory.glob("*.jpg"))
            self.assertEqual(names, ["0001_画册.jpg", "0003_画册.jpg"])
            self.assertTrue(all(name in row.example for name in names))

    def test_skip_overwrite_and_modified_results(self):
        rows = build_plan(self.request, Event())
        self.execute(self.request, rows)
        skip = replace(self.request, options=RenderOptions(conflict_policy="skip"))
        with patch("pdf2pic.planning.inspect_pdf", side_effect=AssertionError("不应读取已跳过的 PDF")):
            skipped = build_plan(skip, Event())
        self.assertEqual(skipped[0].action, "跳过")
        self.execute(skip, skipped, (0, 0, 1, False))
        overwrite = replace(self.request, options=RenderOptions(conflict_policy="overwrite"))
        planned = build_plan(overwrite, Event())
        self.assertEqual(planned[0].action, "覆盖")
        added = planned[0].directory / "用户文件.txt"
        added.write_text("keep")
        events = self.execute(overwrite, planned, (0, 1, 0, False))
        self.assertIn("重新查看输出计划", str(events))
        self.assertEqual(added.read_text(), "keep")
        self.assertEqual(build_plan(overwrite, Event())[0].action, "另建")

    def test_newly_occupied_destination_and_changed_source_prevent_export(self):
        rows = build_plan(self.request, Event())
        rows[0].directory.mkdir(parents=True)
        events = self.execute(self.request, rows, (0, 1, 0, False))
        self.assertIn("输出目录在预览后已变化", str(events))
        rows = build_plan(self.request, Event())
        create_pdf(self.source, [(100, 200)])
        events = self.execute(self.request, rows, (0, 1, 0, False))
        self.assertIn("源文件在预览后已变化", str(events))
        self.assertFalse(any(self.request.output.rglob("*.png")))

    def test_office_is_deferred_and_bad_input_does_not_block_good_rows(self):
        doc = self.root / "手册.docx"
        doc.touch()
        invalid = self.root / "损坏.pdf"
        invalid.touch()
        request = replace(self.request, items=(JobItem("a", doc), JobItem("b", invalid), JobItem("c", self.source)),
                          options=RenderOptions(page_selection=PageSelection("even"), naming="number"))
        with patch("pdf2pic.core.convert_to_pdf") as export:
            office, bad, pdf = build_plan(request, Event())
            export.assert_not_called()
        self.assertIsNone(office.size)
        self.assertIsNone(office.count)
        self.assertEqual(office.example, "0002.png")
        self.assertEqual(bad.action, "错误")
        self.assertEqual(pdf.count, 1)
        self.assertEqual(page_filename(doc, 3, 12345, request.options), "00004.png")
        self.assertFalse(request.output.exists())

    def test_media_estimate_and_real_sheet(self):
        slides = self.root / "素材.pptx"
        data = png_bytes()
        with zipfile.ZipFile(slides, "w") as archive:
            archive.writestr("ppt/media/sample.png", data)
        request = JobRequest("media", (JobItem("a", slides),), self.request.output, contact_sheet=True)
        rows = build_plan(request, Event())
        self.assertEqual((rows[0].count, rows[0].size), (1, len(data)))
        self.assertFalse(request.output.exists())
        events = self.execute(request, rows)
        self.assertIn(("status", "正在生成素材索引…"), events)
        for name in ("媒体清单.csv", "素材索引.html", rows[0].example):
            self.assertTrue((rows[0].directory / name).is_file(), name)

    def test_cancel_finishes_once_without_writing(self):
        stop = Event()
        stop.set()
        events = Queue()
        with self.assertRaises(CancelledError):
            build_plan(self.request, stop)
        plan_worker(self.request, events, stop)
        self.assertEqual(list(events.queue), [("plan_done", (self.request, (), ""))])
        self.assertFalse(self.request.output.exists())
