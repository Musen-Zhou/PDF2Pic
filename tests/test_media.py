import csv
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from pdf2pic.core import CancelledError, ConversionError, MediaFilter, extract_pptx_media


class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "演示.pptx"
        self.output = self.root / "out"

    def write_parts(self, parts):
        with zipfile.ZipFile(self.source, "w") as archive:
            for name, data in parts.items():
                archive.writestr(name, data)

    def test_slide_order_uses_presentation_links_and_ignores_deleted_slides(self):
        self.write_parts({
            "ppt/presentation.xml": """
                <p:presentation xmlns:p="urn:p" xmlns:r="urn:r">
                  <p:sldIdLst>
                    <p:sldId id="300" r:id="rId8"/>
                    <p:sldId id="301" r:id="missing"/>
                    <p:sldId id="256" r:id="rId1"/>
                  </p:sldIdLst>
                </p:presentation>""",
            "ppt/_rels/presentation.xml.rels": """
                <Relationships>
                  <Relationship Id="rId1" Target="slides/slide1.xml"/>
                  <Relationship Id="rId2" Target="slides/slide2.xml"/>
                  <Relationship Id="rId8" Target="/ppt/slides/slide8.xml"/>
                </Relationships>""",
            "ppt/slides/_rels/slide8.xml.rels": """
                <Relationships>
                  <Relationship Target="/ppt/media/%E6%BC%94%E7%A4%BA%201.mp4"/>
                  <Relationship Target="../media/song.mp3" TargetMode="External"/>
                </Relationships>""",
            "ppt/slides/_rels/slide2.xml.rels": """
                <Relationships><Relationship Target="../media/song.mp3"/></Relationships>""",
            "ppt/slides/_rels/slide1.xml.rels": """
                <Relationships>
                  <Relationship Target="../media/song.mp3"/>
                  <Relationship Target="../media/演示%201.mp4"/>
                </Relationships>""",
            "ppt/media/演示 1.mp4": b"video",
            "ppt/media/song.mp3": b"audio",
        })
        result = extract_pptx_media(self.source, self.output)
        self.assertEqual([r.slide_numbers for r in result.records], [(1, 3), (3,)])
        with result.manifest_path.open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual([row["引用幻灯片页码"] for row in csv.DictReader(stream)], ["1,3", "3"])

    def test_progress_counts_only_included_media_and_preserves_name_collisions(self):
        self.write_parts({
            "ppt/media/song.mp3": b"audio",
            "ppt/media/clip.mp4": b"clip one",
            "ppt/media/sub/clip.mp4": b"clip two",
            "ppt/slides/slide1.xml": b"",
        })
        progress = mock.Mock()
        result = extract_pptx_media(self.source, self.output, MediaFilter(audio=False), progress=progress)
        self.assertEqual(progress.call_args_list, [mock.call("演示.pptx", 1, 2), mock.call("演示.pptx", 2, 2)])
        files = [result.output_dir / record.extracted_path for record in result.records]
        self.assertEqual([path.read_bytes() for path in files], [b"clip one", b"clip two"])
        self.assertEqual(result.manifest_path.parent, result.output_dir)

    def test_cancel_during_large_video_stops_before_next_chunk(self):
        self.write_parts({"ppt/media/clip.mp4": b"x" * (3 * 1024 * 1024)})
        cancel = threading.Event()
        original_read = zipfile.ZipExtFile.read
        reads = []

        def read_then_cancel(stream, size=-1):
            data = original_read(stream, size)
            reads.append(len(data))
            cancel.set()
            return data

        with mock.patch.object(zipfile.ZipExtFile, "read", read_then_cancel):
            with self.assertRaises(CancelledError):
                extract_pptx_media(self.source, self.output, cancel_event=cancel)
        self.assertEqual(len(reads), 1)
        self.assertLess(reads[0], 3 * 1024 * 1024)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_failed_overwrite_never_replaces_prior_files_or_manifest(self):
        self.write_parts({"ppt/media/clip.mp4": b"old video"})
        previous = extract_pptx_media(self.source, self.output)
        manifest = previous.manifest_path.read_bytes()
        self.write_parts({"ppt/media/clip.mp4": b"new video"})
        with mock.patch("pdf2pic.core._write_media_manifest", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                extract_pptx_media(self.source, self.output, overwrite=True)
        cancel = threading.Event()
        with self.assertRaises(CancelledError):
            extract_pptx_media(
                self.source, self.output, overwrite=True,
                progress=lambda *_: cancel.set(), cancel_event=cancel,
            )
        with self.assertRaisesRegex(ConversionError, "没有找到"):
            extract_pptx_media(self.source, self.output, overwrite=True, images_only=True)
        self.source.write_bytes(b"bad zip")
        with self.assertRaisesRegex(ConversionError, "损坏"):
            extract_pptx_media(self.source, self.output, overwrite=True)
        self.assertEqual(list(self.output.iterdir()), [previous.output_dir])
        self.assertEqual(previous.manifest_path.read_bytes(), manifest)
        self.assertEqual((previous.output_dir / previous.records[0].extracted_path).read_bytes(), b"old video")

    def test_overwrite_keeps_foreign_directory_and_reuses_own_result(self):
        foreign = self.output / "演示_原始媒体"
        foreign.mkdir(parents=True)
        unrelated = foreign / "private.txt"
        unrelated.write_bytes(b"retained")
        self.write_parts({"ppt/media/song.mp3": b"first"})
        first = extract_pptx_media(self.source, self.output, overwrite=True)
        self.write_parts({"ppt/media/song.mp3": b"second"})
        second = extract_pptx_media(self.source, self.output, overwrite=True)
        self.assertNotEqual(first.output_dir, foreign)
        self.assertEqual(first.output_dir, second.output_dir)
        self.assertEqual((second.output_dir / second.records[0].extracted_path).read_bytes(), b"second")
        self.assertEqual(unrelated.read_bytes(), b"retained")


if __name__ == "__main__":
    unittest.main()
