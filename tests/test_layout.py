import unittest

from scribble.fonts import CODE_FONT_NAME, CODE_FONT_PATH, FONT_DIR, FONT_NAMES, FONT_PATHS
from scribble.layout import (
    CODE_BORDER_PADDING,
    _font,
    layout_document,
    layout_text,
    parse_stage_directions,
    realign_text_layout,
)


class TextLayoutTests(unittest.TestCase):
    def test_all_supported_fonts_are_packaged_and_render_distinct_glyphs(self) -> None:
        layouts = {
            font_name: layout_text("Scribble", max_width=500, left=0, top=0, font_name=font_name)
            for font_name in FONT_NAMES
        }

        self.assertEqual(len(FONT_NAMES), 6)
        self.assertEqual(FONT_DIR.name, "fonts")
        self.assertTrue(all(path.parent == FONT_DIR for path in FONT_PATHS.values()))
        self.assertTrue(all(path.is_file() for path in FONT_PATHS.values()))
        self.assertEqual(len({layout.glyphs[0].image.tobytes() for layout in layouts.values()}), len(FONT_NAMES))

    def test_selected_font_is_shared_by_preview_and_stage_layouts(self) -> None:
        document = layout_document("A\n[pan right] B", max_width=500, font_name="Handlee")

        self.assertEqual(
            [glyph.image.tobytes() for glyph in document.preview.glyphs],
            [glyph.image.tobytes() for glyph in document.blocks[0].layout.glyphs]
            + [glyph.image.tobytes() for glyph in document.blocks[1].layout.glyphs],
        )

    def test_preview_directives_are_visible_in_monospace_without_changing_video_layout(self) -> None:
        source = "[pan right] A\n[center]**B**[pause 2]\n[code][pan left][/code]"
        document = layout_document(source, max_width=500, show_directives=True)
        preview = document.preview_with_directives
        expected_plain = layout_document(source, max_width=500)
        expected_pan = layout_text("[pan right]", max_width=500, font_name=CODE_FONT_NAME)

        self.assertIsNotNone(preview)
        assert preview is not None
        self.assertEqual("".join(glyph.character for glyph in preview.glyphs), "[panright]A[center]B[panleft]")
        self.assertEqual("".join(glyph.character for glyph in document.preview.glyphs), "AB[panleft]")
        self.assertEqual(
            [(block.direction, block.text, block.pauses, block.alignment) for block in document.blocks],
            [(block.direction, block.text, block.pauses, block.alignment) for block in expected_plain.blocks],
        )
        self.assertEqual(
            [glyph.image.tobytes() for glyph in preview.glyphs[:10]],
            [glyph.image.tobytes() for glyph in expected_pan.glyphs],
        )
        self.assertTrue(all(not glyph.bold and not glyph.italic for glyph in preview.glyphs[10:18]))
        self.assertTrue(preview.glyphs[19].bold)
        self.assertIsNotNone(preview.glyphs[20].code_span)
        self.assertEqual(len(preview.code_regions), 1)
        self.assertEqual(
            [index for index, stroke in enumerate(preview.strokes) if stroke.instant],
            list(range(10)) + list(range(11, 19)),
        )

    def test_only_preview_stage_directives_are_marked_for_instant_reveal(self) -> None:
        document = layout_document("[center]A [code][pan left][/code] [unknown]", max_width=700, show_directives=True)
        preview = document.preview_with_directives

        self.assertIsNotNone(preview)
        assert preview is not None
        instant_characters = [
            glyph.character for glyph, stroke in zip(preview.glyphs, preview.strokes, strict=True) if stroke.instant
        ]
        self.assertEqual("".join(instant_characters), "[center]")
        self.assertFalse(any(stroke.instant for stroke in document.preview.strokes))

        aligned = realign_text_layout(preview, 900)
        self.assertEqual(
            [stroke.instant for stroke in aligned.strokes],
            [stroke.instant for stroke in preview.strokes],
        )

    def test_preview_directives_cover_all_directions_and_cue_only_input(self) -> None:
        for cue in (
            "[pan up]",
            "[pan down]",
            "[pan left]",
            "[pan right]",
            "[PaN\tUp]",
            "[LEFT]",
            "[Center]",
            "[RIGHT]",
        ):
            with self.subTest(cue=cue):
                document = layout_document(cue, max_width=500, show_directives=True)
                preview = document.preview_with_directives
                expected = layout_text(f"[code]{cue}[/code]", max_width=500, font_name=CODE_FONT_NAME)

                self.assertIsNotNone(preview)
                assert preview is not None
                self.assertEqual("".join(glyph.character for glyph in preview.glyphs), "".join(c for c in cue if not c.isspace()))
                self.assertEqual(
                    [glyph.image.tobytes() for glyph in preview.glyphs],
                    [glyph.image.tobytes() for glyph in expected.glyphs],
                )
                if cue.casefold().startswith("[pan"):
                    self.assertEqual([glyph.x for glyph in preview.glyphs], [glyph.x for glyph in expected.glyphs])
                self.assertFalse(preview.code_regions)
                self.assertFalse(document.preview.glyphs)

    def test_code_font_is_packaged_separately_and_selected_only_inside_code_spans(self) -> None:
        self.assertTrue(CODE_FONT_PATH.is_file())
        self.assertEqual(CODE_FONT_PATH.parent, FONT_DIR)
        self.assertNotIn(CODE_FONT_NAME, FONT_NAMES)

        layout = layout_text("A[code]W[/code]B", max_width=500, font_name="Handlee", left=0, top=0)
        regular = layout_text("AB", max_width=500, font_name="Handlee", left=0, top=0)
        code = layout_text("W", max_width=500, font_name=CODE_FONT_NAME, left=0, top=0)

        self.assertEqual("".join(glyph.character for glyph in layout.glyphs), "AWB")
        self.assertEqual(layout.glyphs[0].image.tobytes(), regular.glyphs[0].image.tobytes())
        self.assertEqual(layout.glyphs[1].image.tobytes(), code.glyphs[0].image.tobytes())
        self.assertEqual(layout.glyphs[2].image.tobytes(), regular.glyphs[1].image.tobytes())
        self.assertEqual(layout.strokes[0].points[0][1], layout.strokes[1].points[0][1])
        self.assertEqual(layout.strokes[1].points[0][1], layout.strokes[2].points[0][1])

        emphasized = layout_text("**[code]W[/code]**", max_width=500, left=0, top=0)
        self.assertFalse(emphasized.glyphs[0].bold)
        self.assertFalse(emphasized.glyphs[0].italic)

    def test_code_spans_preserve_markdown_directives_and_code_spacing(self) -> None:
        layout = layout_text("[code]  A\tB **x** [center][/code]Z", max_width=600, left=0, top=0)
        code_font = layout_text("A", max_width=100, font_name=CODE_FONT_NAME, font_size=24, left=0, top=0)
        spacing = layout_text("[code]  A\tB[/code]", max_width=600, font_size=24, left=0, top=0)
        cell_width = _font(CODE_FONT_NAME, 24).getlength(" ") + 4

        self.assertEqual("".join(glyph.character for glyph in layout.glyphs), "AB**x**[center]Z")
        self.assertTrue(all(not glyph.bold and not glyph.italic for glyph in layout.glyphs[2:7]))
        self.assertEqual(spacing.glyphs[0].x, 2 * cell_width)
        self.assertAlmostEqual(spacing.glyphs[1].x, 4 * cell_width)
        self.assertNotEqual(layout.glyphs[-1].image.tobytes(), code_font.glyphs[0].image.tobytes())

    def test_unmatched_code_delimiters_and_code_wrapping(self) -> None:
        unmatched_open = layout_text("A[code]**x", max_width=500, left=0, top=0)
        unmatched_close = layout_text("A[/code]B", max_width=500, left=0, top=0)
        wrapped = layout_text("[code]WWWWWW[/code]", max_width=40, font_size=24, left=0, top=0)
        code_star = layout_text("*", max_width=100, font_name=CODE_FONT_NAME, left=0, top=0)
        code_w = layout_text("W", max_width=100, font_name=CODE_FONT_NAME, font_size=24, left=0, top=0)

        self.assertEqual("".join(glyph.character for glyph in unmatched_open.glyphs), "A**x")
        self.assertEqual(unmatched_open.glyphs[1].image.tobytes(), code_star.glyphs[0].image.tobytes())
        self.assertEqual("".join(glyph.character for glyph in unmatched_close.glyphs), "A[/code]B")
        self.assertGreater(wrapped.line_count, 1)
        self.assertTrue(all(glyph.image.tobytes() == code_w.glyphs[0].image.tobytes() for glyph in wrapped.glyphs))

    def test_code_delimiter_only_lines_do_not_add_blank_rows(self) -> None:
        layout = layout_text("[code]\n  A\n[/code]\nB", max_width=300, left=0, top=0)

        self.assertEqual("".join(glyph.character for glyph in layout.glyphs), "AB")
        self.assertEqual(layout.line_count, 2)
        self.assertGreater(layout.glyphs[0].x, 0)
        self.assertGreater(layout.glyphs[1].y, layout.glyphs[0].y)

    def test_code_regions_cover_inline_multiline_wrapped_and_adjacent_spans(self) -> None:
        layout = layout_text("A[code]one two\nthree[/code]Z", max_width=130, left=10, top=5)
        code_indices = [index for index, glyph in enumerate(layout.glyphs) if glyph.code_span is not None]
        region = layout.code_regions[0]

        self.assertEqual(len(layout.code_regions), 1)
        self.assertEqual(region.start_glyph_index, code_indices[0])
        self.assertGreater(region.bounds[2] - region.bounds[0], 50)
        self.assertGreater(region.bounds[3] - region.bounds[1], 40)
        self.assertTrue(
            all(
                region.bounds[0] <= layout.glyphs[index].x
                and region.bounds[1] <= layout.glyphs[index].y
                and region.bounds[2] >= layout.glyphs[index].x + layout.glyphs[index].image.width
                and region.bounds[3] >= layout.glyphs[index].y + layout.glyphs[index].image.height
                for index in code_indices
            )
        )
        self.assertEqual(region.bounds[0], min(layout.glyphs[index].x for index in code_indices) - CODE_BORDER_PADDING)

        adjacent = layout_text("[code]A[/code][code]B[/code]", max_width=300, left=0, top=0)
        self.assertEqual(len(adjacent.code_regions), 2)
        self.assertEqual([item.start_glyph_index for item in adjacent.code_regions], [0, 1])

    def test_code_regions_follow_export_realignment_without_mutating_preview_layout(self) -> None:
        layout = layout_text("[center]A[code]B[/code]", max_width=300, left=0, top=0)
        original_bounds = layout.code_regions[0].bounds
        aligned = realign_text_layout(layout, 600)

        shift = aligned.glyphs[1].x - layout.glyphs[1].x
        self.assertAlmostEqual(aligned.code_regions[0].bounds[0] - original_bounds[0], shift)
        self.assertAlmostEqual(aligned.code_regions[0].bounds[2] - original_bounds[2], shift)
        self.assertEqual(layout.code_regions[0].bounds, original_bounds)

    def test_video_cues_inside_code_are_literal_and_do_not_create_pauses_or_stages(self) -> None:
        source = "[code]\n[pan right]\n[pause 2]\n[center]\n**x**\n[/code]\n[pan left] B[pause]"
        document = layout_document(source, max_width=600, left=0, top=0)

        self.assertEqual(
            [(block.direction, block.text) for block in document.blocks],
            [(None, "[code]\n[pan right]\n[pause 2]\n[center]\n**x**\n[/code]"), ("left", "B")],
        )
        self.assertEqual(document.blocks[0].pauses, ())
        self.assertEqual([(pause.glyph_index, pause.seconds) for pause in document.blocks[1].pauses], [(1, 1)])
        self.assertIn("[", "".join(glyph.character for glyph in document.blocks[0].layout.glyphs))
        self.assertEqual(
            [glyph.image.tobytes() for glyph in document.preview.glyphs],
            [glyph.image.tobytes() for block in document.blocks for glyph in block.layout.glyphs],
        )

    def test_stage_cue_on_code_closing_line_remains_literal(self) -> None:
        blocks = parse_stage_directions("[code]\n[pan right][/code]\n[pan left] B")

        self.assertEqual(
            [(block.direction, block.text) for block in blocks],
            [(None, "[code]\n[pan right][/code]"), ("left", "B")],
        )

    def test_unsupported_font_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported font"):
            layout_text("A", max_width=100, font_name="Missing Font")

    def test_glyphs_are_rendered_in_the_supplied_font_and_preserve_case(self) -> None:
        layout = layout_text("Aa", max_width=300, left=0, top=0)

        self.assertEqual([glyph.character for glyph in layout.glyphs], ["A", "a"])
        self.assertTrue(all(glyph.image.mode == "RGBA" for glyph in layout.glyphs))
        self.assertTrue(all(glyph.image.getchannel("A").getbbox() for glyph in layout.glyphs))
        self.assertNotEqual(layout.glyphs[0].image.tobytes(), layout.glyphs[1].image.tobytes())

    def test_markdown_renders_italic_bold_and_combined_emphasis(self) -> None:
        layout = layout_text("*italic* **bold** ***both***", max_width=500, left=0, top=0)

        self.assertEqual("".join(glyph.character for glyph in layout.glyphs), "italicboldboth")
        self.assertTrue(all(glyph.italic and not glyph.bold for glyph in layout.glyphs[:6]))
        self.assertTrue(all(glyph.bold and not glyph.italic for glyph in layout.glyphs[6:10]))
        self.assertTrue(all(glyph.bold and glyph.italic for glyph in layout.glyphs[10:]))
        self.assertNotEqual(layout.glyphs[0].image.tobytes(), layout_text("i", 500, left=0, top=0).glyphs[0].image.tobytes())

    def test_markdown_nests_and_combines_styles_with_underscores(self) -> None:
        layout = layout_text("__bold _and italic_ bold__", max_width=500, left=0, top=0)
        characters = layout.glyphs

        self.assertEqual("".join(glyph.character for glyph in characters), "boldanditalicbold")
        self.assertTrue(all(glyph.bold and not glyph.italic for glyph in characters[:4]))
        self.assertTrue(all(glyph.bold and glyph.italic for glyph in characters[4:13]))
        self.assertTrue(all(glyph.bold and not glyph.italic for glyph in characters[13:]))

    def test_unmatched_and_escaped_markers_remain_visible(self) -> None:
        layout = layout_text(r"*unclosed \*literal\* _italic_", max_width=500, left=0, top=0)

        self.assertEqual("".join(glyph.character for glyph in layout.glyphs), "*unclosed*literal*italic")
        self.assertTrue(all(not glyph.bold and not glyph.italic for glyph in layout.glyphs[:18]))
        self.assertTrue(all(glyph.italic for glyph in layout.glyphs[18:]))

    def test_unmatched_inner_marker_does_not_cancel_outer_emphasis(self) -> None:
        layout = layout_text("**bold *unclosed**", max_width=500, left=0, top=0)

        self.assertEqual("".join(glyph.character for glyph in layout.glyphs), "bold*unclosed")
        self.assertTrue(all(glyph.bold and not glyph.italic for glyph in layout.glyphs))

    def test_emphasis_width_is_included_in_wrapping(self) -> None:
        regular = layout_text("MMMM", max_width=100, left=0, top=0)
        bold = layout_text("**MMMM**", max_width=100, left=0, top=0)

        self.assertGreater(bold.width, regular.width)
        self.assertGreaterEqual(bold.line_count, regular.line_count)

    def test_words_wrap_as_units_and_long_words_wrap_by_character(self) -> None:
        words = layout_text("A A", max_width=55, left=0, top=0)
        long_word = layout_text("MMMM", max_width=55, left=0, top=0)

        self.assertEqual(words.line_count, 2)
        self.assertEqual(words.glyphs[0].y, 0)
        self.assertGreater(words.glyphs[1].y, words.glyphs[0].y)
        self.assertGreater(long_word.line_count, 1)

    def test_alignment_cues_position_left_center_and_right_lines(self) -> None:
        left = layout_text("A", max_width=200, left=10, top=0)
        center = layout_text("[center]A", max_width=200, left=10, top=0)
        right = layout_text("[right]A", max_width=200, left=10, top=0)

        self.assertGreater(center.glyphs[0].x, left.glyphs[0].x)
        self.assertGreater(right.glyphs[0].x, center.glyphs[0].x)
        self.assertAlmostEqual(right.glyphs[0].x + right.glyphs[0].image.width, 210)

    def test_alignment_change_starts_a_line_and_applies_to_wrapped_lines(self) -> None:
        inline = layout_text("A [right]B", max_width=100, left=10, top=0)
        wrapped = layout_text("[center]A A A", max_width=100, left=10, top=0)
        standalone = layout_text("A\n[center]\nB", max_width=200, left=10, top=0)
        trailing = layout_text("A[center]", max_width=200, left=10, top=0)

        self.assertGreater(inline.glyphs[1].y, inline.glyphs[0].y)
        self.assertAlmostEqual(inline.glyphs[1].x + inline.glyphs[1].image.width, 110)
        self.assertGreaterEqual(wrapped.line_count, 2)
        self.assertEqual(standalone.line_count, 2)
        self.assertEqual(trailing.line_count, 1)
        self.assertGreater(standalone.glyphs[1].x, standalone.glyphs[0].x)
        for line_y in {glyph.y for glyph in wrapped.glyphs}:
            line = [glyph for glyph in wrapped.glyphs if glyph.y == line_y]
            line_center = (min(glyph.x for glyph in line) + max(glyph.x + glyph.image.width for glyph in line)) / 2
            self.assertAlmostEqual(line_center, 60, delta=2)

    def test_export_realigns_wrapped_styled_lines_without_mutating_preview_layout(self) -> None:
        layout = layout_text("[center]A **B** C D\n[right]E", max_width=100, left=20, top=0)
        original_glyph_x = tuple(glyph.x for glyph in layout.glyphs)
        original_stroke_x = tuple(stroke.points[0][0] for stroke in layout.strokes)
        aligned = realign_text_layout(layout, 300)

        self.assertGreaterEqual(layout.line_count, 3)
        self.assertEqual(aligned.line_count, layout.line_count)
        self.assertEqual(tuple(glyph.x for glyph in layout.glyphs), original_glyph_x)
        self.assertEqual(tuple(stroke.points[0][0] for stroke in layout.strokes), original_stroke_x)
        self.assertTrue(any(glyph.bold for glyph in aligned.glyphs))

        lines: dict[int, list[int]] = {}
        for glyph_index, line_index in enumerate(aligned.glyph_lines):
            lines.setdefault(line_index, []).append(glyph_index)
        for indices in lines.values():
            glyphs = [aligned.glyphs[index] for index in indices]
            left = min(glyph.x for glyph in glyphs)
            right = max(glyph.x + glyph.image.width for glyph in glyphs)
            alignment = aligned.glyph_alignments[indices[0]]
            if alignment == "center":
                self.assertAlmostEqual((left + right) / 2, 150)
            else:
                self.assertAlmostEqual(right, 280)
            for index in indices:
                shift = aligned.glyphs[index].x - layout.glyphs[index].x
                self.assertAlmostEqual(
                    aligned.strokes[index].points[0][0] - layout.strokes[index].points[0][0],
                    shift,
                )
                self.assertEqual(aligned.glyphs[index].y, layout.glyphs[index].y)

    def test_alignment_cues_do_not_shift_markdown_pause_positions_or_stage_state(self) -> None:
        document = layout_document(
            "[center] **A[pause 2] B**\n[pan right]\n[right]C[pause]",
            max_width=300,
            left=10,
            top=0,
        )

        self.assertEqual(
            [(block.direction, block.alignment) for block in document.blocks],
            [(None, "left"), ("right", "center")],
        )
        self.assertEqual([(pause.glyph_index, pause.seconds) for pause in document.blocks[0].pauses], [(1, 2)])
        self.assertEqual([(pause.glyph_index, pause.seconds) for pause in document.blocks[1].pauses], [(1, 1)])
        self.assertGreater(document.blocks[0].layout.glyphs[0].x, 10)
        self.assertAlmostEqual(
            document.blocks[1].layout.glyphs[0].x + document.blocks[1].layout.glyphs[0].image.width,
            310,
        )

    def test_whitespace_separates_words_without_becoming_a_glyph(self) -> None:
        one_space = layout_text("A B", max_width=300, left=0, top=0)
        several_spaces = layout_text("A   B", max_width=300, left=0, top=0)

        self.assertEqual(len(one_space.glyphs), 2)
        self.assertEqual(len(several_spaces.glyphs), 2)
        self.assertEqual(one_space.glyphs[1].x, several_spaces.glyphs[1].x)
        self.assertEqual(len(one_space.strokes), 2)

    def test_explicit_newlines_create_separate_lines(self) -> None:
        layout = layout_text("A\nb", max_width=300, left=0, top=0)

        self.assertEqual(layout.line_count, 2)
        self.assertGreater(layout.glyphs[1].y, layout.glyphs[0].y)

    def test_empty_text_has_no_strokes(self) -> None:
        layout = layout_text("", max_width=200)

        self.assertEqual(layout.strokes, ())
        self.assertEqual(layout.glyphs, ())
        self.assertEqual(layout.line_count, 0)

    def test_stage_directions_split_blocks_and_are_removed_from_preview(self) -> None:
        document = layout_document(
            "This is a test. This is only a test.\n\n[pan right]\nEvery good boy does fine.",
            max_width=500,
        )

        self.assertEqual(
            [(block.direction, block.text) for block in document.blocks],
            [
                (None, "This is a test. This is only a test."),
                ("right", "Every good boy does fine."),
            ],
        )
        self.assertEqual(
            "".join(glyph.character for glyph in document.preview.glyphs),
            "Thisisatest.Thisisonlyatest.Everygoodboydoesfine.",
        )
        self.assertTrue(document.has_stage_directions)

    def test_stage_cues_can_prefix_text_and_empty_blocks_are_ignored(self) -> None:
        blocks = parse_stage_directions("[pan down] Second block\n[pan left]\n[pan up] Third block")

        self.assertEqual(
            [(block.direction, block.text) for block in blocks],
            [("down", "Second block"), ("up", "Third block")],
        )

    def test_vertical_pan_cues_accept_mixed_case_and_whitespace(self) -> None:
        blocks = parse_stage_directions("[PaN\tUp] First\n[pan   down]Second")

        self.assertEqual(
            [(block.direction, block.text) for block in blocks],
            [("up", "First"), ("down", "Second")],
        )

    def test_vertical_cues_without_pan_prefix_remain_ordinary_text(self) -> None:
        blocks = parse_stage_directions("[up] First\n[down] Second")

        self.assertEqual(
            [(block.direction, block.text) for block in blocks],
            [(None, "[up] First\n[down] Second")],
        )

    def test_unrecognized_bracketed_text_remains_ordinary_text(self) -> None:
        blocks = parse_stage_directions("[unknown] Keep this text")

        self.assertEqual([(block.direction, block.text) for block in blocks], [(None, "[unknown] Keep this text")])

    def test_pause_cues_are_removed_and_recorded_at_their_glyph_positions(self) -> None:
        document = layout_document("A[pause] B\n[pause 2]\nC[pause 3]", max_width=500)

        self.assertEqual("".join(glyph.character for glyph in document.preview.glyphs), "ABC")
        self.assertEqual(
            [(pause.glyph_index, pause.seconds) for pause in document.blocks[0].pauses],
            [(1, 1), (2, 2), (3, 3)],
        )
        self.assertTrue(document.has_pauses)

    def test_pause_positions_follow_visible_glyphs_inside_markdown(self) -> None:
        document = layout_document("*A[pause 2] B* [pause]C", max_width=500)

        self.assertEqual(document.blocks[0].text, "*A B* C")
        self.assertEqual("".join(glyph.character for glyph in document.preview.glyphs), "ABC")
        self.assertEqual(
            [(pause.glyph_index, pause.seconds) for pause in document.blocks[0].pauses],
            [(1, 2), (2, 1)],
        )
        self.assertTrue(all(glyph.italic for glyph in document.blocks[0].layout.glyphs[:2]))

    def test_pause_positions_count_escaped_markers_as_visible_glyphs(self) -> None:
        document = layout_document(r"\*[pause]A", max_width=500)

        self.assertEqual("".join(glyph.character for glyph in document.preview.glyphs), "*A")
        self.assertEqual(document.blocks[0].pauses[0].glyph_index, 1)

    def test_pause_cues_keep_their_order_around_direction_cues(self) -> None:
        document = layout_document("A\n[pause 2]\n[pan right] [pause]B", max_width=300)

        self.assertEqual([(block.direction, block.text) for block in document.blocks], [(None, "A"), ("right", "B")])
        self.assertEqual([(pause.glyph_index, pause.seconds) for pause in document.blocks[0].pauses], [(1, 2)])
        self.assertEqual([(pause.glyph_index, pause.seconds) for pause in document.blocks[1].pauses], [(0, 1)])

    def test_invalid_pause_cues_remain_ordinary_text(self) -> None:
        blocks = parse_stage_directions("[pause 0] [pause 1.5] [pause -2]")

        self.assertEqual(blocks[0].text, "[pause 0] [pause 1.5] [pause -2]")
        self.assertEqual(blocks[0].pauses, ())


if __name__ == "__main__":
    unittest.main()