import os
import tempfile
import unittest
from unittest import mock

from tkinter import ttk

from pdf2pic.app import PAGE_MODE_LABELS, PDF2PicApp


class UiTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.environment = mock.patch.dict(
            os.environ,
            {"APPDATA": self.temp_directory.name},
        )
        self.environment.start()
        self.app = PDF2PicApp()
        self.app.update_idletasks()

    def tearDown(self):
        self.app.destroy()
        self.environment.stop()
        self.temp_directory.cleanup()

    def test_default_theme_is_light_and_selected_tab_is_larger(self):
        self.assertFalse(self.app.theme.dark)
        style = ttk.Style(self.app)
        padding = dict(style.map("TNotebook.Tab", "padding"))
        selected = tuple(int(str(value)) for value in padding["selected"])
        unselected = tuple(int(str(value)) for value in padding["!selected"])
        self.assertGreater(selected[0], unselected[0])
        self.assertGreater(selected[1], unselected[1])

    def test_custom_page_placeholder_is_not_submitted_as_a_range(self):
        self.app.page_mode_var.set(PAGE_MODE_LABELS["custom"])
        self.app._sync_page_controls()
        self.assertTrue(self.app._page_placeholder_active)
        self.assertEqual(
            self.app.page_expression_var.get(),
            "例如：1-5,8,10-12",
        )
        self.assertEqual(
            self.app._render_options().page_selection.expression,
            "",
        )

        self.app._clear_page_placeholder()
        self.app.page_expression_var.set("1-5,8")
        self.assertEqual(
            self.app._render_options().page_selection.expression,
            "1-5,8",
        )


if __name__ == "__main__":
    unittest.main()
