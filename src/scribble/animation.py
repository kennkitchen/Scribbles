from collections.abc import Callable, Sequence
import math

from .layout import Point, Stroke


ANIMATION_DELAY_MS = 14
ANIMATION_STEPS_PER_SEGMENT = 8
HAND_BOUNCE_AMPLITUDE = 2.5
HAND_BOUNCE_PERIOD_TICKS = 16


def hand_bounce_offset(tick: int) -> float:
    """Return a small vertical hand offset for the current animation tick."""
    return HAND_BOUNCE_AMPLITUDE * math.sin(2 * math.pi * tick / HAND_BOUNCE_PERIOD_TICKS)


class StrokeAnimator:
    """Advance stroke segments through a scheduler that can be canceled."""

    def __init__(
        self,
        schedule: Callable[[int, Callable[[], None]], object],
        cancel_schedule: Callable[[object], None],
        draw_segment: Callable[[int, int, Point, Point, float], None],
        move_hand: Callable[[float, float], None],
        on_complete: Callable[[], None],
        *,
        delay_ms: int = ANIMATION_DELAY_MS,
        steps_per_segment: int = ANIMATION_STEPS_PER_SEGMENT,
    ) -> None:
        self._schedule = schedule
        self._cancel_schedule = cancel_schedule
        self._draw_segment = draw_segment
        self._move_hand = move_hand
        self._on_complete = on_complete
        self._delay_ms = delay_ms
        self._steps_per_segment = max(1, steps_per_segment)
        self._callback_id: object | None = None
        self._generation = 0
        self._strokes: Sequence[Stroke] = ()
        self._stroke_index = 0
        self._segment_index = 0
        self._step = 0
        self._animation_tick = 0

    def cancel(self) -> None:
        self._generation += 1
        if self._callback_id is not None:
            self._cancel_schedule(self._callback_id)
            self._callback_id = None
        self._strokes = ()
        self._animation_tick = 0

    def start(self, strokes: Sequence[Stroke]) -> bool:
        self.cancel()
        if not strokes:
            return False

        self._strokes = strokes
        self._stroke_index = 0
        self._segment_index = 0
        self._step = 0
        first_point = self._strokes[0].points[0]
        self._move_hand(*first_point)
        generation = self._generation
        self._callback_id = self._schedule(self._delay_ms, lambda: self._advance(generation))
        return True

    def _advance(self, generation: int) -> None:
        self._callback_id = None
        if generation != self._generation or not self._strokes:
            return

        while self._stroke_index < len(self._strokes):
            points = self._strokes[self._stroke_index].points
            if self._segment_index < len(points) - 1:
                start = points[self._segment_index]
                end = points[self._segment_index + 1]
                self._step += 1
                self._animation_tick += 1
                progress = min(1.0, self._step / self._steps_per_segment)
                current = (
                    start[0] + (end[0] - start[0]) * progress,
                    start[1] + (end[1] - start[1]) * progress,
                )
                self._draw_segment(
                    self._stroke_index,
                    self._segment_index,
                    start,
                    end,
                    progress,
                )
                self._move_hand(current[0], current[1] + hand_bounce_offset(self._animation_tick))
                if progress >= 1:
                    self._segment_index += 1
                    self._step = 0
                self._queue_next(generation)
                return
            self._stroke_index += 1
            self._segment_index = 0

        self._strokes = ()
        self._on_complete()

    def _queue_next(self, generation: int) -> None:
        self._callback_id = self._schedule(self._delay_ms, lambda: self._advance(generation))