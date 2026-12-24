import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scribble.settings import AppSettings, load_settings, save_settings


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.path = Path(self.temp_dir.name) / ".settings"

    def test_missing_file_uses_defaults(self) -> None:
        self.assertEqual(load_settings(self.path), AppSettings())

    def test_loads_example_format_and_falls_back_for_invalid_values(self) -> None:
        self.path.write_text(
            "# Example settings\n"
            "SHOWHAND=no\n"
            "ZOOMOUTATEND=maybe\n"
            "EXTRASECONDSATEND=9\n"
            "VIDEOASPECTRATIO=43\n"
            "FONT=Handlee\n",
            encoding="utf-8",
        )

        self.assertEqual(
            load_settings(self.path),
            AppSettings(
                show_hand=False,
                zoom_out_at_end=True,
                extra_seconds_at_end=9,
                aspect_ratio="4:3",
                font="Handlee",
            ),
        )

    def test_invalid_font_uses_default(self) -> None:
        self.path.write_text("FONT=Unknown Font\n", encoding="utf-8")

        self.assertEqual(load_settings(self.path), AppSettings())

    def test_partial_file_uses_defaults_for_missing_keys(self) -> None:
        self.path.write_text("SHOWHAND=no\n", encoding="utf-8")

        self.assertEqual(load_settings(self.path), AppSettings(show_hand=False))

    def test_last_folder_round_trips_case_and_special_characters(self) -> None:
        last_folder = str(Path(self.temp_dir.name) / "MiXeD = folder\nsecond")
        settings = AppSettings(last_folder=last_folder)

        save_settings(settings, self.path)

        self.assertIn(
            f"LASTFOLDER={json.dumps(last_folder, ensure_ascii=False)}",
            self.path.read_text(encoding="utf-8"),
        )
        self.assertEqual(load_settings(self.path), settings)

    def test_invalid_last_folder_uses_default(self) -> None:
        for value in ("relative/path", "not-json", "42"):
            with self.subTest(value=value):
                self.path.write_text(f"LASTFOLDER={value}\n", encoding="utf-8")
                self.assertIsNone(load_settings(self.path).last_folder)

    def test_saves_and_reloads_values_while_preserving_comments_and_unknown_entries(self) -> None:
        self.path.write_text(
            "# Keep this note\nSHOWHAND=yes\nCUSTOM=value\nZOOMOUTATEND=yes\n",
            encoding="utf-8",
        )
        settings = AppSettings(
            show_hand=False,
            zoom_out_at_end=False,
            extra_seconds_at_end=7,
            aspect_ratio="4:3",
            font="Permanent Marker",
        )

        save_settings(settings, self.path)

        contents = self.path.read_text(encoding="utf-8")
        self.assertIn("# Keep this note\n", contents)
        self.assertIn("CUSTOM=value\n", contents)
        self.assertEqual(contents.count("SHOWHAND="), 1)
        self.assertEqual(contents.count("FONT="), 1)
        self.assertEqual(load_settings(self.path), settings)

    def test_creates_missing_settings_file(self) -> None:
        save_settings(AppSettings(), self.path)

        self.assertTrue(self.path.is_file())
        self.assertEqual(load_settings(self.path), AppSettings())

    def test_failed_replace_preserves_existing_file_and_cleans_temporary_file(self) -> None:
        original = "# Keep this note\nSHOWHAND=yes\n"
        self.path.write_text(original, encoding="utf-8")

        with patch("scribble.settings.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaisesRegex(OSError, "replace failed"):
                save_settings(AppSettings(show_hand=False), self.path)

        self.assertEqual(self.path.read_text(encoding="utf-8"), original)
        self.assertEqual(list(Path(self.temp_dir.name).iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()