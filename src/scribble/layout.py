import math
from dataclasses import dataclass, replace
from functools import lru_cache
import re

from PIL import Image, ImageDraw, ImageFont

from .fonts import CODE_FONT_NAME, CODE_FONT_PATH, DEFAULT_FONT_NAME, FONT_PATHS


Point = tuple[float, float]
_INK_COLOR = (38, 59, 74, 255)
CODE_BORDER_PADDING = 8
CODE_BORDER_RADIUS = 6


@dataclass(frozen=True)
class Stroke:
    points: tuple[Point, ...]
    instant: bool = False


@dataclass(frozen=True)
class Glyph:
    character: str
    x: float
    y: float
    image: Image.Image
    bold: bool = False
    italic: bool = False
    code_span: int | None = None


@dataclass(frozen=True)
class CodeRegion:
    bounds: tuple[float, float, float, float]
    start_glyph_index: int


@dataclass(frozen=True)
class _InlineToken:
    value: str
    source_index: int
    marker: bool = False
    alignment: str = "left"
    code: bool = False
    code_span: int | None = None
    monospace: bool = False


@dataclass(frozen=True)
class _StyledCharacter:
    character: str
    source_index: int
    bold: bool
    italic: bool
    alignment: str
    code: bool = False
    code_span: int | None = None
    monospace: bool = False


@dataclass(frozen=True)
class TextLayout:
    strokes: tuple[Stroke, ...]
    glyphs: tuple[Glyph, ...]
    width: float
    height: float
    line_count: int
    glyph_alignments: tuple[str, ...] = ()
    glyph_lines: tuple[int, ...] = ()
    left_margin: float = 48
    code_regions: tuple[CodeRegion, ...] = ()


@dataclass(frozen=True)
class StagePause:
    glyph_index: int
    seconds: int


@dataclass(frozen=True)
class StageText:
    direction: str | None
    text: str
    pauses: tuple[StagePause, ...]
    alignment: str = "left"


@dataclass(frozen=True)
class StageLayoutBlock:
    direction: str | None
    text: str
    layout: TextLayout
    pauses: tuple[StagePause, ...]
    alignment: str = "left"


@dataclass(frozen=True)
class DocumentLayout:
    preview: TextLayout
    blocks: tuple[StageLayoutBlock, ...]
    preview_with_directives: TextLayout | None = None

    @property
    def has_stage_directions(self) -> bool:
        return any(block.direction is not None for block in self.blocks)

    @property
    def has_pauses(self) -> bool:
        return any(block.pauses for block in self.blocks)


@lru_cache(maxsize=24)
def _font(font_name: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        font_path = (
            CODE_FONT_PATH
            if font_name == CODE_FONT_NAME
            else FONT_PATHS[font_name]
        )
    except KeyError as error:
        raise ValueError(f"Unsupported font: {font_name}") from error
    return ImageFont.truetype(str(font_path), size)


def _glyph_metrics(
    character: str,
    font: ImageFont.FreeTypeFont,
    *,
    bold: bool,
    italic: bool,
) -> tuple[float, int, int, int, int]:
    ascent, descent = font.getmetrics()
    stroke_width = max(1, round(font.size / 36)) if bold else 0
    vertical_pad = stroke_width
    shear = 0.22 if italic else 0
    baseline = ascent + vertical_pad
    left_pad = math.ceil(shear * (ascent + descent + 2 * vertical_pad - baseline))
    right_pad = math.ceil(shear * baseline)
    advance = font.getlength(character) + stroke_width + right_pad
    return advance, stroke_width, vertical_pad, left_pad, right_pad


def _render_glyph(
    character: str,
    font: ImageFont.FreeTypeFont,
    *,
    bold: bool = False,
    italic: bool = False,
) -> tuple[Image.Image, float, float, float]:
    advance, stroke_width, vertical_pad, left_pad, right_pad = _glyph_metrics(
        character,
        font,
        bold=bold,
        italic=italic,
    )
    ascent, descent = font.getmetrics()
    left, _top, right, _bottom = font.getbbox(character, anchor="ls", stroke_width=stroke_width)
    width = max(1, math.ceil(font.getlength(character) + stroke_width), right - left)
    height = ascent + descent + 2 * vertical_pad
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(image).text(
        (-left, ascent + vertical_pad),
        character,
        font=font,
        fill=_INK_COLOR,
        anchor="ls",
        stroke_width=stroke_width,
        stroke_fill=_INK_COLOR,
    )
    if italic:
        shear = 0.22
        baseline = ascent + vertical_pad
        image = image.transform(
            (width + left_pad + right_pad, height),
            Image.Transform.AFFINE,
            (1, shear, -left_pad - shear * baseline, 0, 1, 0),
            resample=Image.Resampling.BICUBIC,
        )
    return image, advance, -left_pad, -vertical_pad


_CODE_CUE = re.compile(r"\[(/?)code\]", re.IGNORECASE)
_ALIGNMENT_CUE = re.compile(r"\[(left|center|right)\]", re.IGNORECASE)
_STAGE_CUE = re.compile(r"^\s*\[pan\s+(up|down|left|right)\]\s*(.*)$", re.IGNORECASE)
_STAGE_CUE_PREFIX = re.compile(r"^[ \t]*(?P<cue>\[pan[ \t]+(?:up|down|left|right)\])", re.IGNORECASE)
_PAUSE_CUE = re.compile(r"\[pause(?:\s+(\d+))?\]", re.IGNORECASE)


def _parse_inline_markdown(
    text: str,
    initial_alignment: str = "left",
    *,
    show_directives: bool = False,
) -> tuple[_StyledCharacter, ...]:
    tokens: list[_InlineToken] = []
    index = 0
    alignment = initial_alignment
    line_has_text = False
    alignment_break_pending = False
    alignment_line_pending = False
    in_code = False
    code_span: int | None = None
    next_code_span = 0

    def delimiter_only_line(cue: re.Match[str]) -> tuple[int, int, bool]:
        line_start = text.rfind("\n", 0, cue.start()) + 1
        line_end = text.find("\n", cue.end())
        if line_end < 0:
            line_end = len(text)
        only_delimiter = not text[line_start:cue.start()].strip() and not text[cue.end():line_end].strip()
        return line_start, line_end, only_delimiter

    while index < len(text):
        if show_directives and not in_code and (index == 0 or text[index - 1] == "\n"):
            line_end = text.find("\n", index)
            if line_end < 0:
                line_end = len(text)
            stage_cue = _STAGE_CUE_PREFIX.match(text[index:line_end])
            if stage_cue is not None:
                cue_start = index + stage_cue.start("cue")
                cue_text = stage_cue.group("cue")
                for cue_offset, character in enumerate(cue_text):
                    tokens.append(
                        _InlineToken(
                            character,
                            cue_start + cue_offset,
                            alignment=alignment,
                            monospace=True,
                        )
                    )
                line_has_text = True
                alignment_line_pending = False
                index = cue_start + len(cue_text)
                continue

        code_cue = _CODE_CUE.match(text, index)
        if code_cue is not None:
            is_closing = bool(code_cue.group(1))
            if not is_closing and not in_code:
                in_code = True
                code_span = next_code_span
                next_code_span += 1
                _line_start, line_end, only_delimiter = delimiter_only_line(code_cue)
                if only_delimiter:
                    index = line_end + (line_end < len(text))
                    continue
            elif is_closing and in_code:
                line_start, _line_end, only_delimiter = delimiter_only_line(code_cue)
                if only_delimiter:
                    while tokens and tokens[-1].source_index >= line_start and tokens[-1].code and tokens[-1].value.isspace():
                        tokens.pop()
                    newline_index = line_start - 1
                    if (
                        newline_index >= 0
                        and tokens
                        and tokens[-1].source_index == newline_index
                        and tokens[-1].value == "\n"
                        and tokens[-1].code
                    ):
                        tokens.pop()
                in_code = False
                code_span = None
            else:
                for marker_offset, character in enumerate(code_cue.group()):
                    tokens.append(
                        _InlineToken(
                            character,
                            index + marker_offset,
                            alignment=alignment,
                            code=in_code,
                            code_span=code_span,
                        )
                    )
                    if character == "\n":
                        line_has_text = False
                        alignment_break_pending = False
                    elif not character.isspace():
                        line_has_text = True
                        alignment_line_pending = False
            index = code_cue.end()
            continue
        if in_code:
            character = text[index]
            tokens.append(_InlineToken(character, index, alignment=alignment, code=True, code_span=code_span))
            if character == "\n":
                line_has_text = False
                alignment_break_pending = False
            elif not character.isspace():
                line_has_text = True
                alignment_line_pending = False
            index += 1
            continue
        alignment_cue = _ALIGNMENT_CUE.match(text, index)
        if alignment_cue is not None:
            alignment = alignment_cue.group(1).lower()
            if show_directives:
                if line_has_text:
                    tokens.append(_InlineToken("\n", index, alignment=alignment))
                    line_has_text = False
                alignment_break_pending = False
                alignment_line_pending = False
                for cue_offset, character in enumerate(alignment_cue.group()):
                    tokens.append(
                        _InlineToken(
                            character,
                            index + cue_offset,
                            alignment=alignment,
                            monospace=True,
                        )
                    )
                line_has_text = True
                index = alignment_cue.end()
                continue
            if line_has_text:
                line_has_text = False
                alignment_break_pending = True
                alignment_line_pending = False
            elif not alignment_break_pending:
                alignment_line_pending = True
            index = alignment_cue.end()
            continue
        character = text[index]
        if character == "\n":
            if alignment_line_pending:
                alignment_line_pending = False
                index += 1
                continue
            alignment_break_pending = False
        if character == "\\" and index + 1 < len(text) and text[index + 1] in "*_":
            if alignment_break_pending:
                tokens.append(_InlineToken("\n", index, alignment=alignment))
                alignment_break_pending = False
            tokens.append(_InlineToken(text[index + 1], index, alignment=alignment))
            if not text[index + 1].isspace():
                line_has_text = True
                alignment_line_pending = False
            index += 2
            continue
        if character in "*_":
            run_end = index + 1
            while run_end < len(text) and text[run_end] == character:
                run_end += 1
            run_length = run_end - index
            if run_length <= 3:
                tokens.append(_InlineToken(text[index:run_end], index, marker=True, alignment=alignment))
                index = run_end
                continue
        if alignment_break_pending and not character.isspace():
            tokens.append(_InlineToken("\n", index, alignment=alignment))
            alignment_break_pending = False
        tokens.append(_InlineToken(character, index, alignment=alignment))
        if character == "\n":
            line_has_text = False
        elif not character.isspace():
            line_has_text = True
            alignment_line_pending = False
        index += 1

    marker_pairs: dict[int, int] = {}
    marker_openings: dict[str, int] = {}
    for token_index, token in enumerate(tokens):
        if not token.marker:
            continue
        opening_index = marker_openings.pop(token.value, None)
        if opening_index is not None:
            marker_pairs[opening_index] = token_index
            marker_pairs[token_index] = opening_index
        else:
            marker_openings[token.value] = token_index

    marker_ranges = tuple(
        (opening_index, closing_index, tokens[opening_index].value)
        for opening_index, closing_index in marker_pairs.items()
        if opening_index < closing_index
    )

    characters: list[_StyledCharacter] = []
    for token_index, token in enumerate(tokens):
        active_markers = [
            marker
            for opening_index, closing_index, marker in marker_ranges
            if opening_index < token_index < closing_index
        ]
        if token.marker:
            if token_index not in marker_pairs:
                for marker_offset, character in enumerate(token.value):
                    characters.append(
                        _StyledCharacter(
                            character,
                            token.source_index + marker_offset,
                            not token.code and not token.monospace and any(len(marker) in (2, 3) for marker in active_markers),
                            not token.code and not token.monospace and any(len(marker) in (1, 3) for marker in active_markers),
                            token.alignment,
                            token.code,
                            token.code_span,
                            token.monospace,
                        )
                    )
            continue
        characters.append(
            _StyledCharacter(
                token.value,
                token.source_index,
                not token.code and not token.monospace and any(len(marker) in (2, 3) for marker in active_markers),
                not token.code and not token.monospace and any(len(marker) in (1, 3) for marker in active_markers),
                token.alignment,
                token.code,
                token.code_span,
                token.monospace,
            )
        )
    return tuple(characters)


def _code_character_mask(text: str, in_code: bool) -> tuple[tuple[bool, ...], bool]:
    mask = [False] * len(text)
    index = 0
    while index < len(text):
        code_cue = _CODE_CUE.match(text, index)
        if code_cue is not None:
            cue_end = code_cue.end()
            is_closing = bool(code_cue.group(1))
            if not is_closing and in_code:
                mask[index:cue_end] = [True] * (cue_end - index)
            elif is_closing and in_code:
                in_code = False
            elif not is_closing:
                in_code = True
            index = cue_end
            continue
        mask[index] = in_code
        index += 1
    return tuple(mask), in_code


def _preview_text_with_directives(text: str) -> str:
    lines: list[str] = []
    in_code = False
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    for line in normalized.split("\n"):
        code_mask, in_code = _code_character_mask(line, in_code)
        removed = {
            index
            for cue in _PAUSE_CUE.finditer(line)
            if not any(code_mask[cue.start():cue.end()])
            and (cue.group(1) is None or int(cue.group(1)) > 0)
            for index in range(cue.start(), cue.end())
        }
        lines.append("".join(character for index, character in enumerate(line) if index not in removed))
    return "\n".join(lines)


def parse_stage_directions(text: str) -> tuple[StageText, ...]:
    """Split input into text blocks, removing recognized video directives."""
    blocks: list[StageText] = []
    parts: list[str] = []
    pauses: list[tuple[int, int]] = []
    direction: str | None = None
    line_started = False
    alignment = "left"
    block_alignment = "left"
    in_code = False

    def append_text(value: str) -> None:
        parts.append(value)

    def process_line(line: str, *, is_direction_line: bool = False) -> None:
        nonlocal alignment, line_started, in_code
        code_mask, in_code = _code_character_mask(line, in_code)
        pause_cues = [
            cue
            for cue in _PAUSE_CUE.finditer(line)
            if not any(code_mask[cue.start():cue.end()])
        ]
        alignment_cues = [
            cue
            for cue in _ALIGNMENT_CUE.finditer(line)
            if not any(code_mask[cue.start():cue.end()])
        ]
        tokens: list[tuple[str, int | None]] = []
        cursor = 0
        for cue in pause_cues:
            tokens.append((line[cursor:cue.start()], None))
            seconds = int(cue.group(1)) if cue.group(1) is not None else 1
            tokens.append((cue.group(0), seconds if seconds > 0 else None))
            cursor = cue.end()
        tokens.append((line[cursor:], None))
        has_pause = any(seconds is not None for _, seconds in tokens)
        line_text = "".join(value for value, seconds in tokens if seconds is None)
        pause_only = has_pause and not line_text.strip()
        for cue in alignment_cues:
            alignment = cue.group(1).lower()
        removed_spans = tuple((cue.start(), cue.end()) for cue in pause_cues if cue.group(1) is None or int(cue.group(1)) > 0)
        removed_spans += tuple((cue.start(), cue.end()) for cue in alignment_cues)
        alignment_only = bool(alignment_cues) and not "".join(
            character
            for character_index, character in enumerate(line)
            if not any(start <= character_index < end for start, end in removed_spans)
        ).strip()

        if alignment_only:
            for value, seconds in tokens:
                if seconds is None:
                    append_text(value)
                else:
                    pauses.append((sum(map(len, parts)), seconds))
            line_started = False
            return

        if not is_direction_line and not pause_only:
            if line_started:
                append_text("\n")
            line_started = True

        for value, seconds in tokens:
            if seconds is None:
                if not pause_only:
                    append_text(value)
            else:
                pauses.append((sum(map(len, parts)), seconds))
        if is_direction_line and line_text.strip():
            line_started = True

    def finish_block() -> None:
        nonlocal block_alignment, line_started
        raw_content = "".join(parts)
        leading_whitespace = len(raw_content) - len(raw_content.lstrip())
        content = raw_content.strip()
        if content:
            styled_characters = _parse_inline_markdown(content, block_alignment)
            mapped_pauses = tuple(
                StagePause(
                    sum(
                        not character.character.isspace() and character.source_index < source_offset - leading_whitespace
                        for character in styled_characters
                    ),
                    seconds,
                )
                for source_offset, seconds in pauses
            )
            blocks.append(StageText(direction, content, mapped_pauses, block_alignment))
        parts.clear()
        pauses.clear()
        line_started = False
        block_alignment = alignment

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    for line in normalized.split("\n"):
        line_starts_in_code = in_code
        cue = _STAGE_CUE.match(line) if not line_starts_in_code else None
        if cue is not None:
            finish_block()
            direction = cue.group(1).lower()
            process_line(cue.group(2), is_direction_line=True)
        else:
            process_line(line)
    finish_block()
    return tuple(blocks)


def layout_document(
    text: str,
    max_width: float,
    *,
    font_name: str = DEFAULT_FONT_NAME,
    show_directives: bool = False,
    **layout_options: float,
) -> DocumentLayout:
    """Build cue-free live preview and individual layouts for video stages."""
    blocks = tuple(
        StageLayoutBlock(
            stage.direction,
            stage.text,
            layout_text(
                stage.text,
                max_width,
                font_name=font_name,
                initial_alignment=stage.alignment,
                **layout_options,
            ),
            stage.pauses,
            stage.alignment,
        )
        for stage in parse_stage_directions(text)
    )
    preview_text = "\n\n".join(block.text for block in blocks)
    preview = layout_text(preview_text, max_width, font_name=font_name, **layout_options)
    preview_with_directives = None
    if show_directives:
        preview_with_directives = layout_text(
            _preview_text_with_directives(text),
            max_width,
            font_name=font_name,
            show_directives=True,
            **layout_options,
        )
    return DocumentLayout(preview, blocks, preview_with_directives)


def realign_text_layout(layout: TextLayout, viewport_width: float) -> TextLayout:
    """Re-align existing centered and right-aligned lines within an export viewport."""
    if (
        not layout.glyphs
        or len(layout.glyph_alignments) != len(layout.glyphs)
        or len(layout.glyph_lines) != len(layout.glyphs)
    ):
        return layout

    margin = min(max(0.0, layout.left_margin), max(0.0, viewport_width / 2))
    line_indices: dict[int, list[int]] = {}
    for glyph_index, line_index in enumerate(layout.glyph_lines):
        line_indices.setdefault(line_index, []).append(glyph_index)

    glyphs = list(layout.glyphs)
    strokes = list(layout.strokes)
    glyph_shifts = [0.0] * len(glyphs)
    for indices in line_indices.values():
        alignment = layout.glyph_alignments[indices[0]]
        if alignment == "left":
            continue
        line_left = min(glyphs[index].x for index in indices)
        line_right = max(glyphs[index].x + glyphs[index].image.width for index in indices)
        if alignment == "center":
            shift = viewport_width / 2 - (line_left + line_right) / 2
        else:
            shift = viewport_width - margin - line_right
        for index in indices:
            glyph = glyphs[index]
            glyphs[index] = replace(glyph, x=glyph.x + shift)
            glyph_shifts[index] = shift
            stroke = strokes[index]
            strokes[index] = replace(stroke, points=tuple((x + shift, y) for x, y in stroke.points))

    code_regions = tuple(
        replace(
            region,
            bounds=(
                region.bounds[0] + glyph_shifts[region.start_glyph_index],
                region.bounds[1],
                region.bounds[2] + glyph_shifts[region.start_glyph_index],
                region.bounds[3],
            ),
        )
        for region in layout.code_regions
    )
    width = max(
        max(glyph.x + glyph.image.width for glyph in glyphs),
        max((region.bounds[2] for region in code_regions), default=0),
    )
    return replace(layout, strokes=tuple(strokes), glyphs=tuple(glyphs), width=width, code_regions=code_regions)


def realign_document_layout(document: DocumentLayout, viewport_width: float) -> DocumentLayout:
    """Return a document whose preview and stage layouts fit the export viewport."""
    blocks = tuple(replace(block, layout=realign_text_layout(block.layout, viewport_width)) for block in document.blocks)
    preview_with_directives = (
        realign_text_layout(document.preview_with_directives, viewport_width)
        if document.preview_with_directives is not None
        else None
    )
    return replace(
        document,
        preview=realign_text_layout(document.preview, viewport_width),
        blocks=blocks,
        preview_with_directives=preview_with_directives,
    )


def layout_text(
    text: str,
    max_width: float,
    *,
    font_name: str = DEFAULT_FONT_NAME,
    initial_alignment: str = "left",
    show_directives: bool = False,
    left: float = 48,
    top: float = 54,
    font_size: int = 42,
    character_gap: float = 4,
    word_gap: float = 20,
    line_gap: float = 12,
) -> TextLayout:
    """Render text in the bundled font and position glyphs with wrapping."""
    if not text:
        return TextLayout((), (), left, top, 0, left_margin=left)

    font = _font(font_name, font_size)
    code_font = _font(CODE_FONT_NAME, font_size)
    ascent = max(font.getmetrics()[0], code_font.getmetrics()[0])
    descent = max(font.getmetrics()[1], code_font.getmetrics()[1])
    line_height = ascent + descent
    line_advance = line_height + line_gap
    line_limit = left + max(1, max_width)
    x = left
    y = top
    widest = left
    tallest = top + line_height
    line_count = 1
    glyphs: list[Glyph] = []
    strokes: list[Stroke] = []
    glyph_alignments: list[str] = []
    glyph_lines: list[int] = []
    line_start_index = 0
    line_index = 0

    def align_current_line() -> None:
        nonlocal line_start_index, widest
        line_end_index = len(glyphs)
        if line_end_index == line_start_index:
            return
        line_glyphs = glyphs[line_start_index:line_end_index]
        line_left = min(glyph.x for glyph in line_glyphs)
        line_right = max(glyph.x + glyph.image.width for glyph in line_glyphs)
        line_alignment = glyph_alignments[line_start_index]
        if line_alignment == "center":
            shift = (left + line_limit - line_right - line_left) / 2
        elif line_alignment == "right":
            shift = line_limit - line_right
        else:
            shift = 0
        if shift:
            for glyph_index in range(line_start_index, line_end_index):
                glyph = glyphs[glyph_index]
                glyphs[glyph_index] = Glyph(
                    glyph.character,
                    glyph.x + shift,
                    glyph.y,
                    glyph.image,
                    glyph.bold,
                    glyph.italic,
                    glyph.code_span,
                )
                stroke = strokes[glyph_index]
                strokes[glyph_index] = replace(stroke, points=tuple((x + shift, y) for x, y in stroke.points))
            line_right += shift
        widest = max(widest, line_right)
        line_start_index = line_end_index

    def new_line() -> None:
        nonlocal x, y, line_count, line_index
        align_current_line()
        x = left
        y += line_advance
        line_count += 1
        line_index += 1

    def character_font(character: _StyledCharacter) -> ImageFont.FreeTypeFont:
        return code_font if character.code or character.monospace else font

    def word_width(word: list[_StyledCharacter]) -> float:
        return sum(
            _glyph_metrics(
                character.character,
                character_font(character),
                bold=character.bold,
                italic=character.italic,
            )[0]
            for character in word
        ) + character_gap * max(0, len(word) - 1)

    def draw_character(character: _StyledCharacter) -> None:
        nonlocal x, widest, tallest
        active_font = character_font(character)
        font_ascent = active_font.getmetrics()[0]
        image, advance, offset_x, offset_y = _render_glyph(
            character.character,
            active_font,
            bold=character.bold,
            italic=character.italic,
        )
        glyph_x = x + offset_x
        glyph_y = y + ascent - font_ascent + offset_y
        glyph = Glyph(character.character, glyph_x, glyph_y, image, character.bold, character.italic, character.code_span)
        glyphs.append(glyph)
        glyph_alignments.append(character.alignment)
        glyph_lines.append(line_index)
        baseline = glyph_y + font_ascent + max(1, round(active_font.size / 36)) if character.bold else glyph_y + font_ascent
        strokes.append(Stroke(((glyph_x, baseline), (glyph_x + image.width, baseline)), instant=character.monospace))
        widest = max(widest, glyph_x + image.width)
        tallest = max(tallest, glyph_y + image.height)
        x += advance + character_gap

    paragraphs: list[list[tuple[list[_StyledCharacter], tuple[_StyledCharacter | None, ...]]]] = [[]]
    word: list[_StyledCharacter] = []
    pending_gap: list[_StyledCharacter | None] = []

    def finish_word() -> None:
        if word:
            paragraphs[-1].append((word.copy(), tuple(pending_gap)))
            word.clear()
            pending_gap.clear()

    for character in _parse_inline_markdown(
        text.replace("\r\n", "\n").replace("\r", "\n"),
        initial_alignment,
        show_directives=show_directives,
    ):
        if character.character == "\n":
            finish_word()
            pending_gap.clear()
            paragraphs.append([])
        elif character.character.isspace():
            finish_word()
            if (character.code or character.monospace) and character.character in " \t":
                pending_gap.append(character)
            elif character.code or character.monospace:
                pending_gap.append(replace(character, character=" "))
            elif not pending_gap or pending_gap[-1] is not None:
                pending_gap.append(None)
        else:
            word.append(character)
    finish_word()

    def gap_width(gap: tuple[_StyledCharacter | None, ...], position: float) -> float:
        width = 0.0
        for spacing in gap:
            if spacing is None:
                if position + width > left:
                    width += word_gap
            elif spacing.character == "\t":
                cell_width = code_font.getlength(" ") + character_gap
                tab_width = 4 * cell_width
                column = (position + width - left) / cell_width
                width += (math.floor(column / 4) + 1) * tab_width - column * cell_width
            else:
                width += code_font.getlength(" ") + character_gap
        return width

    for paragraph_index, paragraph in enumerate(paragraphs):
        for paragraph_word, gap in paragraph:
            measured_width = word_width(paragraph_word)
            spacing = gap_width(gap, x)
            if x > left and x + spacing + measured_width > line_limit:
                new_line()
                spacing = 0 if all(item is None for item in gap) else gap_width(gap, x)
            x += spacing

            for character in paragraph_word:
                advance = _glyph_metrics(
                    character.character,
                    character_font(character),
                    bold=character.bold,
                    italic=character.italic,
                )[0]
                if x > left and x + advance > line_limit:
                    new_line()
                draw_character(character)

        if paragraph_index < len(paragraphs) - 1:
            new_line()

    align_current_line()
    code_glyph_indices: dict[int, list[int]] = {}
    for glyph_index, glyph in enumerate(glyphs):
        if glyph.code_span is not None:
            code_glyph_indices.setdefault(glyph.code_span, []).append(glyph_index)
    code_regions = tuple(
        CodeRegion(
            (
                min(glyphs[index].x for index in indices) - CODE_BORDER_PADDING,
                min(glyphs[index].y for index in indices) - CODE_BORDER_PADDING,
                max(glyphs[index].x + glyphs[index].image.width for index in indices) + CODE_BORDER_PADDING,
                max(glyphs[index].y + glyphs[index].image.height for index in indices) + CODE_BORDER_PADDING,
            ),
            indices[0],
        )
        for indices in code_glyph_indices.values()
    )
    widest = max(widest, max((region.bounds[2] for region in code_regions), default=widest))
    tallest = max(tallest, max((region.bounds[3] for region in code_regions), default=tallest))
    return TextLayout(
        tuple(strokes),
        tuple(glyphs),
        widest,
        max(tallest, y + line_height),
        line_count,
        tuple(glyph_alignments),
        tuple(glyph_lines),
        left,
        code_regions,
    )