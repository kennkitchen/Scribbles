import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import imageio_ffmpeg
from PIL import Image

from scribble.animation import ANIMATION_DELAY_MS, ANIMATION_STEPS_PER_SEGMENT
from scribble.export import (
    VIDEO_ASPECT_RATIOS,
    _load_hand_image,
    _plan_stage_placements,
    animation_frames,
    export_animation_mp4,
)
from scribble.layout import layout_document, layout_text
from scribble.style import HAND_IMAGE


class AnimationExportTests(unittest.TestCase):
    def test_preview_directive_display_does_not_change_export_frames(self) -> None:
        source = "A\n[pan right] [center]B[pause 2]"
        without_preview_directives = layout_document(source, max_width=300, left=20, top=20)
        with_preview_directives = layout_document(source, max_width=300, left=20, top=20, show_directives=True)

        original_frames = list(
            animation_frames(
                without_preview_directives,
                (360, 240),
                show_hand=False,
                zoom_out_at_end=False,
            )
        )
        directive_frames = list(
            animation_frames(
                with_preview_directives,
                (360, 240),
                show_hand=False,
                zoom_out_at_end=False,
            )
        )

        self.assertEqual([frame.tobytes() for frame in original_frames], [frame.tobytes() for frame in directive_frames])

    def test_hand_image_is_loaded_from_the_assets_directory(self) -> None:
        self.assertEqual(HAND_IMAGE.parent.name, "assets")
        self.assertTrue(HAND_IMAGE.is_file())
        hand = _load_hand_image()
        self.assertGreater(hand.width, 0)
        self.assertGreater(hand.height, 0)

    def test_alignment_is_visible_in_regular_and_staged_export_frames(self) -> None:
        regular_frames = {
            alignment: list(
                animation_frames(
                    layout_text(f"[{alignment}]A", max_width=160, left=20, top=20),
                    (240, 180),
                    show_hand=False,
                    zoom_out_at_end=False,
                )
            )
            for alignment in ("left", "center", "right")
        }

        def ink_bounds(frame: Image.Image) -> tuple[int, int, int, int]:
            ink = [
                (x, y)
                for y in range(frame.height)
                for x in range(frame.width)
                if all(channel < 100 for channel in frame.getpixel((x, y)))
            ]
            return (
                min(x for x, _ in ink),
                min(y for _, y in ink),
                max(x for x, _ in ink) + 1,
                max(y for _, y in ink) + 1,
            )

        left_bounds = ink_bounds(regular_frames["left"][-1])
        center_bounds = ink_bounds(regular_frames["center"][-1])
        right_bounds = ink_bounds(regular_frames["right"][-1])
        self.assertLess(left_bounds[0], center_bounds[0])
        self.assertLess(center_bounds[0], right_bounds[0])
        self.assertAlmostEqual(right_bounds[2], 180, delta=2)

        centered = layout_document("[center]A\n[pan right]\n[right]B", max_width=160, left=20, top=20)
        left_aligned = layout_document("A\n[pan right]\n[right]B", max_width=160, left=20, top=20)
        centered_frames = list(
            animation_frames(centered, (240, 180), show_hand=False, zoom_out_at_end=False)
        )
        left_aligned_frames = list(
            animation_frames(left_aligned, (240, 180), show_hand=False, zoom_out_at_end=False)
        )
        self.assertTrue(
            any(left.tobytes() != right.tobytes() for left, right in zip(centered_frames, left_aligned_frames))
        )

    def test_selected_font_is_used_in_exported_animation_frames(self) -> None:
        frames = {
            font_name: list(
                animation_frames(
                    layout_document("A", max_width=180, left=20, top=20, font_name=font_name),
                    (240, 180),
                    show_hand=False,
                    zoom_out_at_end=False,
                )
            )
            for font_name in ("Architects Daughter", "Handlee")
        }

        self.assertNotEqual(frames["Architects Daughter"][-1].tobytes(), frames["Handlee"][-1].tobytes())

    def test_code_font_is_used_in_regular_and_staged_export_frames(self) -> None:
        regular_frames = {
            name: list(
                animation_frames(
                    layout_text(text, max_width=300, left=20, top=20),
                    (360, 240),
                    show_hand=False,
                    zoom_out_at_end=False,
                )
            )
            for name, text in (
                ("code", "A[code]R[/code]B"),
                ("plain", "ARB"),
            )
        }
        staged_frames = {
            name: list(
                animation_frames(
                    layout_document(text, max_width=300, left=20, top=20),
                    (360, 240),
                    show_hand=False,
                    zoom_out_at_end=False,
                )
            )
            for name, text in (
                ("code", "[code]R[/code]\n[pan right]\n[code]B[/code]"),
                ("plain", "R\n[pan right] B"),
            )
        }

        self.assertNotEqual(regular_frames["code"][-1].tobytes(), regular_frames["plain"][-1].tobytes())
        self.assertNotEqual(staged_frames["code"][-1].tobytes(), staged_frames["plain"][-1].tobytes())

    def test_code_borders_are_rendered_in_regular_and_staged_frames(self) -> None:
        regular_layout = layout_text("[code]R[/code]", max_width=180, left=30, top=30)
        regular_frames = list(
            animation_frames(
                regular_layout,
                (240, 180),
                show_hand=False,
                zoom_out_at_end=False,
            )
        )
        left, top, right, _bottom = regular_layout.code_regions[0].bounds
        border_pixel = (round((left + right) / 2), round(top))
        self.assertEqual(regular_frames[0].getpixel(border_pixel)[:3], (251, 252, 253))
        self.assertEqual(regular_frames[-1].getpixel(border_pixel), (0, 0, 0))

        staged_document = layout_document(
            "[code]R[/code]\n[pan right]\n[code]B[/code]",
            max_width=180,
            left=30,
            top=30,
        )
        staged_frames = list(
            animation_frames(
                staged_document,
                (240, 180),
                show_hand=False,
            )
        )
        self.assertIn((0, 0, 0), staged_frames[-1].get_flattened_data())

    def test_stage_direction_pans_to_blank_space_and_finally_fits_all_blocks(self) -> None:
        document = layout_document("A\n[pan right]\nB", max_width=180, left=20, top=20)
        transparent_hand = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
        frames = list(animation_frames(document, (240, 180), hand_image=transparent_hand))

        def ink_bounds(frame: Image.Image) -> tuple[int, int, int, int] | None:
            ink = [
                (x, y)
                for y in range(frame.height)
                for x in range(frame.width)
                if all(channel < 100 for channel in frame.getpixel((x, y)))
            ]
            if not ink:
                return None
            return (
                min(x for x, _ in ink),
                min(y for _, y in ink),
                max(x for x, _ in ink) + 1,
                max(y for _, y in ink) + 1,
            )

        self.assertTrue(any(ink_bounds(frame) is None for frame in frames[10:-20]))
        final_bounds = ink_bounds(frames[-1])
        self.assertIsNotNone(final_bounds)
        assert final_bounds is not None
        self.assertGreater(final_bounds[2] - final_bounds[0], 100)
        self.assertGreater(final_bounds[0], 0)
        self.assertLess(final_bounds[2], frames[-1].width)

    def test_zoom_out_at_end_can_be_disabled_after_the_last_stage(self) -> None:
        document = layout_document("A\n[pan right] B", max_width=180, left=20, top=20)
        transparent_hand = Image.new("RGBA", (8, 8), (0, 0, 0, 0))

        zoomed_frames = list(animation_frames(document, (240, 180), hand_image=transparent_hand))
        final_stage_frames = list(
            animation_frames(document, (240, 180), hand_image=transparent_hand, zoom_out_at_end=False)
        )

        def ink_bounds(frame: Image.Image) -> tuple[int, int, int, int] | None:
            ink = [
                (x, y)
                for y in range(frame.height)
                for x in range(frame.width)
                if all(channel < 100 for channel in frame.getpixel((x, y)))
            ]
            if not ink:
                return None
            return (
                min(x for x, _ in ink),
                min(y for _, y in ink),
                max(x for x, _ in ink) + 1,
                max(y for _, y in ink) + 1,
            )

        zoomed_bounds = ink_bounds(zoomed_frames[-1])
        final_stage_bounds = ink_bounds(final_stage_frames[-1])
        self.assertIsNotNone(zoomed_bounds)
        self.assertIsNotNone(final_stage_bounds)
        assert zoomed_bounds is not None and final_stage_bounds is not None
        self.assertGreater(zoomed_bounds[2] - zoomed_bounds[0], 100)
        self.assertLess(final_stage_bounds[2] - final_stage_bounds[0], 100)
        self.assertLess(len(final_stage_frames), len(zoomed_frames))

    def test_zoom_disabled_regular_replay_clamps_non_aligned_final_frame(self) -> None:
        layout = layout_text("A", max_width=200, left=20, top=20)
        fps = 7
        writing_ticks = len(layout.strokes) * ANIMATION_STEPS_PER_SEGMENT
        writing_end = writing_ticks * ANIMATION_DELAY_MS / 1000
        final_frame_index = math.ceil(writing_end * fps)
        self.assertNotEqual(writing_end * fps, final_frame_index)

        default_frames = list(animation_frames(layout, (160, 120), fps=fps, show_hand=False))
        final_frames = list(
            animation_frames(layout, (160, 120), fps=fps, show_hand=False, zoom_out_at_end=False)
        )
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
        hand_frames = list(
            animation_frames(layout, (160, 120), fps=fps, hand_image=hand, zoom_out_at_end=False)
        )

        self.assertEqual(len(final_frames), final_frame_index + 1)
        self.assertEqual(final_frames[-1].tobytes(), default_frames[final_frame_index].tobytes())
        self.assertEqual(len(hand_frames), len(final_frames))

    def test_zoom_disabled_staged_replay_includes_final_pause(self) -> None:
        document = layout_document("A[pause 2]B", max_width=180, left=20, top=20)
        fps = 7
        writing_ticks = sum(len(block.layout.strokes) for block in document.blocks) * ANIMATION_STEPS_PER_SEGMENT
        pause_seconds = sum(pause.seconds for block in document.blocks for pause in block.pauses)
        writing_end = writing_ticks * ANIMATION_DELAY_MS / 1000 + pause_seconds
        final_frame_index = math.ceil(writing_end * fps)

        default_frames = list(animation_frames(document, (160, 120), fps=fps, show_hand=False))
        final_frames = list(
            animation_frames(document, (160, 120), fps=fps, show_hand=False, zoom_out_at_end=False)
        )

        self.assertEqual(len(final_frames), final_frame_index + 1)
        self.assertEqual(final_frames[-1].tobytes(), default_frames[final_frame_index].tobytes())

    def test_extra_seconds_hold_the_final_regular_view_with_or_without_zoom_and_hand(self) -> None:
        layout = layout_text("A", max_width=200, left=20, top=20)
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
        fps = 7

        for zoom_out_at_end in (False, True):
            for show_hand in (False, True):
                with self.subTest(zoom_out_at_end=zoom_out_at_end, show_hand=show_hand):
                    settings = {
                        "fps": fps,
                        "hand_image": hand,
                        "show_hand": show_hand,
                        "zoom_out_at_end": zoom_out_at_end,
                    }
                    frames = list(animation_frames(layout, (160, 120), **settings))
                    held_frames = list(
                        animation_frames(layout, (160, 120), extra_seconds_at_end=2, **settings)
                    )

                    self.assertEqual(len(held_frames), len(frames) + 2 * fps)
                    self.assertTrue(
                        all(frame.tobytes() == frames[-1].tobytes() for frame in held_frames[-2 * fps :])
                    )

    def test_extra_seconds_hold_the_final_staged_view_with_or_without_zoom_and_hand(self) -> None:
        document = layout_document("A\n[pan right] B[pause 1]", max_width=180, left=20, top=20)
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
        fps = 5

        for zoom_out_at_end in (False, True):
            for show_hand in (False, True):
                with self.subTest(zoom_out_at_end=zoom_out_at_end, show_hand=show_hand):
                    settings = {
                        "fps": fps,
                        "hand_image": hand,
                        "show_hand": show_hand,
                        "zoom_out_at_end": zoom_out_at_end,
                    }
                    frames = list(animation_frames(document, (160, 120), **settings))
                    held_frames = list(
                        animation_frames(document, (160, 120), extra_seconds_at_end=1, **settings)
                    )

                    self.assertEqual(len(held_frames), len(frames) + fps)
                    self.assertTrue(
                        all(frame.tobytes() == frames[-1].tobytes() for frame in held_frames[-fps:])
                    )

    def test_extra_seconds_at_end_must_be_an_integer_from_zero_to_nine(self) -> None:
        layout = layout_text("A", max_width=200)
        for invalid_value in (-1, 10, 1.5, True):
            with self.subTest(invalid_value=invalid_value):
                with self.assertRaisesRegex(ValueError, "integer from 0 to 9"):
                    list(animation_frames(layout, (160, 120), extra_seconds_at_end=invalid_value))
                with self.assertRaisesRegex(ValueError, "integer from 0 to 9"):
                    export_animation_mp4(
                        layout,
                        (160, 120),
                        "unused.mp4",
                        extra_seconds_at_end=invalid_value,
                    )

    def test_zoom_disabled_setting_shortens_encoded_staged_video(self) -> None:
        document = layout_document("A\n[pan right] B", max_width=120, left=12, top=12)
        with tempfile.TemporaryDirectory() as directory:
            zoomed_path = Path(directory) / "zoomed.mp4"
            final_stage_path = Path(directory) / "final-stage.mp4"
            export_animation_mp4(document, (160, 120), zoomed_path, show_hand=False)
            export_animation_mp4(
                document,
                (160, 120),
                final_stage_path,
                show_hand=False,
                zoom_out_at_end=False,
            )

            def frame_count(path: Path) -> int:
                reader = imageio_ffmpeg.read_frames(str(path))
                try:
                    next(reader)
                    return sum(1 for _ in reader)
                finally:
                    reader.close()

            self.assertLess(frame_count(final_stage_path), frame_count(zoomed_path))

    def test_all_directions_find_blank_destinations_and_long_blocks_follow_vertically(self) -> None:
        document = layout_document(
            "A\n[pan right] B\n[pan down] C\n[pan left] D\n[pan up] E",
            max_width=180,
            left=20,
            top=20,
        )
        placements = _plan_stage_placements(document, (240, 180))

        self.assertGreater(placements[1].camera[0], placements[0].camera[0])
        self.assertGreater(placements[2].camera[1], placements[1].camera_after_writing[1])
        self.assertLess(placements[3].camera[0], placements[2].camera[0])
        self.assertLess(placements[4].camera[1], placements[3].camera[1])

        occupied: list[tuple[float, float, float, float]] = []
        for placement in placements:
            if occupied:
                viewport = (
                    placement.camera[0],
                    placement.camera[1],
                    placement.camera[0] + 240,
                    placement.camera[1] + 180,
                )
                self.assertFalse(
                    any(
                        left < viewport[2] and right > viewport[0] and top < viewport[3] and bottom > viewport[1]
                        for left, top, right, bottom in occupied
                    )
                )
            for glyph in placement.block.layout.glyphs:
                bounds = glyph.image.getchannel("A").getbbox()
                if bounds is not None:
                    left, top, right, bottom = bounds
                    occupied.append(
                        (
                            placement.origin[0] + glyph.x + left,
                            placement.origin[1] + glyph.y + top,
                            placement.origin[0] + glyph.x + right,
                            placement.origin[1] + glyph.y + bottom,
                        )
                    )

        long_document = layout_document("A\n" * 20 + "A\n[pan right] B", max_width=180, left=20, top=20)
        long_placements = _plan_stage_placements(long_document, (240, 180))
        self.assertGreater(long_placements[0].camera_after_writing[1], long_placements[0].camera[1])

    def test_stage_document_encodes_as_decodable_mp4(self) -> None:
        document = layout_document("A\n[pan right] B", max_width=120, left=12, top=12)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "stages.mp4"
            export_animation_mp4(document, (160, 120), destination)

            reader = imageio_ffmpeg.read_frames(str(destination))
            try:
                metadata = next(reader)
                frame = next(reader)
            finally:
                reader.close()
            self.assertEqual(metadata["size"], (160, 120))
            self.assertEqual(len(frame), 160 * 120 * 3)

    def test_document_without_stage_cues_keeps_the_regular_replay(self) -> None:
        document = layout_document("A", max_width=200, left=20, top=20)
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))

        document_frames = list(animation_frames(document, (160, 120), hand_image=hand))
        layout_frames = list(animation_frames(document.preview, (160, 120), hand_image=hand))

        self.assertFalse(document.has_stage_directions)
        self.assertEqual([frame.tobytes() for frame in document_frames], [frame.tobytes() for frame in layout_frames])

    def test_hidden_hand_frames_match_transparent_hand_for_regular_and_staged_documents(self) -> None:
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
        transparent_hand = Image.new("RGBA", hand.size, (0, 0, 0, 0))
        layouts = (
            layout_text("A", max_width=200, left=20, top=20),
            layout_document("A\n[pan right] B", max_width=180, left=20, top=20),
        )

        with patch("scribble.export._load_hand_image", side_effect=AssertionError("hand should not be loaded")):
            for layout in layouts:
                hidden_frames = list(animation_frames(layout, (160, 120), hand_image=hand, show_hand=False))
                transparent_frames = list(animation_frames(layout, (160, 120), hand_image=transparent_hand))

                self.assertEqual(
                    [frame.tobytes() for frame in hidden_frames],
                    [frame.tobytes() for frame in transparent_frames],
                )

    def test_hand_is_shown_by_default_in_export_frames(self) -> None:
        layout = layout_text("A", max_width=200, left=20, top=20)
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))

        with patch("scribble.export._load_hand_image", return_value=hand) as load_hand:
            first_frame = next(animation_frames(layout, (160, 120)))

        load_hand.assert_called_once()
        self.assertTrue(
            any(
                first_frame.getpixel((x, y)) == (255, 0, 0)
                for y in range(first_frame.height)
                for x in range(first_frame.width)
            )
        )

    def test_preview_and_export_reveal_styled_glyph_images(self) -> None:
        regular = layout_text("A", max_width=200, left=20, top=20)
        bold = layout_text("**A**", max_width=200, left=20, top=20)
        italic = layout_text("_A_", max_width=200, left=20, top=20)
        transparent_hand = Image.new("RGBA", (8, 8), (0, 0, 0, 0))

        regular_frame = list(animation_frames(regular, (160, 120), hand_image=transparent_hand))[-1]
        bold_frame = list(animation_frames(bold, (160, 120), hand_image=transparent_hand))[-1]
        italic_frame = list(animation_frames(italic, (160, 120), hand_image=transparent_hand))[-1]

        self.assertNotEqual(regular_frame.tobytes(), bold_frame.tobytes())
        self.assertNotEqual(regular_frame.tobytes(), italic_frame.tobytes())

    def test_direction_cue_without_text_does_not_export(self) -> None:
        document = layout_document("[pan right]", max_width=200)

        self.assertEqual(document.preview.glyphs, ())
        with self.assertRaisesRegex(ValueError, "There is no writing"):
            list(animation_frames(document, (160, 120)))

    def test_pause_only_document_does_not_export(self) -> None:
        document = layout_document("[pause 2]", max_width=200)

        self.assertEqual(document.preview.glyphs, ())
        with self.assertRaisesRegex(ValueError, "There is no writing"):
            list(animation_frames(document, (160, 120)))

    def test_pause_holds_the_same_frame_then_resumes_writing(self) -> None:
        document = layout_document("*A[pause 2]B*", max_width=200, left=20, top=20)
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
        frames = list(animation_frames(document, (160, 120), fps=10, hand_image=hand))

        self.assertEqual(frames[2].tobytes(), frames[20].tobytes())
        self.assertNotEqual(frames[20].tobytes(), frames[22].tobytes())

    def test_pause_before_direction_cue_happens_before_the_pan(self) -> None:
        document = layout_document("A\n[pause 2]\n[pan right]B", max_width=180, left=20, top=20)
        placements = _plan_stage_placements(document, (240, 180))
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
        frames = list(animation_frames(document, (240, 180), fps=10, hand_image=hand))

        self.assertEqual(frames[20].tobytes(), frames[21].tobytes())
        self.assertNotEqual(frames[21].tobytes(), frames[22].tobytes())
        self.assertNotEqual(placements[0].camera, placements[1].camera)

    def test_pause_is_included_in_encoded_video_duration(self) -> None:
        document = layout_document("A[pause 2]B", max_width=120, left=12, top=12)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "paused.mp4"
            export_animation_mp4(document, (160, 120), destination)

            reader = imageio_ffmpeg.read_frames(str(destination))
            try:
                metadata = next(reader)
                frame_count = sum(1 for _ in reader)
            finally:
                reader.close()

        self.assertGreaterEqual(frame_count / metadata["fps"], 2.0)

    def test_extra_seconds_are_included_in_encoded_video_duration(self) -> None:
        layout = layout_text("A", max_width=120, left=12, top=12)
        fps = 7
        expected_frame_count = len(
            list(animation_frames(layout, (160, 120), fps=fps, show_hand=False, extra_seconds_at_end=2))
        )
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "extra-hold.mp4"
            export_animation_mp4(
                layout,
                (160, 120),
                destination,
                fps=fps,
                show_hand=False,
                extra_seconds_at_end=2,
            )

            reader = imageio_ffmpeg.read_frames(str(destination))
            try:
                metadata = next(reader)
                frame_count = sum(1 for _ in reader)
            finally:
                reader.close()

        self.assertEqual(frame_count, expected_frame_count)
        self.assertEqual(metadata["fps"], fps)

    def test_frames_reveal_text_then_park_the_hand_in_the_bottom_right(self) -> None:
        layout = layout_text("A", max_width=300, left=20, top=20)
        hand = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
        frames = list(animation_frames(layout, (241, 181), hand_image=hand, hand_tip=(2, 3)))

        self.assertGreater(len(frames), 10)
        self.assertTrue(all(frame.mode == "RGB" for frame in frames))
        self.assertTrue(all(frame.size == (242, 182) for frame in frames))

        def red_hand_top(frame: Image.Image) -> int:
            return min(
                y
                for y in range(frame.height)
                for x in range(frame.width)
                if frame.getpixel((x, y))[0] > 240 and frame.getpixel((x, y))[1] < 10
            )

        self.assertIn(red_hand_top(frames[2]) - red_hand_top(frames[0]), (2, 3))

        first_pixels = frames[0].load()
        final_pixels = frames[-1].load()
        first_ink_pixels = sum(
            first_pixels[x, y][0] < 100
            for y in range(frames[0].height)
            for x in range(frames[0].width)
        )
        final_ink_pixels = sum(
            final_pixels[x, y][0] < 100
            for y in range(frames[-1].height)
            for x in range(frames[-1].width)
        )
        self.assertGreater(final_ink_pixels, first_ink_pixels)

        red_pixels = [
            (x, y)
            for y in range(frames[-1].height)
            for x in range(frames[-1].width)
            if frames[-1].getpixel((x, y))[0] > 240 and frames[-1].getpixel((x, y))[1] < 10
        ]
        self.assertEqual(max(x for x, _ in red_pixels) + 1, 242 - 12)
        self.assertEqual(max(y for _, y in red_pixels) + 1, 182 - 12)

    def test_export_encodes_a_decodable_mp4(self) -> None:
        layout = layout_text("A", max_width=200)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "writing.mp4"
            export_animation_mp4(layout, (160, 120), destination)

            self.assertTrue(destination.is_file())
            self.assertGreater(destination.stat().st_size, 1000)
            reader = imageio_ffmpeg.read_frames(str(destination))
            try:
                metadata = next(reader)
                frame = next(reader)
            finally:
                reader.close()
            self.assertEqual(metadata["size"], (160, 120))
            self.assertEqual(len(frame), 160 * 120 * 3)

    def test_hidden_hand_export_encodes_without_loading_or_rendering_hand(self) -> None:
        layout = layout_text("A", max_width=200, left=20, top=20)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "no-hand.mp4"
            with patch("scribble.export._load_hand_image", side_effect=AssertionError("hand should not be loaded")):
                export_animation_mp4(layout, (160, 120), destination, show_hand=False)

            reader = imageio_ffmpeg.read_frames(str(destination))
            try:
                metadata = next(reader)
                frame = next(reader)
            finally:
                reader.close()

        self.assertEqual(metadata["size"], (160, 120))
        self.assertEqual(len(frame), 160 * 120 * 3)
        pixels = [tuple(frame[index : index + 3]) for index in range(0, len(frame), 3)]
        self.assertFalse(any(red > 200 and green < 80 and blue < 80 for red, green, blue in pixels))

    def test_aspect_ratio_frames_are_even_sized_and_contain_the_canvas(self) -> None:
        layout = layout_text("A", max_width=200, left=20, top=20)
        for aspect_ratio, (ratio_width, ratio_height) in VIDEO_ASPECT_RATIOS.items():
            for size in ((161, 121), (121, 161), (1, 1)):
                with self.subTest(aspect_ratio=aspect_ratio, size=size):
                    frame = next(animation_frames(layout, size, show_hand=False, aspect_ratio=aspect_ratio))
                    self.assertEqual(frame.width % 2, 0)
                    self.assertEqual(frame.height % 2, 0)
                    self.assertGreaterEqual(frame.width, max(2, size[0] + size[0] % 2))
                    self.assertGreaterEqual(frame.height, max(2, size[1] + size[1] % 2))
                    self.assertEqual(frame.width * ratio_height, frame.height * ratio_width)

    def test_selected_aspect_ratio_controls_regular_and_staged_text_alignment(self) -> None:
        def ink_bounds(frame: Image.Image) -> tuple[int, int, int, int]:
            ink = [
                (x, y)
                for y in range(frame.height)
                for x in range(frame.width)
                if all(channel < 100 for channel in frame.getpixel((x, y)))
            ]
            return (
                min(x for x, _ in ink),
                min(y for _, y in ink),
                max(x for x, _ in ink) + 1,
                max(y for _, y in ink) + 1,
            )

        for aspect_ratio in VIDEO_ASPECT_RATIOS:
            for alignment in ("center", "right"):
                layout = layout_text(f"[{alignment}]A", max_width=100, left=20, top=20)
                frame = list(
                    animation_frames(
                        layout,
                        (160, 100),
                        show_hand=False,
                        zoom_out_at_end=False,
                        aspect_ratio=aspect_ratio,
                    )
                )[-1]
                bounds = ink_bounds(frame)
                if alignment == "center":
                    self.assertAlmostEqual((bounds[0] + bounds[2]) / 2, frame.width / 2, delta=2)
                else:
                    self.assertAlmostEqual(bounds[2], frame.width - 20, delta=2)

            document = layout_document(
                "[center]A[pause 1]\n[pan right][right]B",
                max_width=100,
                left=20,
                top=20,
            )
            frames = list(
                animation_frames(
                    document,
                    (160, 100),
                    fps=10,
                    show_hand=False,
                    zoom_out_at_end=False,
                    aspect_ratio=aspect_ratio,
                )
            )
            center_bounds = ink_bounds(frames[5])
            last_bounds = ink_bounds(frames[-1])
            self.assertAlmostEqual((center_bounds[0] + center_bounds[2]) / 2, frames[5].width / 2, delta=2)
            self.assertEqual(frames[5].tobytes(), frames[10].tobytes())
            self.assertAlmostEqual(last_bounds[2], frames[-1].width - 20, delta=2)

    def test_encoded_aspect_ratio_video_keeps_centered_text_in_the_video_center(self) -> None:
        layout = layout_text("[center]A", max_width=100, left=20, top=20)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "centered.mp4"
            export_animation_mp4(
                layout,
                (160, 100),
                destination,
                fps=10,
                show_hand=False,
                zoom_out_at_end=False,
                aspect_ratio="16:9",
            )

            reader = imageio_ffmpeg.read_frames(str(destination))
            try:
                metadata = next(reader)
                frame_data = None
                for frame_data in reader:
                    pass
            finally:
                reader.close()

        self.assertIsNotNone(frame_data)
        assert frame_data is not None
        frame = Image.frombytes("RGB", metadata["size"], frame_data)
        ink = [
            (x, y)
            for y in range(frame.height)
            for x in range(frame.width)
            if all(channel < 100 for channel in frame.getpixel((x, y)))
        ]
        self.assertEqual(frame.width * 9, frame.height * 16)
        self.assertAlmostEqual((min(x for x, _ in ink) + max(x for x, _ in ink) + 1) / 2, frame.width / 2, delta=2)

    def test_code_border_survives_mp4_encoding(self) -> None:
        layout = layout_text("[code]R[/code]", max_width=180, left=30, top=30)
        left, top, right, _bottom = layout.code_regions[0].bounds
        border_pixel = (round((left + right) / 2), round(top))

        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "code-border.mp4"
            export_animation_mp4(
                layout,
                (240, 180),
                destination,
                fps=2,
                show_hand=False,
                zoom_out_at_end=False,
            )

            reader = imageio_ffmpeg.read_frames(str(destination))
            try:
                metadata = next(reader)
                frame_data = None
                for frame_data in reader:
                    pass
            finally:
                reader.close()

        self.assertIsNotNone(frame_data)
        assert frame_data is not None
        frame = Image.frombytes("RGB", metadata["size"], frame_data)
        self.assertTrue(all(channel < 100 for channel in frame.getpixel(border_pixel)))

    def test_aspect_ratio_is_encoded_for_regular_and_staged_documents(self) -> None:
        layouts = (
            layout_text("A", max_width=200, left=12, top=12),
            layout_document("A\n[pan right] B", max_width=120, left=12, top=12),
        )
        cases = (
            (layouts[0], "16:9", False, True),
            (layouts[1], "16:9", True, False),
            (layouts[0], "4:3", True, False),
            (layouts[1], "4:3", False, True),
        )
        with tempfile.TemporaryDirectory() as directory:
            for index, (layout, aspect_ratio, show_hand, zoom_out_at_end) in enumerate(cases):
                with self.subTest(aspect_ratio=aspect_ratio, staged=isinstance(layout, type(layouts[1]))):
                    destination = Path(directory) / f"aspect-{index}.mp4"
                    export_animation_mp4(
                        layout,
                        (161, 121),
                        destination,
                        fps=2,
                        show_hand=show_hand,
                        zoom_out_at_end=zoom_out_at_end,
                        aspect_ratio=aspect_ratio,
                    )

                    reader = imageio_ffmpeg.read_frames(str(destination))
                    try:
                        metadata = next(reader)
                        next(reader)
                    finally:
                        reader.close()

                    width, height = metadata["size"]
                    ratio_width, ratio_height = VIDEO_ASPECT_RATIOS[aspect_ratio]
                    self.assertEqual(width * ratio_height, height * ratio_width)
                    self.assertGreaterEqual(width, 162)
                    self.assertGreaterEqual(height, 122)

    def test_unsupported_aspect_ratio_is_rejected_without_replacing_destination(self) -> None:
        layout = layout_text("A", max_width=200)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "writing.mp4"
            destination.write_bytes(b"existing video")
            with self.assertRaisesRegex(ValueError, "16:9, 4:3"):
                next(animation_frames(layout, (160, 120), aspect_ratio="5:4"))
            with self.assertRaisesRegex(ValueError, "16:9, 4:3"):
                export_animation_mp4(layout, (160, 120), destination, aspect_ratio="5:4")

            self.assertEqual(destination.read_bytes(), b"existing video")
            self.assertEqual(list(Path(directory).iterdir()), [destination])

    def test_failed_encoding_does_not_replace_an_existing_destination(self) -> None:
        layout = layout_text("A", max_width=200)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "writing.mp4"
            destination.write_bytes(b"existing video")
            with patch("scribble.export._encode_frames", side_effect=RuntimeError("encoder failure")):
                with self.assertRaisesRegex(RuntimeError, "encoder failure"):
                    export_animation_mp4(layout, (160, 120), destination)

            self.assertEqual(destination.read_bytes(), b"existing video")
            self.assertEqual(list(Path(directory).iterdir()), [destination])


if __name__ == "__main__":
    unittest.main()