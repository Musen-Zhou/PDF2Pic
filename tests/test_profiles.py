import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from pdf2pic.core import PageSelection, RenderOptions
from pdf2pic.settings import ImageProfile, load_profiles, save_profiles, validate_profile_name


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "profiles.json"
        self.options = RenderOptions(sizing_mode="width", target_pixels=64000, tiled=True, naming="compact",
                                     page_selection=PageSelection("custom", "1,5"), conflict_policy="overwrite")
        self.profile = ImageProfile.from_options(self.options)

    def test_save_only_image_fields_and_preserve_last_valid_file(self):
        save_profiles({"  展板  ": self.profile}, self.path)
        self.assertEqual(load_profiles(self.path), {"展板": self.profile})
        data = self.path.read_text(encoding="utf-8")
        self.assertEqual(set(json.loads(data)["展板"]), {"sizing_mode", "dpi", "target_pixels", "output_format",
                                                       "jpeg_quality", "naming", "tiled"})
        for invalid in ({"隐私": self.options}, {"a ": self.profile, "a": self.profile}):
            with self.assertRaises(ValueError):
                save_profiles(invalid, self.path)
            self.assertEqual(self.path.read_text(encoding="utf-8"), data)

    def test_ignore_invalid_entries_independently(self):
        values = asdict(self.profile)
        payload = {"展板": values, "越界": dict(values, tiled=False), "类型": dict(values, tiled=1),
                   "格式": dict(values, output_format="jpeg"), "额外字段": dict(values, output="/client")}
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual(load_profiles(self.path), {"展板": self.profile})
        self.path.write_text("{", encoding="utf-8")
        self.assertFalse(load_profiles(self.path))

    def test_name_limits(self):
        for name in ("", "   ", "超" * 25, "A\nB", 22):
            with self.assertRaises(ValueError):
                validate_profile_name(name)
