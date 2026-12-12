import tempfile
import unittest
import zipfile
from pathlib import Path
from queue import Queue
from threading import Event, Thread
from unittest import mock

from pdf2pic.core import (
    CancelledError,
    ConversionResult,
    MediaExtractionResult,
    PdfInspection,
    RenderOptions,
)
from pdf2pic.jobs import JobItem, JobRequest, run_batch
from tests.test_core import create_pdf


class JobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.events = Queue()
        self.cancel = Event()

    def item(self, name):
        source = self.root / name
        source.parent.mkdir(parents=True, exist_ok=True)
        if source.suffix == ".pptx":
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("ppt/media/photo.png", b"x" * 50)
        else:
            source.touch()
        return JobItem(name, source)

    def collect(self, request, on_confirm=None):
        thread = Thread(target=run_batch, args=(request, self.events, self.cancel))
        thread.start()
        received = []
        try:
            while True:
                event, data = self.events.get(timeout=5)
                received.append((event, data))
                if event == "confirm":
                    self.assertIsNotNone(on_confirm, data.message)
                    on_confirm(data)
                if event == "done":
                    break
        finally:
            self.cancel.set()
            thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertTrue(self.events.empty())
        return received

    def test_preflight_failures_and_existing_output_count_in_same_summary(self):
        bad, good, existing = (self.item(name) for name in ("坏.pdf", "好.pdf", "已有.pdf"))
        for item in (good, existing):
            create_pdf(item.source, [(72, 72)])
        destination = self.root / existing.source.stem
        destination.mkdir()
        (destination / ".pdf2pic-source").write_text(str(existing.source.resolve()), encoding="utf-8")
        request = JobRequest(
            "conversion", (bad, good, existing), options=RenderOptions(dpi=72, conflict_policy="skip")
        )
        received = self.collect(request)
        self.assertEqual(received[-1], ("done", (1, 1, 1, False)))
        self.assertIn(("page", ("conversion", good.iid, 1, 1, 1, 1)), received)
        self.assertTrue(any(event == "log" and bad.iid in data for event, data in received))
        self.assertTrue((self.root / "好" / "好_page_0001.png").exists())

    def test_existing_office_result_can_be_opened_without_starting_office(self):
        item = self.item("proposal.docx")
        existing = self.root / "proposal"
        existing.mkdir()
        (existing / ".pdf2pic-source").write_text(str(item.source.resolve()), encoding="utf-8")
        with mock.patch("pdf2pic.jobs.convert_document") as convert:
            events = self.collect(JobRequest("conversion", (item,), options=RenderOptions(conflict_policy="skip")))
        convert.assert_not_called()
        task = next(data[2] for kind, data in events if kind == "task")
        self.assertEqual(task["result_path"], existing)
        self.assertEqual(events[-1], ("done", (0, 0, 1, False)))

    def test_media_direct_export_checks_free_space_before_writing(self):
        request = JobRequest("media", (self.item("a/1.pptx"), self.item("b/2.pptx")))
        with mock.patch("pdf2pic.jobs.shutil.disk_usage", return_value=mock.Mock(free=100)), \
                mock.patch("pdf2pic.jobs.extract_pptx_media") as extract:
            received = self.collect(request, lambda prompt: prompt.answer(False))
        extract.assert_not_called()
        self.assertEqual(received[-1], ("done", (0, 0, 0, True)))

    def test_unexpected_media_error_does_not_block_the_next_file(self):
        first, second = self.item("1.pptx"), self.item("2.pptx")
        request = JobRequest("media", (first, second), overwrite=True)
        result = MediaExtractionResult(self.root, 1, (), self.root / "list.csv")
        with mock.patch("pdf2pic.jobs.extract_pptx_media", side_effect=[RuntimeError("bad entry"), result]) as extract:
            received = self.collect(request)
        self.assertEqual(received[-1], ("done", (1, 1, 0, False)))
        self.assertTrue(extract.call_args.kwargs["overwrite"])
        self.assertIs(extract.call_args.kwargs["cancel_event"], self.cancel)
        self.assertIn(("overall", 100), received)

    def test_cancel_during_media_processing_leaves_the_next_item_untouched(self):
        first, second = self.item("1.pptx"), self.item("2.pptx")
        with mock.patch("pdf2pic.jobs.extract_pptx_media", side_effect=CancelledError) as extract:
            received = self.collect(JobRequest("media", (first, second)))
        self.assertEqual(extract.call_count, 1)
        states = [(data[1], data[2]["status"]) for event, data in received if event == "task"]
        self.assertEqual(states, [(first.iid, "processing"), (first.iid, "cancelled")])
        self.assertEqual(received[-1], ("done", (0, 0, 0, True)))

    def test_cancel_preflight_never_calls_converter(self):
        items = self.item("a.pdf"), self.item("b.pdf")
        with mock.patch("pdf2pic.jobs.inspect_pdf", side_effect=CancelledError) as inspect, \
                mock.patch("pdf2pic.jobs.convert_document") as convert:
            received = self.collect(JobRequest("conversion", items))
        self.assertIs(inspect.call_args.kwargs["cancel_event"], self.cancel)
        convert.assert_not_called()
        self.assertEqual(received[-1], ("done", (0, 0, 0, True)))
        self.assertFalse(any(event == "task" and data[1] == items[1].iid for event, data in received))

    def test_cancel_between_files_keeps_finished_and_pending_states(self):
        first, second = self.item("a.docx"), self.item("b.docx")

        def finish_first(*args, **kwargs):
            self.cancel.set()
            return ConversionResult(first.source, self.root, 1, "office", 1)

        with mock.patch("pdf2pic.jobs.convert_document", side_effect=finish_first) as convert:
            received = self.collect(JobRequest("conversion", (first, second)))
        self.assertEqual(convert.call_count, 1)
        self.assertFalse(any(event == "task" and data[1] == second.iid for event, data in received))
        self.assertEqual(received[-1], ("done", (1, 0, 0, True)))

    def test_unexpected_preflight_abort_always_emits_done(self):
        request = JobRequest("conversion", (self.item("a.pdf"),))
        with mock.patch("pdf2pic.jobs._Batch.preflight", side_effect=RuntimeError("unexpected")):
            received = self.collect(request)
        self.assertTrue(any(event == "log" and "unexpected" in data for event, data in received))
        self.assertEqual(received[-1], ("done", (0, 1, 0, False)))

    def test_space_warning_combines_folders_on_same_disk_and_honors_decline(self):
        items = self.item("a/1.pdf"), self.item("b/2.pdf")
        prompts = []

        def respond(prompt):
            prompts.append(prompt.title)
            prompt.answer(len(prompts) == 1)

        with mock.patch("pdf2pic.jobs.inspect_pdf", return_value=PdfInspection(1, 1, 300_000_000, 50)), \
                mock.patch("pdf2pic.jobs.shutil.disk_usage", return_value=mock.Mock(free=100)), \
                mock.patch("pdf2pic.jobs.convert_document") as convert:
            received = self.collect(JobRequest("conversion", items), respond)
        self.assertEqual(prompts, ["磁盘空间可能不足", "任务规模较大"])
        convert.assert_not_called()
        self.assertEqual(received[-1], ("done", (0, 0, 0, True)))

    def test_confirmation_wait_can_be_cancelled_without_answer(self):
        request = JobRequest("conversion", (self.item("huge.pdf"),))
        with mock.patch("pdf2pic.jobs.inspect_pdf", return_value=PdfInspection(1, 1, 600_000_000, 100)), \
                mock.patch("pdf2pic.jobs.convert_document") as convert:
            received = self.collect(request, lambda prompt: self.cancel.set())
        convert.assert_not_called()
        self.assertEqual(received[-1], ("done", (0, 0, 0, True)))
        self.assertFalse(any(event == "task" and "status" in data[2] for event, data in received))

    def test_output_check_failure_only_affects_that_folder(self):
        first, second = self.item("a/1.docx"), self.item("b/2.docx")
        result = ConversionResult(second.source, self.root, 1, "office", 1)
        with mock.patch("pdf2pic.jobs.validate_output_location", side_effect=[OSError("readonly"), self.root]), \
                mock.patch("pdf2pic.jobs.convert_document", return_value=result) as convert:
            received = self.collect(JobRequest("conversion", (first, second)))
        self.assertEqual(convert.call_args.args[0], second.source)
        self.assertEqual(received[-1], ("done", (1, 1, 0, False)))


if __name__ == "__main__":
    unittest.main()
