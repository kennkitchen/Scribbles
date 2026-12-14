from collections.abc import Iterator
import math
from pathlib import Path
import subprocess
import tempfile

import imageio_ffmpeg
from PIL import Image

from .animation import ANIMATION_DELAY_MS, ANIMATION_STEPS_PER_SEGMENT, hand_bounce_offset
from .layout import TextLayout
from .style import (
    BOARD_COLOR,
    HAND_IMAGE,
    HAND_PARK_DELAY_MS,
    HAND_PARK_MARGIN,
    HAND_PARK_STEPS,
    HAND_SCALE,
    HAND_TIP,
)


_FRAME_RATE = 30
_END_HOLD_SECONDS = 0.75


def _load_hand_image() -> Image.Image:
    with Image.open(HAND_IMAGE) as image:
        image = image.convert("RGBA")
        size = (max(1, image.width // HAND_SCALE), max(1, image.height // HAND_SCALE))
        return image.resize(size, Image.Resampling.LANCZOS)


def _composite_clipped(destination: Image.Image, source: Image.Image, position: tuple[int, int]) -> None:
    x, y = position
    left = max(0, x)
    top = max(0, y)
    right = min(destination.width, x + source.width)
    bottom = min(destination.height, y + source.height)
    if right <= left or bottom <= top:
        return
    crop = source.crop((left - x, top - y, right - x, bottom - y))
    destination.alpha_composite(crop, (left, top))


def animation_frames(
    layout: TextLayout,
    size: tuple[int, int],
    *,
    fps: int = _FRAME_RATE,
    hand_image: Image.Image | None = None,
    hand_tip: tuple[int, int] = HAND_TIP,
) -> Iterator[Image.Image]:
    """Replay the board animation as viewport-sized RGB frames."""
    if not layout.strokes or not layout.glyphs:
        raise ValueError("There is no writing to export.")
    if fps <= 0:
        raise ValueError("Frame rate must be positive.")

    width = max(2, size[0] + size[0] % 2)
    height = max(2, size[1] + size[1] % 2)
    hand = hand_image.copy() if hand_image is not None else _load_hand_image()
    if hand.mode != "RGBA":
        hand = hand.convert("RGBA")

    steps = ANIMATION_STEPS_PER_SEGMENT
    delay_seconds = ANIMATION_DELAY_MS / 1000
    writing_ticks = len(layout.strokes) * steps
    completion_tick = writing_ticks + 1
    completion_time = completion_tick * delay_seconds
    park_duration = HAND_PARK_STEPS * HAND_PARK_DELAY_MS / 1000
    duration = completion_time + park_duration + _END_HOLD_SECONDS
    frame_count = math.ceil(duration * fps) + 1

    revealed = [0.0] * len(layout.glyphs)
    hand_x, hand_y = layout.strokes[0].points[0]
    completed = False
    final_camera_y = 0.0
    parking_origin: tuple[float, float] | None = None
    current_tick = 0
    bounce_offset = 0.0

    for frame_index in range(frame_count):
        frame_time = frame_index / fps
        tick = min(completion_tick, math.floor(frame_time / delay_seconds + 1e-9))
        while current_tick < tick:
            current_tick += 1
            if current_tick <= writing_ticks:
                glyph_index = (current_tick - 1) // steps
                step = (current_tick - 1) % steps + 1
                start, end = layout.strokes[glyph_index].points[:2]
                progress = step / steps
                revealed[glyph_index] = progress
                hand_x = start[0] + (end[0] - start[0]) * progress
                hand_y = start[1] + (end[1] - start[1]) * progress
                bounce_offset = hand_bounce_offset(current_tick)
            elif not completed:
                completed = True
                final_camera_y = max(0.0, hand_y - height * 0.72)
                parking_origin = (
                    hand_x - hand_tip[0],
                    hand_y + bounce_offset - final_camera_y - hand_tip[1],
                )

        if not completed:
            camera_y = max(0.0, hand_y - height * 0.72)
        else:
            camera_y = final_camera_y

        frame = Image.new("RGBA", (width, height), (*BOARD_COLOR, 255))
        for glyph, progress in zip(layout.glyphs, revealed):
            if progress <= 0:
                continue
            crop_width = max(1, math.ceil(glyph.image.width * progress))
            crop = glyph.image.crop((0, 0, crop_width, glyph.image.height))
            _composite_clipped(frame, crop, (round(glyph.x), round(glyph.y - camera_y)))

        hand_position = (
            round(hand_x - hand_tip[0]),
            round(hand_y + bounce_offset - camera_y - hand_tip[1]),
        )
        if completed and parking_origin is not None:
            park_progress = min(1.0, max(0.0, (frame_time - completion_time) / park_duration))
            target = (width - hand.width - HAND_PARK_MARGIN, height - hand.height - HAND_PARK_MARGIN)
            hand_position = (
                round(parking_origin[0] + (target[0] - parking_origin[0]) * park_progress),
                round(parking_origin[1] + (target[1] - parking_origin[1]) * park_progress),
            )
        _composite_clipped(frame, hand, hand_position)
        yield frame.convert("RGB")


def _encode_frames(output_path: Path, layout: TextLayout, size: tuple[int, int], fps: int) -> None:
    width = max(2, size[0] + size[0] % 2)
    height = max(2, size[1] + size[1] % 2)
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        assert process.stdin is not None
        for frame in animation_frames(layout, size, fps=fps):
            process.stdin.write(frame.tobytes())
        process.stdin.close()
        error_output = process.stderr.read() if process.stderr is not None else b""
        if process.stderr is not None:
            process.stderr.close()
        return_code = process.wait()
        if return_code:
            raise RuntimeError(error_output.decode("utf-8", errors="replace").strip() or "FFmpeg failed to encode the video.")
    except (BrokenPipeError, OSError) as error:
        if process.poll() is None:
            process.kill()
        process.wait()
        error_output = process.stderr.read() if process.stderr is not None else b""
        if process.stderr is not None:
            process.stderr.close()
        if process.stdin is not None and not process.stdin.closed:
            try:
                process.stdin.close()
            except OSError:
                pass
        details = error_output.decode("utf-8", errors="replace").strip()
        raise RuntimeError(details or "FFmpeg could not receive the animation frames.") from error
    except BaseException:
        if process.poll() is None:
            process.kill()
        process.wait()
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()
        if process.stderr is not None and not process.stderr.closed:
            process.stderr.close()
        raise


def export_animation_mp4(
    layout: TextLayout,
    size: tuple[int, int],
    destination: str | Path,
    *,
    fps: int = _FRAME_RATE,
) -> None:
    """Encode a replayed animation to H.264 MP4, replacing the destination only on success."""
    if not layout.strokes or not layout.glyphs:
        raise ValueError("There is no writing to export.")
    if fps <= 0:
        raise ValueError("Frame rate must be positive.")

    destination_path = Path(destination)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{destination_path.stem}.",
            suffix=".mp4",
            dir=destination_path.parent,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
        _encode_frames(temporary_path, layout, size, fps)
        temporary_path.replace(destination_path)
    except BaseException:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise