from collections.abc import Iterator
from dataclasses import dataclass
import math
from pathlib import Path
import subprocess
import tempfile

import imageio_ffmpeg
from PIL import Image

from .animation import ANIMATION_DELAY_MS, ANIMATION_STEPS_PER_SEGMENT, hand_bounce_offset
from .layout import DocumentLayout, Point, StageLayoutBlock, TextLayout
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


@dataclass(frozen=True)
class _StagePlacement:
    block: StageLayoutBlock
    origin: Point
    camera: Point
    camera_after_writing: Point


def _plan_stage_placements(document: DocumentLayout, size: tuple[int, int]) -> tuple[_StagePlacement, ...]:
    width, height = size
    gap = 72
    placements: list[_StagePlacement] = []
    previous_camera = (0.0, 0.0)
    occupied: list[tuple[float, float, float, float]] = []

    for block_index, block in enumerate(document.blocks):
        if not block.layout.glyphs:
            continue

        camera_x, camera_y = previous_camera
        if block_index > 0 and block.direction is not None:
            step_x = width + gap if block.direction == "right" else -width - gap if block.direction == "left" else 0
            step_y = height + gap if block.direction == "down" else -height - gap if block.direction == "up" else 0
            while True:
                candidate_x = camera_x + step_x
                candidate_y = camera_y + step_y
                viewport = (candidate_x, candidate_y, candidate_x + width, candidate_y + height)
                if not any(
                    left < viewport[2] and right > viewport[0] and top < viewport[3] and bottom > viewport[1]
                    for left, top, right, bottom in occupied
                ):
                    camera_x, camera_y = candidate_x, candidate_y
                    break
                camera_x += step_x
                camera_y += step_y

        origin = (camera_x, camera_y)
        for glyph in block.layout.glyphs:
            alpha_bounds = glyph.image.getchannel("A").getbbox()
            if alpha_bounds is None:
                continue
            left, top, right, bottom = alpha_bounds
            occupied.append(
                (
                    origin[0] + glyph.x + left,
                    origin[1] + glyph.y + top,
                    origin[0] + glyph.x + right,
                    origin[1] + glyph.y + bottom,
                )
            )

        last_hand_y = block.layout.strokes[-1].points[-1][1]
        camera_after_writing = (camera_x, camera_y + max(0.0, last_hand_y - height * 0.72))
        placements.append(_StagePlacement(block, origin, origin, camera_after_writing))
        previous_camera = camera_after_writing
    return tuple(placements)


def _scale_image(image: Image.Image, scale: float) -> Image.Image:
    if scale >= 0.999:
        return image
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def _staged_animation_frames(
    document: DocumentLayout,
    size: tuple[int, int],
    *,
    fps: int,
    hand_image: Image.Image,
    hand_tip: tuple[int, int],
) -> Iterator[Image.Image]:
    width = max(2, size[0] + size[0] % 2)
    height = max(2, size[1] + size[1] % 2)
    placements = _plan_stage_placements(document, (width, height))
    if not placements:
        raise ValueError("There is no writing to export.")

    steps = ANIMATION_STEPS_PER_SEGMENT
    delay_seconds = ANIMATION_DELAY_MS / 1000
    pan_seconds_per_view = 0.65
    actions: list[tuple[str, int, float, float, Point, Point]] = []
    clock = 0.0
    previous_camera = (0.0, 0.0)
    total_ticks = 0
    for block_index, placement in enumerate(placements):
        target_camera = placement.camera
        if block_index > 0:
            dx = target_camera[0] - previous_camera[0]
            dy = target_camera[1] - previous_camera[1]
            pan_duration = max(0.45, max(abs(dx) / width, abs(dy) / height) * pan_seconds_per_view)
            actions.append(("pan", block_index, clock, clock + pan_duration, previous_camera, target_camera))
            clock += pan_duration

        write_ticks = len(placement.block.layout.strokes) * steps
        write_duration = write_ticks * delay_seconds
        actions.append(("write", block_index, clock, clock + write_duration, target_camera, target_camera))
        clock += write_duration
        total_ticks += write_ticks
        previous_camera = placement.camera_after_writing

    writing_end = clock
    zoom_duration = 0.85
    park_duration = HAND_PARK_STEPS * HAND_PARK_DELAY_MS / 1000
    park_start = writing_end + zoom_duration
    duration = park_start + park_duration + _END_HOLD_SECONDS
    frame_count = math.ceil(duration * fps) + 1

    all_bounds: list[tuple[float, float, float, float]] = []
    for placement in placements:
        for glyph in placement.block.layout.glyphs:
            alpha_bounds = glyph.image.getchannel("A").getbbox()
            if alpha_bounds is None:
                continue
            left, top, right, bottom = alpha_bounds
            all_bounds.append(
                (
                    placement.origin[0] + glyph.x + left,
                    placement.origin[1] + glyph.y + top,
                    placement.origin[0] + glyph.x + right,
                    placement.origin[1] + glyph.y + bottom,
                )
            )
    bounds = (
        min(item[0] for item in all_bounds),
        min(item[1] for item in all_bounds),
        max(item[2] for item in all_bounds),
        max(item[3] for item in all_bounds),
    )
    bounds_width = max(1.0, bounds[2] - bounds[0])
    bounds_height = max(1.0, bounds[3] - bounds[1])
    fit_margin = max(16, min(width, height) * 0.06)
    final_scale = min(1.0, (width - 2 * fit_margin) / bounds_width, (height - 2 * fit_margin) / bounds_height)
    final_offset = (
        (width - bounds_width * final_scale) / 2 - bounds[0] * final_scale,
        (height - bounds_height * final_scale) / 2 - bounds[1] * final_scale,
    )

    hand = hand_image.copy().convert("RGBA")
    bounce_offset = hand_bounce_offset(total_ticks)

    def frame_point(world: Point, camera: Point, scale: float, zoom: float) -> Point:
        return (
            (world[0] - camera[0] * (1 - zoom)) * scale + final_offset[0] * zoom,
            (world[1] - camera[1] * (1 - zoom)) * scale + final_offset[1] * zoom,
        )

    for frame_index in range(frame_count):
        frame_time = frame_index / fps
        camera = placements[0].camera
        active_block = 0
        active_ticks = 0
        is_panning = False
        for action, block_index, start_time, end_time, start_camera, end_camera in actions:
            if frame_time >= end_time:
                active_block = block_index
                if action == "write":
                    active_ticks = len(placements[block_index].block.layout.strokes) * steps
                    camera = placements[block_index].camera_after_writing
                else:
                    camera = end_camera
                continue
            if frame_time >= start_time:
                active_block = block_index
                if action == "pan":
                    pan_progress = min(1.0, (frame_time - start_time) / (end_time - start_time))
                    camera = (
                        start_camera[0] + (end_camera[0] - start_camera[0]) * pan_progress,
                        start_camera[1] + (end_camera[1] - start_camera[1]) * pan_progress,
                    )
                    is_panning = True
                else:
                    active_ticks = min(
                        len(placements[block_index].block.layout.strokes) * steps,
                        max(0, math.floor((frame_time - start_time) / delay_seconds + 1e-9)),
                    )
                    camera = placements[block_index].camera
                break

        active_placement = placements[active_block]
        active_layout = active_placement.block.layout
        if is_panning:
            previous_placement = placements[max(0, active_block - 1)]
            previous_hand = previous_placement.block.layout.strokes[-1].points[-1]
            hand_world = (
                previous_placement.origin[0] + previous_hand[0],
                previous_placement.origin[1] + previous_hand[1],
            )
            current_bounce = hand_bounce_offset(
                sum(len(placement.block.layout.strokes) * steps for placement in placements[:active_block])
            )
        else:
            if active_ticks:
                stroke_index = min(len(active_layout.strokes) - 1, (active_ticks - 1) // steps)
                step = (active_ticks - 1) % steps + 1
                stroke = active_layout.strokes[stroke_index]
                start, end = stroke.points[:2]
                progress = step / steps
                local_hand = (
                    start[0] + (end[0] - start[0]) * progress,
                    start[1] + (end[1] - start[1]) * progress,
                )
                current_bounce = hand_bounce_offset(
                    sum(len(placement.block.layout.strokes) * steps for placement in placements[:active_block])
                    + active_ticks
                )
            else:
                local_hand = active_layout.strokes[0].points[0]
                current_bounce = hand_bounce_offset(
                    sum(len(placement.block.layout.strokes) * steps for placement in placements[:active_block])
                )
            hand_world = (active_placement.origin[0] + local_hand[0], active_placement.origin[1] + local_hand[1])
            camera = (
                active_placement.camera[0],
                active_placement.camera[1] + max(0.0, local_hand[1] - height * 0.72),
            )

        zoom = min(1.0, max(0.0, (frame_time - writing_end) / zoom_duration))
        camera_scale = 1.0 + (final_scale - 1.0) * zoom
        frame = Image.new("RGBA", (width, height), (*BOARD_COLOR, 255))
        write_actions = {action[1]: action for action in actions if action[0] == "write"}
        for block_index, placement in enumerate(placements):
            write_action = write_actions[block_index]
            if frame_time < write_action[2]:
                continue
            if frame_time < write_action[3]:
                ticks = min(
                    len(placement.block.layout.strokes) * steps,
                    max(0, math.floor((frame_time - write_action[2]) / delay_seconds + 1e-9)),
                )
            else:
                ticks = len(placement.block.layout.strokes) * steps
            for glyph_index, glyph in enumerate(placement.block.layout.glyphs):
                progress = min(1.0, max(0.0, (ticks - glyph_index * steps) / steps))
                if progress <= 0:
                    continue
                glyph_image = _scale_image(glyph.image, camera_scale)
                crop_width = max(1, math.ceil(glyph_image.width * progress))
                crop = glyph_image.crop((0, 0, crop_width, glyph_image.height))
                world_position = (placement.origin[0] + glyph.x, placement.origin[1] + glyph.y)
                screen_position = frame_point(world_position, camera, camera_scale, zoom)
                _composite_clipped(frame, crop, (round(screen_position[0]), round(screen_position[1])))

        hand_scale = camera_scale
        rendered_hand = _scale_image(hand, hand_scale)
        hand_tip_world = (hand_world[0], hand_world[1] + current_bounce)
        hand_screen_tip = frame_point(hand_tip_world, camera, camera_scale, zoom)
        hand_position = (
            round(hand_screen_tip[0] - hand_tip[0] * hand_scale),
            round(hand_screen_tip[1] - hand_tip[1] * hand_scale),
        )

        if frame_time >= park_start:
            park_progress = min(1.0, max(0.0, (frame_time - park_start) / park_duration))
            final_camera = (0.0, 0.0)
            parked_tip = frame_point(hand_tip_world, final_camera, final_scale, 1.0)
            park_origin = (
                parked_tip[0] - hand_tip[0] * final_scale,
                parked_tip[1] - hand_tip[1] * final_scale,
            )
            target = (width - rendered_hand.width - HAND_PARK_MARGIN, height - rendered_hand.height - HAND_PARK_MARGIN)
            hand_position = (
                round(park_origin[0] + (target[0] - park_origin[0]) * park_progress),
                round(park_origin[1] + (target[1] - park_origin[1]) * park_progress),
            )

        _composite_clipped(frame, rendered_hand, hand_position)
        yield frame.convert("RGB")


def animation_frames(
    layout: TextLayout | DocumentLayout,
    size: tuple[int, int],
    *,
    fps: int = _FRAME_RATE,
    hand_image: Image.Image | None = None,
    hand_tip: tuple[int, int] = HAND_TIP,
) -> Iterator[Image.Image]:
    """Replay the board animation as viewport-sized RGB frames."""
    if fps <= 0:
        raise ValueError("Frame rate must be positive.")
    if isinstance(layout, DocumentLayout):
        if not layout.preview.strokes or not layout.preview.glyphs:
            raise ValueError("There is no writing to export.")
        if layout.has_stage_directions:
            hand = hand_image.copy() if hand_image is not None else _load_hand_image()
            if hand.mode != "RGBA":
                hand = hand.convert("RGBA")
            yield from _staged_animation_frames(layout, size, fps=fps, hand_image=hand, hand_tip=hand_tip)
            return
        layout = layout.preview
    if not layout.strokes or not layout.glyphs:
        raise ValueError("There is no writing to export.")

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


def _encode_frames(output_path: Path, layout: TextLayout | DocumentLayout, size: tuple[int, int], fps: int) -> None:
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
    layout: TextLayout | DocumentLayout,
    size: tuple[int, int],
    destination: str | Path,
    *,
    fps: int = _FRAME_RATE,
) -> None:
    """Encode a replayed animation to H.264 MP4, replacing the destination only on success."""
    preview = layout.preview if isinstance(layout, DocumentLayout) else layout
    if not preview.strokes or not preview.glyphs:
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