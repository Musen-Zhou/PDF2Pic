import base64
import hashlib
import io
import re
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from PIL import Image

from pdf2pic.contact_sheet import CONTACT_SHEET_NAME, write_contact_sheet
from pdf2pic.core import CancelledError, ConversionError, MediaFilter, extract_pptx_media, inspect_media


class ContactSheetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "演示 & '样例'.pptx"
        stream = io.BytesIO()
        Image.new("RGBA", (800, 240), "#8caaff77").save(stream, "PNG")
        self.image = stream.getvalue()
        with zipfile.ZipFile(self.source, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("ppt/media/声音.mp3", b"sound")
            archive.writestr("ppt/media/封面 #1% &.png", self.image)
            archive.writestr("ppt/media/sub/copy.png", self.image)
            archive.writestr("ppt/media/片段.mp4", b"clip")
            archive.writestr("ppt/media/other/", b"")
            archive.writestr("ppt/slideMasters/ignored.png", self.image)
            archive.writestr(
                "ppt/slides/_rels/slide12.xml.rels",
                '<Relationships><Relationship Target="../media/封面%20%231%25%20%26.png"/></Relationships>',
            )

    def test_inspection_uses_actual_filter_paths_without_decompressing_or_writing(self):
        images = MediaFilter(audio=False, video=False)
        with mock.patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("Read entry body")):
            count, size, sample = inspect_media(self.source, images)
        self.assertEqual(list(self.root.iterdir()), [self.source])
        result = extract_pptx_media(self.source, media_filter=images)
        self.assertEqual((count, size, sample), (2, 2 * len(self.image), result.records[0].extracted_path))
        self.assertTrue(result.manifest_path.is_file())
        self.assertFalse((result.output_dir / CONTACT_SHEET_NAME).exists())

    def test_inspection_handles_cancellation_no_matches_and_bad_archive(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(CancelledError):
            inspect_media(self.source, MediaFilter(), cancel)
        with self.assertRaisesRegex(ConversionError, "没有找到"):
            inspect_media(self.source, MediaFilter(False, False, False, True))
        self.source.write_bytes(b"broken")
        with self.assertRaisesRegex(ConversionError, "损坏"):
            inspect_media(self.source, MediaFilter())

    def test_index_embeds_downscaled_jpegs_and_portable_links_alongside_csv(self):
        result = extract_pptx_media(self.source, contact_sheet=True)
        self.assertTrue(result.manifest_path.is_file())
        page = (result.output_dir / CONTACT_SHEET_NAME).read_text(encoding="utf-8")
        self.assertIn("演示 &amp; &#x27;样例&#x27;.pptx", page)
        self.assertIn("第 12 页", page)
        self.assertIn("未直接引用", page)
        self.assertIn("800 × 240 px", page)
        self.assertEqual(page.count('data-group="DUP-001"'), 2)
        self.assertNotIn(str(self.root), page)
        for item in result.records:
            self.assertIn(f'href="./{quote(Path(item.extracted_path).as_posix())}"', page)
        previews = re.findall(r'src="data:image/jpeg;base64,([^"]+)"', page)
        self.assertEqual(len(previews), 2)
        with Image.open(io.BytesIO(base64.b64decode(previews[0]))) as image:
            self.assertEqual(image.size, (400, 120))
        self.assertEqual((result.output_dir / result.records[1].extracted_path).read_bytes(), self.image)
        for tag in ("script", "style"):
            code = re.search(f"<{tag}>(.*?)</{tag}>", page, re.S)[1]
            digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{digest}'", page)

    def test_unsupported_or_broken_files_cannot_inject_markup_or_active_links(self):
        with zipfile.ZipFile(self.source, "w") as archive:
            for name in ("unsafe.svg", "malformed.png", "page.html", "launch.cmd"):
                archive.writestr("ppt/media/" + name, '<script>alert("payload")</script>')
        result = extract_pptx_media(self.source, media_filter=MediaFilter(other=True), contact_sheet=True)
        sheet = result.output_dir / CONTACT_SHEET_NAME
        page = sheet.read_text(encoding="utf-8")
        self.assertNotIn("payload", page)
        self.assertEqual(page.count("<article "), 4)
        self.assertEqual(page.count("<a href="), 1)  # Local CSV only.
        self.assertIn("default-src 'none'", page)
        self.assertNotIn("unsafe-inline", page)
        result.records[1].extracted_path = "../outside.png"
        result.records[0].source_pptx = "</title><script>bad()</script>"
        (self.root / "outside.png").write_bytes(self.image)
        write_contact_sheet(result.output_dir, list(result.records))
        page = sheet.read_text(encoding="utf-8")
        self.assertNotIn("<script>bad", page)
        self.assertNotIn("data:image/jpeg", page)
        self.assertNotIn("../outside", page)

    def test_index_failure_or_late_cancellation_rolls_back_the_whole_extraction(self):
        original = extract_pptx_media(self.source)
        cancel = threading.Event()

        def stop(_path):
            cancel.set()
            return ""

        with mock.patch("pdf2pic.contact_sheet._thumbnail", side_effect=stop):
            with self.assertRaises(CancelledError):
                extract_pptx_media(self.source, overwrite=True, contact_sheet=True, cancel_event=cancel)
        with mock.patch("pdf2pic.contact_sheet.write_contact_sheet", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                extract_pptx_media(self.source, overwrite=True, contact_sheet=True)
        self.assertTrue(original.manifest_path.is_file())
        self.assertFalse((original.output_dir / CONTACT_SHEET_NAME).exists())
        self.assertEqual(set(self.root.iterdir()), {original.output_dir, self.source})


if __name__ == "__main__":
    unittest.main()
