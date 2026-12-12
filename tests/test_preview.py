import tempfile
import tkinter as tk
import unittest
from contextlib import closing
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from unittest import mock

from pdf2pic.core import PageSelection, RenderOptions, _open_pdf
from pdf2pic.preview import _render_preview, show_preview
from tests.test_core import create_pdf


class PreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "混合.pdf"
        create_pdf(self.source, [(720, 1080), (180, 240), (1080, 720)])

    def test_large_print_target_uses_a_small_independent_bitmap(self):
        with closing(_open_pdf(self.source)) as document:
            image, dimensions = _render_preview(document, 0, RenderOptions(dpi=600), (400, 450))
        with closing(image):
            self.assertEqual(dimensions, (6000, 9000))
            self.assertEqual(image.size, (300, 450))
            self.assertEqual(image.getpixel((0, 0))[:3], (255, 255, 255))

    def test_out_of_range_request_closes_document_before_reporting_error(self):
        options = RenderOptions(page_selection=PageSelection("custom", "4"))
        with mock.patch("pdf2pic.preview.messagebox.showerror") as error:
            show_preview(None, self.source, options)
        self.assertIn("超出", error.call_args.args[1])
        self.source.unlink()

    def test_modal_navigation_only_visits_selected_pages(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        root.theme = SimpleNamespace(px=int, colors={"bg": "white", "text": "black"})
        options = RenderOptions(
            sizing_mode="width", target_pixels=1920, page_selection=PageSelection("custom", "3,1,3"),
        )

        def visit(window):
            self.assertIs(root.grab_current(), window)
            children = [child for frame in window.winfo_children() for child in frame.winfo_children()]
            buttons = {c.cget("text"): c for c in children if isinstance(c, ttk.Button)}

            def labels():
                return [c.cget("text") for c in children if isinstance(c, ttk.Label)]

            self.assertIn("原文第 1 页", labels())
            self.assertIn("将导出 2 页", labels())
            self.assertTrue(buttons["上一页"].instate(["disabled"]))
            buttons["下一页"].invoke()
            self.assertIn("原文第 3 页", labels())
            self.assertTrue(any("1920 × 1280" in text for text in labels()))
            self.assertTrue(buttons["下一页"].instate(["disabled"]))
            buttons["上一页"].invoke()
            self.assertIn("原文第 1 页", labels())
            buttons["关闭"].invoke()

        with mock.patch.object(tk.Toplevel, "wait_window", visit), \
                mock.patch("pdf2pic.preview.messagebox.showerror") as error:
            show_preview(root, self.source, options)
        error.assert_not_called()
        self.assertIsNone(root.grab_current())
        self.assertFalse(root.winfo_children())
        self.source.unlink()


if __name__ == "__main__":
    unittest.main()
