import json
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from scribble.app import ScribbleApp
from scribble.fonts import DEFAULT_FONT_NAME, FONT_NAMES


class ScribbleAppFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.settings_path = Path(self.temp_dir.name) / ".settings"
        self.settings_path_patch = patch("scribble.app.SETTINGS_PATH", self.settings_path)
        self.settings_path_patch.start()
        self.addCleanup(self.settings_path_patch.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = ScribbleApp(self.root)

    def tearDown(self) -> None:
        self.root.destroy()

    def _editor_value(self) -> str:
        assert self.app._editor_text is not None
        return self.app._editor_text.get("1.0", "end-1c")

    def test_show_hand_setting_defaults_checked_and_toggles_preview_visibility(self) -> None:
        self.assertTrue(self.app._show_hand_var.get())
        self.assertEqual(self.app._settings_menu.entrycget(0, "label"), "Show hand?")
        self.assertTrue(self.app._zoom_out_at_end_var.get())
        self.assertEqual(self.app._settings_menu.entrycget(1, "label"), "Zoom out at end?")
        self.assertEqual(self.app._extra_seconds_at_end_var.get(), 0)
        self.assertEqual(self.app._settings_menu.entrycget(2, "label"), "Extra seconds at end:")
        self.assertEqual(self.app._extra_seconds_menu.index("end"), 9)
        for seconds in range(10):
            self.app._extra_seconds_menu.invoke(seconds)
            self.assertEqual(self.app._extra_seconds_at_end_var.get(), seconds)
        self.app._extra_seconds_menu.invoke(0)
        self.assertEqual(self.app._aspect_ratio_var.get(), "16:9")
        self.assertEqual(self.app._settings_menu.entrycget(3, "label"), "Video aspect ratio:")
        self.assertEqual(self.app._aspect_ratio_menu.index("end"), 1)
        self.app._aspect_ratio_menu.invoke(1)
        self.assertEqual(self.app._aspect_ratio_var.get(), "4:3")
        self.app._aspect_ratio_menu.invoke(0)
        self.assertEqual(self.app._aspect_ratio_var.get(), "16:9")
        self.assertEqual(self.app._font_var.get(), DEFAULT_FONT_NAME)
        self.assertEqual(self.app._settings_menu.entrycget(4, "label"), "Font:")
        self.assertEqual(self.app._font_menu.index("end"), len(FONT_NAMES) - 1)
        for font_index, font_name in enumerate(FONT_NAMES):
            self.app._font_menu.invoke(font_index)
            self.assertEqual(self.app._font_var.get(), font_name)
        self.app._font_menu.invoke(0)
        self.app._settings_menu.invoke(1)
        self.assertFalse(self.app._zoom_out_at_end_var.get())
        self.app._settings_menu.invoke(1)
        self.assertTrue(self.app._zoom_out_at_end_var.get())
        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "hidden")

        self.app._settings_menu.invoke(0)
        self.assertFalse(self.app._show_hand_var.get())
        self.app.start_document("A")
        self.app._move_hand(30, 40)
        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "hidden")

        self.app._settings_menu.invoke(0)
        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "normal")
        self.app._settings_menu.invoke(0)
        self.app._move_hand(50, 60)
        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "hidden")
        self.app._settings_menu.invoke(0)
        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "normal")

        self.app._animation_complete()
        self.app._settings_menu.invoke(0)
        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "hidden")
        self.app._settings_menu.invoke(0)
        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "normal")
        self.app._cancel_hand_parking()

        self.app.start_document("")
        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "hidden")

    def test_code_border_appears_when_its_first_glyph_is_written(self) -> None:
        self.app.start_document("[code]R[/code]")

        self.assertEqual(self.app.canvas.find_withtag("code-border"), ())
        self.app._draw_segment(0, 0, (0, 0), (1, 0), 0.25)

        border_items = self.app.canvas.find_withtag("code-border")
        self.assertEqual(len(border_items), 1)
        self.assertEqual(self.app.canvas.itemcget(border_items[0], "fill"), "#000000")
        self.assertEqual(float(self.app.canvas.itemcget(border_items[0], "width")), 1.0)

        self.app.start_document("Plain text")
        self.assertEqual(self.app.canvas.find_withtag("code-border"), ())

    def test_preview_shows_stage_directions_but_keeps_export_document_cue_free(self) -> None:
        self.app.start_document("[pan right] A\n[center]B[pause 2]")

        self.assertIsNotNone(self.app._current_document)
        self.assertIsNotNone(self.app._current_layout)
        assert self.app._current_document is not None
        assert self.app._current_layout is not None
        self.assertEqual("".join(glyph.character for glyph in self.app._current_layout.glyphs), "[panright]A[center]B")
        self.assertEqual("".join(glyph.character for glyph in self.app._current_document.preview.glyphs), "AB")
        self.assertEqual(self.app._current_document.blocks[0].direction, "right")
        self.assertEqual(self.app._current_document.blocks[0].pauses[0].seconds, 2)

    def test_preview_directive_glyphs_appear_before_handwriting_animation(self) -> None:
        self.app.start_document("[center]A")

        self.assertIsNotNone(self.app._current_layout)
        assert self.app._current_layout is not None
        self.assertEqual(tuple(self.app._glyph_items), tuple(range(8)))
        self.assertNotIn(8, self.app._glyph_items)

    def test_directive_only_preview_does_not_show_or_park_the_hand(self) -> None:
        self.app.start_document("[center]")

        self.assertEqual(self.app.canvas.itemcget(self.app._hand_item, "state"), "hidden")
        self.assertIsNone(self.app._parking_after_id)
        self.assertEqual(tuple(self.app._glyph_items), tuple(range(8)))

    def test_preview_shows_cue_only_input_even_when_it_cannot_be_exported(self) -> None:
        self.app.start_document("[center]")

        self.assertIsNotNone(self.app._current_layout)
        self.assertEqual("".join(glyph.character for glyph in self.app._current_layout.glyphs), "[center]")
        self.assertIsNotNone(self.app._current_document)
        assert self.app._current_document is not None
        self.assertFalse(self.app._current_document.preview.glyphs)

    def test_export_snapshots_settings_before_starting_worker(self) -> None:
        self.app._last_folder = Path(self.temp_dir.name)
        self.app._font_var.set("Handlee")
        self.app.start_document("A")
        document = self.app._current_document
        assert document is not None
        self.app._show_hand_var.set(False)
        self.app._zoom_out_at_end_var.set(False)
        self.app._extra_seconds_at_end_var.set(7)
        self.app._aspect_ratio_var.set("4:3")
        thread_args: dict[str, object] = {}

        class DeferredThread:
            def __init__(self, *, target: object, daemon: bool) -> None:
                thread_args["target"] = target

            def start(self) -> None:
                return

        destination = Path(self.temp_dir.name) / "hidden-hand.mp4"
        with (
            patch("scribble.app.filedialog.asksaveasfilename", return_value=str(destination)),
            patch("scribble.app.threading.Thread", DeferredThread),
            patch("scribble.app.export_animation_mp4") as export_animation,
        ):
            self.app.export_document()
            self.app._show_hand_var.set(True)
            self.app._zoom_out_at_end_var.set(True)
            self.app._extra_seconds_at_end_var.set(0)
            self.app._aspect_ratio_var.set("16:9")
            self.app._font_menu.invoke(FONT_NAMES.index("Fuzzy Bubbles"))
            target = thread_args["target"]
            assert callable(target)
            target()

        export_animation.assert_called_once_with(
            document,
            (max(2, self.app.canvas.winfo_width()), max(2, self.app.canvas.winfo_height())),
            destination,
            show_hand=False,
            zoom_out_at_end=False,
            extra_seconds_at_end=7,
            aspect_ratio="4:3",
        )
        self.assertEqual(self.app._last_folder, Path(self.temp_dir.name))

    def test_font_change_relayouts_active_board_without_changing_source(self) -> None:
        source = "[right] **Hello**"
        self.app.start_document(source)
        original_document = self.app._current_document
        assert original_document is not None

        self.app._font_menu.invoke(FONT_NAMES.index("Handlee"))

        selected_document = self.app._current_document
        assert selected_document is not None
        self.assertIsNot(selected_document, original_document)
        self.assertEqual(self.app._board_source_text, source)
        self.assertNotEqual(
            selected_document.blocks[0].layout.glyphs[0].image.tobytes(),
            original_document.blocks[0].layout.glyphs[0].image.tobytes(),
        )

        self.app.start_document("")
        self.app._font_menu.invoke(FONT_NAMES.index("Fuzzy Bubbles"))
        self.assertIsNone(self.app._current_document)
        self.assertEqual(self.app._board_source_text, "")

    def test_alignment_directives_are_used_in_the_preview_layout(self) -> None:
        self.app.start_document("[center]A\n[right]B")

        assert self.app._current_document is not None
        preview = self.app._current_document.preview
        self.assertGreater(preview.glyphs[0].x, 48)
        self.assertGreater(preview.glyphs[1].x, preview.glyphs[0].x)

    def test_settings_are_loaded_on_start_and_saved_by_file_exit(self) -> None:
        last_folder = Path(self.temp_dir.name) / "MiXeD folder"
        last_folder.mkdir()
        self.settings_path.write_text(
            "SHOWHAND=no\nZOOMOUTATEND=no\nEXTRASECONDSATEND=7\nVIDEOASPECTRATIO=43\nFONT=Handlee\n"
            f"LASTFOLDER={json.dumps(str(last_folder))}\n",
            encoding="utf-8",
        )
        loaded_root = tk.Tk()
        loaded_root.withdraw()
        loaded_app = ScribbleApp(loaded_root)
        self.addCleanup(loaded_root.destroy)
        self.assertFalse(loaded_app._show_hand_var.get())
        self.assertFalse(loaded_app._zoom_out_at_end_var.get())
        self.assertEqual(loaded_app._extra_seconds_at_end_var.get(), 7)
        self.assertEqual(loaded_app._aspect_ratio_var.get(), "4:3")
        self.assertEqual(loaded_app._font_var.get(), "Handlee")
        self.assertEqual(loaded_app._last_folder, last_folder)

        loaded_app._show_hand_var.set(True)
        loaded_app._zoom_out_at_end_var.set(True)
        loaded_app._extra_seconds_at_end_var.set(3)
        loaded_app._aspect_ratio_var.set("16:9")
        loaded_app._font_var.set("Permanent Marker")
        with patch.object(loaded_root, "destroy") as destroy:
            loaded_app._file_menu.invoke("end")

        destroy.assert_called_once_with()
        self.assertIn("SHOWHAND=yes", self.settings_path.read_text(encoding="utf-8"))
        self.assertIn("ZOOMOUTATEND=yes", self.settings_path.read_text(encoding="utf-8"))
        self.assertIn("EXTRASECONDSATEND=3", self.settings_path.read_text(encoding="utf-8"))
        self.assertIn("VIDEOASPECTRATIO=169", self.settings_path.read_text(encoding="utf-8"))
        self.assertIn("FONT=Permanent Marker", self.settings_path.read_text(encoding="utf-8"))
        self.assertIn(f"LASTFOLDER={json.dumps(str(last_folder))}", self.settings_path.read_text(encoding="utf-8"))

        next_root = tk.Tk()
        next_root.withdraw()
        next_app = ScribbleApp(next_root)
        self.addCleanup(next_root.destroy)
        self.assertTrue(next_app._show_hand_var.get())
        self.assertTrue(next_app._zoom_out_at_end_var.get())
        self.assertEqual(next_app._extra_seconds_at_end_var.get(), 3)
        self.assertEqual(next_app._aspect_ratio_var.get(), "16:9")
        self.assertEqual(next_app._font_var.get(), "Permanent Marker")
        self.assertEqual(next_app._last_folder, last_folder)

    def test_window_close_saves_settings_before_destroying(self) -> None:
        self.app._show_hand_var.set(False)
        callback = self.root.protocol("WM_DELETE_WINDOW")

        with patch.object(self.root, "destroy") as destroy:
            self.root.tk.call(callback)

        destroy.assert_called_once_with()
        self.assertEqual(self.settings_path.read_text(encoding="utf-8").splitlines()[0], "SHOWHAND=no")

    def test_settings_save_failure_reports_error_and_keeps_window_open(self) -> None:
        with (
            patch("scribble.app.save_settings", side_effect=OSError("write failed")),
            patch("scribble.app.messagebox.showerror") as show_error,
            patch.object(self.root, "destroy") as destroy,
        ):
            self.app._exit_application()

        show_error.assert_called_once()
        destroy.assert_not_called()

    def test_settings_load_failure_reports_error_and_uses_defaults(self) -> None:
        root = tk.Tk()
        root.withdraw()
        with (
            patch("scribble.app.load_settings", side_effect=OSError("read failed")),
            patch("scribble.app.messagebox.showerror") as show_error,
        ):
            app = ScribbleApp(root)

        self.addCleanup(root.destroy)
        show_error.assert_called_once()
        self.assertTrue(app._show_hand_var.get())
        self.assertTrue(app._zoom_out_at_end_var.get())
        self.assertEqual(app._extra_seconds_at_end_var.get(), 0)
        self.assertEqual(app._aspect_ratio_var.get(), "16:9")
        self.assertEqual(app._font_var.get(), DEFAULT_FONT_NAME)

    def test_save_as_writes_utf8_content_with_scrib_extension(self) -> None:
        destination = Path(self.temp_dir.name) / "notes.txt"
        self.app.new_document()
        assert self.app._editor_text is not None
        content = "Hello, **café**!\n[right]\n*More text*\n"
        self.app._editor_text.insert("1.0", content)

        with patch("scribble.app.filedialog.asksaveasfilename", return_value=str(destination)):
            self.app.save_as_document()

        saved_path = destination.with_suffix(".scrib")
        self.assertEqual(saved_path.read_bytes(), content.encode("utf-8"))
        self.assertEqual(self.app._document_path, saved_path)
        self.assertEqual(self._editor_value(), content)
        self.assertEqual(self.app._last_folder, saved_path.parent.resolve())

    def test_save_reuses_associated_path_and_saves_current_editor_contents(self) -> None:
        destination = Path(self.temp_dir.name) / "draft.scrib"
        self.app.new_document()
        assert self.app._editor_text is not None
        self.app._editor_text.insert("1.0", "first")
        with patch("scribble.app.filedialog.asksaveasfilename", return_value=str(destination)):
            self.app.save_document()

        self.app._editor_text.insert("end-1c", " update")
        with patch("scribble.app.filedialog.asksaveasfilename") as save_dialog:
            self.app.save_document()

        save_dialog.assert_not_called()
        self.assertEqual(destination.read_text(encoding="utf-8"), "first update")
        self.assertEqual(self.app._last_folder, destination.parent.resolve())

    def test_save_as_prefers_last_folder_and_keeps_associated_filename(self) -> None:
        associated_folder = Path(self.temp_dir.name) / "associated"
        remembered_folder = Path(self.temp_dir.name) / "remembered"
        associated_folder.mkdir()
        remembered_folder.mkdir()
        associated_path = associated_folder / "current.scrib"
        self.app.new_document()
        assert self.app._editor_text is not None
        self.app._editor_text.insert("1.0", "content")
        self.app._editor_path = associated_path
        self.app._document_path = associated_path
        self.app._last_folder = remembered_folder
        destination = Path(self.temp_dir.name) / "copy.scrib"

        with patch("scribble.app.filedialog.asksaveasfilename", return_value=str(destination)) as save_dialog:
            self.app.save_as_document()

        self.assertEqual(save_dialog.call_args.kwargs["initialdir"], str(remembered_folder))
        self.assertEqual(save_dialog.call_args.kwargs["initialfile"], associated_path.name)
        self.assertEqual(self.app._last_folder, destination.parent.resolve())

    def test_save_as_falls_back_to_associated_folder_if_last_folder_is_missing(self) -> None:
        associated_folder = Path(self.temp_dir.name) / "associated"
        associated_folder.mkdir()
        associated_path = associated_folder / "current.scrib"
        self.app.new_document()
        assert self.app._editor_text is not None
        self.app._editor_path = associated_path
        self.app._document_path = associated_path
        self.app._last_folder = Path(self.temp_dir.name) / "missing"
        destination = associated_folder / "copy.scrib"

        with patch("scribble.app.filedialog.asksaveasfilename", return_value=str(destination)) as save_dialog:
            self.app.save_as_document()

        self.assertEqual(save_dialog.call_args.kwargs["initialdir"], str(associated_folder))

    def test_load_populates_editor_and_preserves_original_line_endings_when_saved_unchanged(self) -> None:
        source = Path(self.temp_dir.name) / "loaded.scrib"
        original = "[right] **café**\r\n[pause 2]\r\n"
        source.write_bytes(original.encode("utf-8"))

        with patch("scribble.app.filedialog.askopenfilename", return_value=str(source)):
            self.app.load_document()

        self.assertEqual(self._editor_value(), original)
        self.assertEqual(self.app._last_folder, source.parent.resolve())
        self.assertIsNone(self.app._current_document)
        self.app.save_document()
        self.assertEqual(source.read_bytes(), original.encode("utf-8"))

    def test_load_dialog_uses_existing_last_folder_and_updates_it_on_success(self) -> None:
        previous_folder = Path(self.temp_dir.name) / "previous"
        selected_folder = Path(self.temp_dir.name) / "selected"
        previous_folder.mkdir()
        selected_folder.mkdir()
        source = selected_folder / "loaded.scrib"
        source.write_text("Loaded", encoding="utf-8")
        self.app._last_folder = previous_folder

        with patch("scribble.app.filedialog.askopenfilename", return_value=str(source)) as load_dialog:
            self.app.load_document()

        self.assertEqual(load_dialog.call_args.kwargs["initialdir"], str(previous_folder))
        self.assertEqual(self.app._last_folder, selected_folder.resolve())

    def test_load_dialog_omits_nonexistent_last_folder(self) -> None:
        source = Path(self.temp_dir.name) / "loaded.scrib"
        source.write_text("Loaded", encoding="utf-8")
        self.app._last_folder = Path(self.temp_dir.name) / "missing"

        with patch("scribble.app.filedialog.askopenfilename", return_value=str(source)) as load_dialog:
            self.app.load_document()

        self.assertNotIn("initialdir", load_dialog.call_args.kwargs)
        self.assertEqual(self.app._last_folder, source.parent.resolve())

    def test_loading_other_file_types_does_not_change_last_folder(self) -> None:
        previous_folder = Path(self.temp_dir.name)
        source = previous_folder / "notes.txt"
        source.write_text("Loaded", encoding="utf-8")
        self.app._last_folder = previous_folder

        with patch("scribble.app.filedialog.askopenfilename", return_value=str(source)):
            self.app.load_document()

        self.assertEqual(self.app._last_folder, previous_folder)

    def test_submit_loaded_text_starts_writing_and_keeps_its_path(self) -> None:
        source = Path(self.temp_dir.name) / "loaded.scrib"
        source.write_text("**Hello from a file**", encoding="utf-8")
        with patch("scribble.app.filedialog.askopenfilename", return_value=str(source)):
            self.app.load_document()

        assert self.app._editor_dialog is not None
        assert self.app._editor_text is not None
        self.app._submit_document(self.app._editor_dialog, self.app._editor_text)

        self.assertEqual(self.app._source_text, "**Hello from a file**")
        self.assertEqual(self.app._document_path, source)
        self.assertIsNone(self.app._editor_text)
        self.assertIsNotNone(self.app._current_document)

    def test_edit_reopens_and_reuses_the_last_submitted_typed_text(self) -> None:
        source_text = "[center] **Typed text**\n[pause 2]"
        self.assertEqual(self.app._file_menu.entrycget(1, "label"), "Edit")
        self.app.new_document()
        assert self.app._editor_dialog is not None
        assert self.app._editor_text is not None
        self.app._editor_text.insert("1.0", source_text)
        self.app._submit_document(self.app._editor_dialog, self.app._editor_text)

        self.app._file_menu.invoke(1)

        self.assertEqual(self._editor_value(), source_text)
        self.assertIsNone(self.app._editor_path)
        first_dialog = self.app._editor_dialog
        assert first_dialog is not None
        assert self.app._editor_text is not None
        self.app._editor_text.insert("end-1c", " updated")
        updated_text = source_text + " updated"
        self.app._submit_document(first_dialog, self.app._editor_text)

        self.app.edit_document()

        self.assertEqual(self._editor_value(), updated_text)
        self.assertEqual(self.app._source_text, updated_text)

    def test_edit_reopens_loaded_document_and_preserves_path_for_save(self) -> None:
        source = Path(self.temp_dir.name) / "loaded.scrib"
        original = "[right] **Loaded text**\n[pause 2]"
        source.write_bytes(original.encode("utf-8"))
        with patch("scribble.app.filedialog.askopenfilename", return_value=str(source)):
            self.app.load_document()

        assert self.app._editor_dialog is not None
        assert self.app._editor_text is not None
        self.app._submit_document(self.app._editor_dialog, self.app._editor_text)
        self.app.edit_document()

        self.assertEqual(self._editor_value(), original)
        self.assertEqual(self.app._editor_path, source)
        assert self.app._editor_text is not None
        self.app._editor_text.insert("end-1c", " updated")
        self.app.save_document()

        self.assertEqual(source.read_bytes(), (original + " updated").encode("utf-8"))
        self.assertEqual(self.app._document_path, source)

    def test_edit_opens_blank_without_prior_document_and_preserves_open_draft(self) -> None:
        self.app.edit_document()
        self.assertEqual(self._editor_value(), "")

        dialog = self.app._editor_dialog
        text_widget = self.app._editor_text
        assert dialog is not None
        assert text_widget is not None
        text_widget.insert("1.0", "unsaved draft")
        self.app.edit_document()

        self.assertIs(self.app._editor_dialog, dialog)
        self.assertIs(self.app._editor_text, text_widget)
        self.assertEqual(self._editor_value(), "unsaved draft")

    def test_canceling_reopened_editor_keeps_current_board(self) -> None:
        self.app._source_text = "Existing source"
        self.app.start_document("Existing source")
        current_layout = self.app._current_layout
        self.app.edit_document()
        self.app._close_document_editor()

        self.assertIs(self.app._current_layout, current_layout)

    def test_save_as_always_prompts_even_when_a_path_is_associated(self) -> None:
        first_path = Path(self.temp_dir.name) / "first.scrib"
        second_path = Path(self.temp_dir.name) / "second.scrib"
        self.app.new_document()
        assert self.app._editor_text is not None
        self.app._editor_text.insert("1.0", "saved")
        with patch("scribble.app.filedialog.asksaveasfilename", return_value=str(first_path)):
            self.app.save_document()

        with patch("scribble.app.filedialog.asksaveasfilename", return_value=str(second_path)) as save_dialog:
            self.app.save_as_document()

        save_dialog.assert_called_once()
        self.assertEqual(self.app._document_path, second_path)
        self.assertTrue(second_path.exists())

    def test_blank_and_whitespace_documents_can_be_saved(self) -> None:
        blank_path = Path(self.temp_dir.name) / "blank.scrib"
        whitespace_path = Path(self.temp_dir.name) / "whitespace.scrib"
        self.app.new_document()

        with patch("scribble.app.filedialog.asksaveasfilename", return_value=str(blank_path)):
            self.app.save_document()
        self.assertEqual(blank_path.read_bytes(), b"")

        assert self.app._editor_text is not None
        self.app._editor_text.insert("1.0", " \n\t ")
        with patch("scribble.app.filedialog.asksaveasfilename", return_value=str(whitespace_path)):
            self.app.save_as_document()
        self.assertEqual(whitespace_path.read_bytes(), " \n\t ".encode("utf-8"))

    def test_failed_save_keeps_the_existing_path_and_reports_an_error(self) -> None:
        destination = Path(self.temp_dir.name) / "cannot-write.scrib"
        destination.mkdir()
        previous_folder = Path(self.temp_dir.name) / "previous"
        self.app._last_folder = previous_folder
        self.app.new_document()
        assert self.app._editor_text is not None
        self.app._editor_text.insert("1.0", "draft")

        with (
            patch("scribble.app.filedialog.asksaveasfilename", return_value=str(destination)),
            patch("scribble.app.messagebox.showerror") as show_error,
        ):
            self.app.save_document()

        show_error.assert_called_once()
        self.assertIsNone(self.app._document_path)
        self.assertIsNone(self.app._editor_path)
        self.assertEqual(self._editor_value(), "draft")
        self.assertEqual(self.app._last_folder, previous_folder)

    def test_canceling_load_does_not_replace_open_editor(self) -> None:
        previous_folder = Path(self.temp_dir.name)
        self.app._last_folder = previous_folder
        self.app.new_document()
        assert self.app._editor_text is not None
        self.app._editor_text.insert("1.0", "keep this draft")

        with patch("scribble.app.filedialog.askopenfilename", return_value=""):
            self.app.load_document()

        self.assertEqual(self._editor_value(), "keep this draft")
        self.assertEqual(self.app._last_folder, previous_folder)

    def test_load_error_reports_failure_without_replacing_editor(self) -> None:
        previous_folder = Path(self.temp_dir.name)
        self.app._last_folder = previous_folder
        self.app.new_document()
        assert self.app._editor_text is not None
        self.app._editor_text.insert("1.0", "keep this draft")

        with (
            patch("scribble.app.filedialog.askopenfilename", return_value=str(Path(self.temp_dir.name) / "missing.scrib")),
            patch("scribble.app.messagebox.showerror") as show_error,
        ):
            self.app.load_document()

        show_error.assert_called_once()
        self.assertEqual(self._editor_value(), "keep this draft")
        self.assertEqual(self.app._last_folder, previous_folder)

    def test_canceling_editor_keeps_board_document_unchanged(self) -> None:
        self.app.start_document("Existing board text")
        current_layout = self.app._current_layout
        self.app.new_document()
        self.app._close_document_editor()

        self.assertIs(self.app._current_layout, current_layout)


if __name__ == "__main__":
    unittest.main()