import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import imageio_ffmpeg
from PIL import Image

from scribble.export import animation_frames, export_animation_mp4
from scribble.layout import layout_text


class AnimationExportTests(unittest.TestCase):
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