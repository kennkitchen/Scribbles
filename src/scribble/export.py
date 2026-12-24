from collections.abc import Iterator
from dataclasses import dataclass
import math
from pathlib import Path
import subprocess
import tempfile

import imageio_ffmpeg
from PIL import Image, ImageDraw

from .animation import ANIMATION_DELAY_MS, ANIMATION_STEPS_PER_SEGMENT, hand_bounce_offset
from .layout import (
    CODE_BORDER_RADIUS,
    DocumentLayout,
    Point,
    StageLayoutBlock,
    TextLayout,
    realign_document_layout,
    realign_text_layout,
)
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
VIDEO_ASPECT_RATIOS = {"16:9": (16, 9), "4:3": (4, 3)}


def _output_size(size: tuple[int, int], aspect_ratio: str | None) -> tuple[int, int]:
    width = max(2, size[0] + size[0] % 2)
    height = max(2, size[1] + size[1] % 2)
    if aspect_ratio is None:
        return width, height
    try:
        ratio_width, ratio_height = VIDEO_ASPECT_RATIOS[aspect_ratio]
    except (KeyError, TypeError):
        choices = ", ".join(VIDEO_ASPECT_RATIOS)
        raise ValueError(f"Aspect ratio must be one of {choices}.") from None

    multiplier = max((width + ratio_width - 1) // ratio_width, (height + ratio_height - 1) // ratio_height)
    if multiplier % 2:
        multiplier += 1
    return ratio_width * multiplier, ratio_height * multiplier


def _validate_extra_seconds_at_end(extra_seconds_at_end: int) -> None:
    if type(extra_seconds_at_end) is not int or not 0 <= extra_seconds_at_end <= 9:
        raise ValueError("Extra seconds at end must be an integer from 0 to 9.")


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


@dataclass(frozen=True)
class _TimelineAction:
    kind: str
    block_index: int
    start_time: float
    end_time: float
    start_camera: Point
    end_camera: Point
    start_tick: int = 0
    end_tick: int = 0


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
        for region in block.layout.code_regions:
            left, top, right, bottom = region.bounds
            occupied.append(
                (origin[0] + left, origin[1] + top, origin[0] + right, origin[1] + bottom)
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
    hand_image: Image.Image | None,
    hand_tip: tuple[int, int],
    zoom_out_at_end: bool,
    extra_seconds_at_end: int,
) -> Iterator[Image.Image]:
    width = max(2, size[0] + size[0] % 2)
    height = max(2, size[1] + size[1] % 2)
    placements = _plan_stage_placements(document, (width, height))
    if not placements:
        raise ValueError("There is no writing to export.")

    steps = ANIMATION_STEPS_PER_SEGMENT
    delay_seconds = ANIMATION_DELAY_MS / 1000
    pan_seconds_per_view = 0.65
    actions: list[_TimelineAction] = []
    clock = 0.0
    previous_camera = (0.0, 0.0)
    total_ticks = 0

    def add_action(
        kind: str,
        block_index: int,
        duration: float,
        camera: Point,
        *,
        end_camera: Point | None = None,
        start_tick: int = 0,
        end_tick: int = 0,
    ) -> None:
        nonlocal clock
        if duration <= 0:
            return
        actions.append(
            _TimelineAction(
                kind,
                block_index,
                clock,
                clock + duration,
                camera,
                end_camera if end_camera is not None else camera,
                start_tick,
                end_tick,
            )
        )
        clock += duration

    for block_index, placement in enumerate(placements):
        target_camera = placement.camera
        if block_index > 0:
            dx = target_camera[0] - previous_camera[0]
            dy = target_camera[1] - previous_camera[1]
            pan_duration = max(0.45, max(abs(dx) / width, abs(dy) / height) * pan_seconds_per_view)
            add_action("pan", block_index, pan_duration, previous_camera, end_camera=target_camera)

        write_ticks = len(placement.block.layout.strokes) * steps
        current_tick = 0
        for pause in placement.block.pauses:
            pause_tick = min(write_ticks, max(current_tick, pause.glyph_index * steps))
            add_action(
                "write",
                block_index,
                (pause_tick - current_tick) * delay_seconds,
                target_camera,
                start_tick=current_tick,
                end_tick=pause_tick,
            )
            current_tick = pause_tick
            add_action(
                "pause",
                block_index,
                pause.seconds,
                target_camera,
                start_tick=current_tick,
                end_tick=current_tick,
            )
        add_action(
            "write",
            block_index,
            (write_ticks - current_tick) * delay_seconds,
            target_camera,
            start_tick=current_tick,
            end_tick=write_ticks,
        )
        total_ticks += write_ticks
        previous_camera = placement.camera_after_writing

    writing_end = clock
    zoom_duration = 0.85 if zoom_out_at_end and document.has_stage_directions else 0.0
    park_duration = HAND_PARK_STEPS * HAND_PARK_DELAY_MS / 1000 if zoom_out_at_end else 0.0
    park_start = writing_end + zoom_duration
    duration = park_start + park_duration + _END_HOLD_SECONDS if zoom_out_at_end else writing_end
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
        for region in placement.block.layout.code_regions:
            left, top, right, bottom = region.bounds
            all_bounds.append(
                (
                    placement.origin[0] + left,
                    placement.origin[1] + top,
                    placement.origin[0] + right,
                    placement.origin[1] + bottom,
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
    if document.has_stage_directions:
        final_scale = min(1.0, (width - 2 * fit_margin) / bounds_width, (height - 2 * fit_margin) / bounds_height)
        final_offset = (
            (width - bounds_width * final_scale) / 2 - bounds[0] * final_scale,
            (height - bounds_height * final_scale) / 2 - bounds[1] * final_scale,
        )
    else:
        final_scale = 1.0
        final_offset = (0.0, 0.0)

    bounce_offset = hand_bounce_offset(total_ticks)

    def frame_point(world: Point, camera: Point, scale: float, zoom: float) -> Point:
        return (
            (world[0] - camera[0] * (1 - zoom)) * scale + final_offset[0] * zoom,
            (world[1] - camera[1] * (1 - zoom)) * scale + final_offset[1] * zoom,
        )

    for frame_index in range(frame_count):
        frame_time = frame_index / fps
        if not zoom_out_at_end:
            frame_time = min(frame_time, writing_end)
        camera = placements[0].camera
        active_block = 0
        active_ticks = 0
        is_panning = False
        block_ticks = [0] * len(placements)
        for action in actions:
            if frame_time >= action.end_time:
                active_block = action.block_index
                if action.kind == "pan":
                    camera = action.end_camera
                    active_ticks = 0
                else:
                    block_ticks[action.block_index] = action.end_tick
                    active_ticks = action.end_tick
                continue
            if frame_time >= action.start_time:
                active_block = action.block_index
                if action.kind == "pan":
                    pan_progress = min(
                        1.0,
                        (frame_time - action.start_time) / (action.end_time - action.start_time),
                    )
                    camera = (
                        action.start_camera[0]
                        + (action.end_camera[0] - action.start_camera[0]) * pan_progress,
                        action.start_camera[1]
                        + (action.end_camera[1] - action.start_camera[1]) * pan_progress,
                    )
                    is_panning = True
                elif action.kind == "write":
                    active_ticks = min(
                        action.end_tick,
                        action.start_tick
                        + max(0, math.floor((frame_time - action.start_time) / delay_seconds + 1e-9)),
                    )
                    block_ticks[action.block_index] = active_ticks
                else:
                    active_ticks = action.start_tick
                    block_ticks[action.block_index] = active_ticks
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

        zoom = (
            min(1.0, max(0.0, (frame_time - writing_end) / zoom_duration))
            if zoom_duration
            else 0.0
        )
        camera_scale = 1.0 + (final_scale - 1.0) * zoom
        frame = Image.new("RGBA", (width, height), (*BOARD_COLOR, 255))
        draw = ImageDraw.Draw(frame)
        for block_index, placement in enumerate(placements):
            ticks = block_ticks[block_index]
            for region in placement.block.layout.code_regions:
                if ticks <= region.start_glyph_index * steps:
                    continue
                left, top, right, bottom = region.bounds
                screen_left, screen_top = frame_point(
                    (placement.origin[0] + left, placement.origin[1] + top), camera, camera_scale, zoom
                )
                screen_right, screen_bottom = frame_point(
                    (placement.origin[0] + right, placement.origin[1] + bottom), camera, camera_scale, zoom
                )
                bounds = tuple(round(value) for value in (screen_left, screen_top, screen_right, screen_bottom))
                radius = min(
                    round(CODE_BORDER_RADIUS * camera_scale),
                    max(0, (bounds[2] - bounds[0]) // 2),
                    max(0, (bounds[3] - bounds[1]) // 2),
                )
                draw.rounded_rectangle(bounds, radius=radius, outline=(0, 0, 0, 255), width=max(1, round(camera_scale)))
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

        if hand_image is not None:
            hand_scale = camera_scale
            rendered_hand = _scale_image(hand_image, hand_scale)
            hand_tip_world = (hand_world[0], hand_world[1] + current_bounce)
            hand_screen_tip = frame_point(hand_tip_world, camera, camera_scale, zoom)
            hand_position = (
                round(hand_screen_tip[0] - hand_tip[0] * hand_scale),
                round(hand_screen_tip[1] - hand_tip[1] * hand_scale),
            )

            if zoom_out_at_end and frame_time >= park_start:
                park_progress = min(1.0, max(0.0, (frame_time - park_start) / park_duration))
                final_camera = (0.0, 0.0)
                parked_tip = frame_point(hand_tip_world, final_camera, final_scale, 1.0)
                park_origin = (
                    parked_tip[0] - hand_tip[0] * final_scale,
                    parked_tip[1] - hand_tip[1] * final_scale,
                )
                target = (
                    width - rendered_hand.width - HAND_PARK_MARGIN,
                    height - rendered_hand.height - HAND_PARK_MARGIN,
                )
                hand_position = (
                    round(park_origin[0] + (target[0] - park_origin[0]) * park_progress),
                    round(park_origin[1] + (target[1] - park_origin[1]) * park_progress),
                )

            _composite_clipped(frame, rendered_hand, hand_position)
        final_frame = frame.convert("RGB")
        yield final_frame

    for _ in range(extra_seconds_at_end * fps):
        yield final_frame.copy()


def animation_frames(
    layout: TextLayout | DocumentLayout,
    size: tuple[int, int],
    *,
    fps: int = _FRAME_RATE,
    hand_image: Image.Image | None = None,
    hand_tip: tuple[int, int] = HAND_TIP,
    show_hand: bool = True,
    zoom_out_at_end: bool = True,
    extra_seconds_at_end: int = 0,
    aspect_ratio: str | None = None,
) -> Iterator[Image.Image]:
    """Replay the board animation as viewport-sized RGB frames."""
    _validate_extra_seconds_at_end(extra_seconds_at_end)
    if fps <= 0:
        raise ValueError("Frame rate must be positive.")
    size = _output_size(size, aspect_ratio)
    if aspect_ratio is not None:
        if isinstance(layout, DocumentLayout):
            layout = realign_document_layout(layout, size[0])
        else:
            layout = realign_text_layout(layout, size[0])
    if isinstance(layout, DocumentLayout):
        if not layout.preview.strokes or not layout.preview.glyphs:
            raise ValueError("There is no writing to export.")
        if layout.has_stage_directions or layout.has_pauses:
            hand = None
            if show_hand:
                hand = hand_image.copy() if hand_image is not None else _load_hand_image()
                if hand.mode != "RGBA":
                    hand = hand.convert("RGBA")
            yield from _staged_animation_frames(
                layout,
                size,
                fps=fps,
                hand_image=hand,
                hand_tip=hand_tip,
                zoom_out_at_end=zoom_out_at_end,
                extra_seconds_at_end=extra_seconds_at_end,
            )
            return
        layout = layout.preview
    if not layout.strokes or not layout.glyphs:
        raise ValueError("There is no writing to export.")

    width, height = size
    hand = None
    if show_hand:
        hand = hand_image.copy() if hand_image is not None else _load_hand_image()
        if hand.mode != "RGBA":
            hand = hand.convert("RGBA")

    steps = ANIMATION_STEPS_PER_SEGMENT
    delay_seconds = ANIMATION_DELAY_MS / 1000
    writing_ticks = len(layout.strokes) * steps
    completion_tick = writing_ticks + 1
    completion_time = completion_tick * delay_seconds
    park_duration = HAND_PARK_STEPS * HAND_PARK_DELAY_MS / 1000
    writing_end = writing_ticks * delay_seconds
    duration = completion_time + park_duration + _END_HOLD_SECONDS if zoom_out_at_end else writing_end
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
        if not zoom_out_at_end:
            frame_time = min(frame_time, writing_end)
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
        draw = ImageDraw.Draw(frame)
        for region in layout.code_regions:
            if revealed[region.start_glyph_index] <= 0:
                continue
            left, top, right, bottom = region.bounds
            bounds = (
                round(left),
                round(top - camera_y),
                round(right),
                round(bottom - camera_y),
            )
            radius = min(
                CODE_BORDER_RADIUS,
                max(0, (bounds[2] - bounds[0]) // 2),
                max(0, (bounds[3] - bounds[1]) // 2),
            )
            draw.rounded_rectangle(bounds, radius=radius, outline=(0, 0, 0, 255), width=1)
        for glyph, progress in zip(layout.glyphs, revealed):
            if progress <= 0:
                continue
            crop_width = max(1, math.ceil(glyph.image.width * progress))
            crop = glyph.image.crop((0, 0, crop_width, glyph.image.height))
            _composite_clipped(frame, crop, (round(glyph.x), round(glyph.y - camera_y)))

        if hand is not None:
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
        final_frame = frame.convert("RGB")
        yield final_frame

    for _ in range(extra_seconds_at_end * fps):
        yield final_frame.copy()


def _encode_frames(
    output_path: Path,
    layout: TextLayout | DocumentLayout,
    size: tuple[int, int],
    fps: int,
    *,
    show_hand: bool = True,
    zoom_out_at_end: bool = True,
    extra_seconds_at_end: int = 0,
    aspect_ratio: str | None = None,
) -> None:
    width, height = _output_size(size, aspect_ratio)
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
        for frame in animation_frames(
            layout,
            size,
            fps=fps,
            show_hand=show_hand,
            zoom_out_at_end=zoom_out_at_end,
            extra_seconds_at_end=extra_seconds_at_end,
            aspect_ratio=aspect_ratio,
        ):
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
    show_hand: bool = True,
    zoom_out_at_end: bool = True,
    extra_seconds_at_end: int = 0,
    aspect_ratio: str | None = None,
) -> None:
    """Encode a replayed animation to H.264 MP4, replacing the destination only on success."""
    preview = layout.preview if isinstance(layout, DocumentLayout) else layout
    if not preview.strokes or not preview.glyphs:
        raise ValueError("There is no writing to export.")
    if fps <= 0:
        raise ValueError("Frame rate must be positive.")
    _validate_extra_seconds_at_end(extra_seconds_at_end)
    _output_size(size, aspect_ratio)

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
        _encode_frames(
            temporary_path,
            layout,
            size,
            fps,
            show_hand=show_hand,
            zoom_out_at_end=zoom_out_at_end,
            extra_seconds_at_end=extra_seconds_at_end,
            aspect_ratio=aspect_ratio,
        )
        temporary_path.replace(destination_path)
    except BaseException:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise