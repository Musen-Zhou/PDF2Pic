import tempfile
import unittest
from pathlib import Path

from pdf2pic.commands import run, self_test
from pdf2pic.metadata import APP_METADATA, AppMetadata
from pdf2pic.settings import AppSettings, load_settings, save_settings


class SettingsTests(unittest.TestCase):
    def test_settings_round_trip_and_corrupt_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            settings = AppSettings(dpi=600, preset="high_print")
            save_settings(settings, path)
            loaded = load_settings(path)
            self.assertEqual((loaded.dpi, loaded.preset), (600, "high_print"))
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(load_settings(path), AppSettings())
            path.write_text(
                '{"schema_version": 1, "dpi": "not-a-number"}',
                encoding="utf-8",
            )
            self.assertEqual(load_settings(path), AppSettings())

    def test_metadata_accepts_https_only(self):
        self.assertTrue(AppMetadata.is_safe_url("https://github.com/example"))
        self.assertFalse(AppMetadata.is_safe_url("http://github.com/example"))
        self.assertFalse(AppMetadata.is_safe_url(""))
        self.assertEqual(APP_METADATA.author_name, "天边的那只绵羊")
        self.assertEqual(
            APP_METADATA.author_url,
            "https://space.bilibili.com/8405553",
        )
        self.assertEqual(
            APP_METADATA.github_profile_url,
            "https://github.com/Musen-Zhou",
        )

    def test_command_version_and_self_test(self):
        self.assertEqual(run(["--version"]), 0)
        passed, message = self_test()
        self.assertTrue(passed, message)


if __name__ == "__main__":
    unittest.main()
