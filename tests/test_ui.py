import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tkinter import ttk

from pdf2pic.app import CONFLICT_LABELS, PAGE_MODE_LABELS, PDF2PicApp
from pdf2pic.core import NAMING_LABELS
from pdf2pic.dialogs import manage_profiles
from pdf2pic.recovery import Recovery, load_recovery
from pdf2pic.settings import load_profiles, load_settings
from tests.test_core import create_pdf, png_bytes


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

    def wait_for_worker(self):
        deadline = time.monotonic() + 10
        while self.app.running:
            self.assertLess(time.monotonic(), deadline)
            self.app.update()
            time.sleep(0.01)
        self.app.update_idletasks()

    def test_folder_import_and_real_render_in_mixed_queue(self):
        root = Path(self.temp_directory.name)
        folder = root / "samples"
        nested = folder / "more"
        nested.mkdir(parents=True)
        (nested / "ignored.txt").touch()
        (nested / "~$draft.docx").touch()
        (folder / "bad.pdf").touch()
        pdf = nested / "good.pdf"
        create_pdf(pdf, [(90, 60), (60, 90)])
        self.app.recursive_var.set(True)
        self.app._import_paths("conversion", [folder, pdf])
        self.wait_for_worker()
        self.assertEqual(len(self.app.conversion_tasks), 2)
        self.app.convert_button.invoke()
        self.assertTrue(self.app.running)
        self.assertTrue(self.app.dpi_combo.instate(["disabled"]))
        self.wait_for_worker()
        self.assertTrue(self.app.dpi_combo.instate(["readonly", "!disabled"]))
        self.assertIn("失败 1", self.app.status_var.get())
        self.assertTrue(self.app._log_visible)
        self.assertTrue((nested / "good" / "good_page_0002.png").is_file())
        self.app._clear_finished("conversion")
        self.assertEqual([t.status for t in self.app.conversion_tasks.values()], ["failed"])

    def test_plan_back_then_execute_tiled_from_restored_settings(self):
        folder = Path(self.temp_directory.name)
        source = folder / "春季.pdf"
        create_pdf(source, [(72, 72), (100, 120)])
        app = self.app
        app._add_tasks("conversion", [source])
        app._add_tasks("media", [folder / "other.pptx"])
        app.naming_var.set(NAMING_LABELS["leading"])
        app.tiled_var.set(True)
        app.resume_vars["conversion"].set(True)
        app.page_mode_var.set(PAGE_MODE_LABELS["custom"])
        app._clear_page_placeholder()
        app.page_expression_var.set("2")
        request = app._request("conversion", False)
        Recovery(request).close()
        app._apply_preset(key="web")
        app._restore_request(load_recovery("conversion"))
        self.assertEqual(app._request("conversion", False).options, request.options)
        self.assertFalse(app.running)
        self.assertEqual(len(app.media_tasks), 1)
        with mock.patch("pdf2pic.app.show_plan", side_effect=[False, True]) as show:
            app.plan_buttons["conversion"].invoke()
            self.wait_for_worker()
            self.assertEqual(show.call_args.args[2][0].example, "0002_春季.png")
            self.assertFalse((folder / "春季").exists())
            self.assertIsNotNone(load_recovery("conversion"))
            app.plan_buttons["conversion"].invoke()
            self.wait_for_worker()
            self.assertEqual(show.call_count, 2)
        self.assertTrue((folder / "春季" / "0002_春季.png").is_file())
        self.assertIsNone(load_recovery("conversion"))
        self.assertTrue(load_settings().tiled)

    def test_profile_save_apply_and_delete_keeps_job_settings(self):
        app = self.app

        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)

        def dialog(action):
            def invoke(_parent, window, *_):
                widgets = list(children(window))
                if action == "保存当前参数":
                    next(w for w in widgets if isinstance(w, ttk.Entry)).insert(0, "简报")
                button = next(w for w in widgets if isinstance(w, ttk.Button) and w["text"] == action)
                button.invoke()
                if window.winfo_exists():
                    window.destroy()
            with mock.patch("pdf2pic.dialogs._display", invoke):
                manage_profiles(app)

        app._apply_preset(key="web")
        app.naming_var.set(NAMING_LABELS["number"])
        dialog("保存当前参数")
        self.assertEqual(load_profiles()["简报"].naming, "number")
        app._apply_preset(key="print")
        app.page_mode_var.set(PAGE_MODE_LABELS["odd"])
        app.conflict_var.set(CONFLICT_LABELS["overwrite"])
        app.conversion_output_var.set(self.temp_directory.name)
        app.custom_output_var.set(True)
        dialog("应用所选")
        options = app._render_options()
        self.assertEqual((options.naming, options.conflict_policy, options.page_selection.mode),
                         ("number", "overwrite", "odd"))
        self.assertEqual(app.conversion_output_var.get(), self.temp_directory.name)
        self.assertTrue(app.custom_output_var.get())
        app._save_settings()
        self.assertEqual(load_settings().profile, "简报")
        with mock.patch("pdf2pic.dialogs.messagebox.askyesno", return_value=True):
            dialog("删除所选")
        self.assertEqual(app._profile_name(), "")
        self.assertFalse(load_profiles())

    def test_retry_ignores_waiting_and_cancelled_tasks(self):
        root = Path(self.temp_directory.name).resolve()
        files = [root / f"{i}.pdf" for i in range(3)]
        for path in files:
            create_pdf(path, [(72, 72)])
        self.app._add_tasks("conversion", files)
        first, second, third = self.app.conversion_tasks.values()
        self.app._set_task("conversion", first.iid, status="failed")
        self.app._set_task("conversion", third.iid, status="cancelled")
        self.app._retry_failed("conversion")
        self.wait_for_worker()
        self.assertEqual([first.status, second.status, third.status], ["completed", "waiting", "cancelled"])
        request = self.app._request("conversion", retry=False)
        self.assertEqual([i.source for i in request.items], files[1:])
        self.app._requeue("conversion")
        self.assertEqual(first.status, "waiting")
        self.assertIsNone(first.result_path)

    def test_media_is_independent_of_invalid_conversion_controls(self):
        path = Path(self.temp_directory.name) / "slides.pptx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("ppt/media/item.png", png_bytes())
        self.app.notebook.select(1)
        self.app._add_tasks("media", [path])
        self.app.quality_var.set("")
        self.app.media_overwrite_var.set(True)
        self.app.extract_button.invoke()
        self.wait_for_worker()
        task = next(iter(self.app.media_tasks.values()))
        self.assertEqual(task.status, "completed")
        self.assertTrue((task.result_path / "媒体清单.csv").is_file())
        self.assertTrue(load_settings().media_overwrite)
        self.assertEqual(load_settings().jpeg_quality, 92)

    def test_presets_and_integer_validation(self):
        self.app._apply_preset(key="web")
        self.assertEqual(self.app.preset_var.get(), "网页图片")
        self.app.target_pixels_var.set("800.1")
        self.assertEqual(self.app.preset_var.get(), "自定义")
        with self.assertRaisesRegex(ValueError, "整数"):
            self.app._render_options()
        self.app._apply_preset(key="high_print")
        self.app.dpi_var.set("150")
        self.assertEqual(self.app.preset_var.get(), "自定义")
        self.app.quality_var.set("")
        self.assertEqual(self.app._render_options().dpi, 150)

    def test_invalid_global_settings_leave_queue_unchanged(self):
        self.app._add_tasks("conversion", ["sample.docx"])
        self.app.custom_output_var.set(True)
        self.app.conversion_output_var.set("  ")
        with self.assertRaisesRegex(ValueError, "输出文件夹"):
            self.app._request("conversion", False)
        self.app.custom_output_var.set(False)
        self.app.page_mode_var.set("自定义范围")
        self.app.page_expression_var.set("3-1")
        with mock.patch("pdf2pic.app.messagebox.showerror") as error:
            self.app.convert_button.invoke()
            error.assert_called_once()
        self.assertFalse(self.app.running)
        self.assertEqual(next(iter(self.app.conversion_tasks.values())).status, "waiting")

    def test_wheel_over_settings_never_changes_export_options(self):
        self.app.update()
        self.app.dpi_combo.event_generate("<MouseWheel>", delta=-120)
        self.assertEqual(self.app.dpi_var.get(), "300")
        self.assertFalse(self.app.bind_class("TSpinbox", "<MouseWheel>"))

    def test_exit_waits_for_cancellation_and_cleanup(self):
        self.app._add_tasks("conversion", ["sample.pdf"])

        def fake_worker(request, events, cancel):
            cancel.wait(3)
            events.put(("done", (0, 0, 0, True)))

        with mock.patch("pdf2pic.app.run_batch", fake_worker), \
                mock.patch("pdf2pic.app.messagebox.askyesno", return_value=True), \
                mock.patch.object(self.app, "destroy") as destroy:
            self.app.convert_button.invoke()
            self.app._on_close()
            self.assertTrue(self.app.cancel_event.is_set())
            destroy.assert_not_called()
            self.wait_for_worker()
            destroy.assert_called_once()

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
