import unittest

from scribble.animation import StrokeAnimator, hand_bounce_offset
from scribble.layout import Stroke


class FakeScheduler:
    def __init__(self) -> None:
        self._next_id = 0
        self._callbacks: dict[int, object] = {}

    def after(self, _delay: int, callback: object) -> int:
        self._next_id += 1
        self._callbacks[self._next_id] = callback
        return self._next_id

    def after_cancel(self, callback_id: object) -> None:
        self._callbacks.pop(callback_id, None)

    def run_all(self) -> None:
        while self._callbacks:
            callback_id = min(self._callbacks)
            callback = self._callbacks.pop(callback_id)
            callback()  # type: ignore[operator]


class StrokeAnimatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scheduler = FakeScheduler()
        self.drawn: list[tuple[int, int, tuple[float, float], tuple[float, float], float]] = []
        self.hand_positions: list[tuple[float, float]] = []
        self.completions = 0

        def draw_segment(stroke_index: int, segment_index: int, start: tuple[float, float], end: tuple[float, float], progress: float) -> None:
            self.drawn.append((stroke_index, segment_index, start, end, progress))

        def complete() -> None:
            self.completions += 1

        self.animator = StrokeAnimator(
            self.scheduler.after,
            self.scheduler.after_cancel,
            draw_segment,
            lambda x, y: self.hand_positions.append((x, y)),
            complete,
            steps_per_segment=2,
        )

    def test_animation_draws_all_segments_and_completes(self) -> None:
        strokes = (Stroke(((0, 0), (10, 0), (10, 10))),)

        self.assertTrue(self.animator.start(strokes))
        self.scheduler.run_all()

        self.assertEqual(self.completions, 1)
        self.assertEqual(len(self.drawn), 4)
        self.assertEqual(self.drawn[-1][-1], 1)
        self.assertEqual(self.hand_positions[-1], (10, 10 + hand_bounce_offset(4)))

    def test_bounce_moves_the_hand_and_restarts_its_phase(self) -> None:
        strokes = (Stroke(((0, 0), (10, 0), (20, 0))),)

        self.animator.start(strokes)
        self.scheduler.run_all()
        first_run = self.hand_positions[1:]

        self.assertEqual(
            first_run,
            [
                (5, hand_bounce_offset(1)),
                (10, hand_bounce_offset(2)),
                (15, hand_bounce_offset(3)),
                (20, hand_bounce_offset(4)),
            ],
        )

        self.animator.start(strokes)
        self.scheduler.run_all()

        self.assertEqual(self.hand_positions[6:], first_run)

    def test_cancel_stops_pending_animation_callbacks(self) -> None:
        self.animator.start((Stroke(((0, 0), (10, 0))),))
        self.animator.cancel()
        self.scheduler.run_all()

        self.assertEqual(self.drawn, [])
        self.assertEqual(self.completions, 0)

    def test_empty_input_does_not_schedule_animation(self) -> None:
        self.assertFalse(self.animator.start(()))

        self.assertEqual(self.scheduler._callbacks, {})
        self.assertEqual(self.hand_positions, [])
        self.assertEqual(self.completions, 0)


if __name__ == "__main__":
    unittest.main()