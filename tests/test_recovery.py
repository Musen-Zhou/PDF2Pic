import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from queue import Queue
from threading import Event
from unittest import mock

from PIL import Image

from pdf2pic.core import (
    CancelledError,
    ConversionError,
    MediaFilter,
    PageSelection,
    RenderOptions,
    convert_document,
)
from pdf2pic.jobs import JobItem, JobRequest, run_batch
from pdf2pic.recovery import Recovery, discard_recovery, load_recovery, recovery_compatible
from pdf2pic.settings import app_data_dir
from tests.test_core import create_pdf, png_bytes


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = mock.patch.dict(os.environ, APPDATA=str(self.root / "profile"))
        env.start()
        self.addCleanup(env.stop)
        self.pdf = self.root / "文件.pdf"
        self.out = self.root / "out"
        create_pdf(self.pdf, [(72, 72)] * 4)
        self.options = RenderOptions(dpi=72)
        self.request = JobRequest(
            "conversion", (JobItem("item", self.pdf),), self.out, self.options, resume=True,
        )

    def interrupt(self, count=2, source=None, options=None, resume=True):
        cancel = Event()

        def progress(_name, current, _total):
            if current == count:
                cancel.set()

        with self.assertRaises(CancelledError):
            convert_document(source or self.pdf, self.out, options or self.options, progress=progress,
                             cancel_event=cancel, resume=resume)

    def test_disabled_never_creates_recovery_data(self):
        self.interrupt(resume=False)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertIsNone(load_recovery("conversion"))
        self.assertFalse(app_data_dir().exists())

    def test_retry_subset_keeps_the_other_pending_items_under_exclusive_lock(self):
        extra = JobItem("more", self.root / "待处理.ppt")
        request = replace(self.request, items=self.request.items + (extra,))
        writer = Recovery(request)
        try:
            with self.assertRaises(ConversionError):
                Recovery(request)
            with self.assertRaises(ConversionError):
                discard_recovery("conversion")
        finally:
            writer.close()
        with self.assertRaises(ConversionError):
            Recovery(replace(self.request, options=RenderOptions(dpi=150)))
        retry = Recovery(self.request)
        try:
            retry.complete(self.pdf)
        finally:
            retry.close()
        saved = load_recovery("conversion")
        self.assertEqual([i.source for i in saved.items], [extra.source])
        self.assertEqual(saved.options, self.options)
        self.assertEqual(saved.output, self.out)
        discard_recovery("conversion")
        self.assertIsNone(load_recovery("conversion"))

    def test_media_successes_drop_out_while_failed_files_and_choices_survive(self):
        good = self.root / "good.pptx"
        with zipfile.ZipFile(good, "w") as archive:
            archive.writestr("ppt/media/sample.png", png_bytes())
        missing = self.root / "missing.pptx"
        request = JobRequest(
            "media", (JobItem("1", missing), JobItem("2", good)), self.out, overwrite=True,
            media_filter=MediaFilter(audio=False), contact_sheet=True, resume=True,
        )
        run_batch(request, Queue(), Event())
        self.assertTrue((self.out / "good_原始媒体" / "素材索引.html").is_file())
        saved = load_recovery("media")
        self.assertEqual([i.source for i in saved.items], [missing])
        self.assertTrue(recovery_compatible(saved, request))
        self.assertFalse(recovery_compatible(saved, replace(request, contact_sheet=False)))
        self.assertIsNone(load_recovery("conversion"))

    def test_discard_from_outdated_dialog_preserves_new_entries(self):
        Recovery(self.request).close()
        old = load_recovery("conversion")
        extra = JobItem("extra", self.root / "extra.pdf")
        Recovery(replace(self.request, items=(extra,))).close()
        with self.assertRaisesRegex(ConversionError, "记录已变化"):
            discard_recovery("conversion", old)
        self.assertIn(extra.source, [i.source for i in load_recovery("conversion").items])

    def test_corrupt_record_is_not_loaded(self):
        Recovery(self.request).close()
        path = app_data_dir() / "recovery-conversion.json"
        valid = json.loads(path.read_text(encoding="utf-8"))
        for changes in ({"sources": ["../file.pdf"]}, {"kind": "media"}, {"sources": [""]},
                        {"overwrite": 1}, {"options": {"dpi": 300}}):
            path.write_text(json.dumps({**valid, **changes}), encoding="utf-8")
            self.assertIsNone(load_recovery("conversion"))
        path.write_text("{broken", encoding="utf-8")
        self.assertIsNone(load_recovery("conversion"))

    def test_inactive_controls_and_preset_labels_do_not_invalidate_a_checkpoint(self):
        self.interrupt()
        equivalent = replace(self.options, preset="print", jpeg_quality=22, target_pixels=800,
                             page_selection=PageSelection("all", "1-2"))
        self.assertTrue(recovery_compatible(self.request, replace(self.request, options=equivalent)))
        result = convert_document(self.pdf, self.out, equivalent, resume=True)
        self.assertEqual(result.reused_pages, 2)
        self.assertEqual(len(list(result.output_dir.glob("*.png"))), 4)
        self.assertEqual(list(self.out.iterdir()), [result.output_dir])

    def test_missing_or_edited_page_is_regenerated_and_personal_files_survive(self):
        self.interrupt(3)
        folder = next(self.out.glob(".pdf2pic-resume-*"))
        first, second, _ = sorted(folder.glob("*.page"))
        first.unlink()
        second.write_bytes(b"user edit")
        note = folder / "personal.txt"
        note.write_text("keep")
        result = convert_document(self.pdf, self.out, self.options, resume=True)
        self.assertEqual(result.reused_pages, 1)
        for image in result.output_dir.glob("*.png"):
            with Image.open(image) as output:
                self.assertEqual(output.size, (72, 72))
        Recovery(self.request).close()
        discard_recovery("conversion")
        self.assertEqual(second.read_bytes(), b"user edit")
        self.assertEqual(note.read_text(), "keep")

    def test_source_bytes_are_checked_even_for_unchanged_size_and_mtime(self):
        self.interrupt()
        original = self.pdf.stat()
        create_pdf(self.pdf, [(73, 72)] * 4)
        os.utime(self.pdf, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.assertEqual(original.st_size, self.pdf.stat().st_size)
        result = convert_document(self.pdf, self.out, self.options, resume=True)
        self.assertEqual(result.reused_pages, 0)
        with Image.open(next(result.output_dir.glob("*.png"))) as output:
            self.assertEqual(output.size, (73, 72))

    def test_changed_parameters_do_not_mix_images_or_replace_previous_output_on_cancel(self):
        old = convert_document(self.pdf, self.out, self.options)
        overwrite = replace(self.options, conflict_policy="overwrite")
        self.interrupt(options=overwrite)
        self.assertEqual(len(list(old.output_dir.glob("*.png"))), 4)
        changed = replace(overwrite, output_format="jpeg", naming="number", page_selection=PageSelection("odd"))
        result = convert_document(self.pdf, self.out, changed, resume=True)
        self.assertEqual(result.output_dir, old.output_dir)
        self.assertEqual(result.reused_pages, 0)
        self.assertEqual(sorted(f.name for f in result.output_dir.glob("*.jpg")), ["0001.jpg", "0003.jpg"])

    def test_office_resume_validates_original_source_and_reexports_pdf(self):
        source = self.root / "file.docx"
        source.write_bytes(b"doc")

        def export(_source, target, *args):
            create_pdf(target, [(72, 72)] * 4)
            return "office"

        with mock.patch("pdf2pic.core.convert_to_pdf", side_effect=export) as convert:
            self.interrupt(source=source)
            result = convert_document(source, self.out, self.options, resume=True)
        self.assertEqual(convert.call_count, 2)
        self.assertEqual((result.backend, result.reused_pages), ("office", 2))

    def test_discard_removes_verified_pages_only(self):
        Recovery(self.request).close()
        self.interrupt()
        folder = next(self.out.glob(".pdf2pic-resume-*"))
        first, second = folder.glob("*.page")
        first.write_bytes(b"edited")
        discard_recovery("conversion")
        self.assertFalse(second.exists())
        self.assertEqual(first.read_bytes(), b"edited")
        self.assertIsNone(load_recovery("conversion"))

    def test_renamed_checkpoint_never_substitutes_for_another_page(self):
        self.interrupt(1)
        folder = next(self.out.glob(".pdf2pic-resume-*"))
        cached = next(folder.glob("*.page"))
        renamed = cached.with_name("2" + cached.name[1:])
        cached.rename(renamed)
        result = convert_document(self.pdf, self.out, self.options, resume=True)
        self.assertEqual(result.reused_pages, 0)
        self.assertTrue(renamed.exists())

    def test_edit_during_render_aborts_commit_without_removing_user_changes(self):
        def edit(_name, current, _total):
            if current == 1:
                cached = next(self.out.glob(".pdf2pic-resume-*/*.page"))
                cached.write_bytes(b"user edit")

        with self.assertRaisesRegex(ConversionError, "断点文件已变化"):
            convert_document(self.pdf, self.out, self.options, progress=edit, resume=True)
        self.assertEqual(next(self.out.glob(".pdf2pic-resume-*/0.*.page")).read_bytes(), b"user edit")
        self.assertFalse((self.out / self.pdf.stem).exists())

    def test_other_process_cannot_consume_an_active_checkpoint(self):
        code = """
import sys
from pathlib import Path
from pdf2pic.core import convert_document, ConversionError, RenderOptions
try:
    convert_document(Path(sys.argv[1]), Path(sys.argv[2]), RenderOptions(dpi=72), resume=True)
except ConversionError as exc:
    print(str(exc))
    sys.exit(15)
"""

        def probe(_name, current, _total):
            if current == 1:
                process = subprocess.run(
                    [sys.executable, "-B", "-c", code, str(self.pdf), str(self.out)],
                    cwd=Path(__file__).resolve().parents[1], timeout=20, capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.assertEqual(process.returncode, 15, process.stderr)

        result = convert_document(self.pdf, self.out, self.options, progress=probe, resume=True)
        self.assertEqual(len(list(result.output_dir.glob("*.png"))), 4)

    def test_writer_crash_preserves_completed_pages_and_releases_locks(self):
        code = """
import os, sys
from pathlib import Path
from pdf2pic.core import convert_document, RenderOptions
from pdf2pic.jobs import JobItem, JobRequest
from pdf2pic.recovery import Recovery
source, output = map(Path, sys.argv[1:])
options = RenderOptions(dpi=72)
writer = Recovery(JobRequest("conversion", (JobItem("1", source),), output, options, resume=True))
convert_document(source, output, options, progress=lambda *args: os._exit(12), resume=True)
"""
        process = subprocess.run(
            [sys.executable, "-B", "-c", code, str(self.pdf), str(self.out)],
            cwd=Path(__file__).resolve().parents[1], timeout=20, capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(process.returncode, 12, process.stderr)
        saved = load_recovery("conversion")
        events = Queue()
        run_batch(saved, events, Event())
        received = list(events.queue)
        self.assertEqual(received[-1], ("done", (1, 0, 0, False)))
        self.assertTrue(any(event == "log" and "沿用 1 页" in data for event, data in received))
        self.assertIsNone(load_recovery("conversion"))


if __name__ == "__main__":
    unittest.main()
