import math
from dataclasses import dataclass, replace
from functools import lru_cache
import re

from PIL import Image, ImageDraw, ImageFont

from .fonts import DEFAULT_FONT_NAME, FONT_PATHS


Point = tuple[float, float]
_INK_COLOR = (38, 59, 74, 255)


@dataclass(frozen=True)
class Stroke:
    points: tuple[Point, ...]


@dataclass(frozen=True)
class Glyph:
    character: str
    x: float
    y: float
    image: Image.Image
    bold: bool = False
    italic: bool = False


@dataclass(frozen=True)
class _InlineToken:
    value: str
    source_index: int
    marker: bool = False
    alignment: str = "left"


@dataclass(frozen=True)
class _StyledCharacter:
    character: str
    source_index: int
    bold: bool
    italic: bool
    alignment: str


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

    @property
    def has_stage_directions(self) -> bool:
        return any(block.direction is not None for block in self.blocks)

    @property
    def has_pauses(self) -> bool:
        return any(block.pauses for block in self.blocks)


@lru_cache(maxsize=24)
def _font(font_name: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        font_path = FONT_PATHS[font_name]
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


_ALIGNMENT_CUE = re.compile(r"\[(left|center|right)\]", re.IGNORECASE)


def _parse_inline_markdown(text: str, initial_alignment: str = "left") -> tuple[_StyledCharacter, ...]:
    tokens: list[_InlineToken] = []
    index = 0
    alignment = initial_alignment
    line_has_text = False
    alignment_break_pending = False
    alignment_line_pending = False
    while index < len(text):
        alignment_cue = _ALIGNMENT_CUE.match(text, index)
        if alignment_cue is not None:
            alignment = alignment_cue.group(1).lower()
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
                            any(len(marker) in (2, 3) for marker in active_markers),
                            any(len(marker) in (1, 3) for marker in active_markers),
                            token.alignment,
                        )
                    )
            continue
        characters.append(
            _StyledCharacter(
                token.value,
                token.source_index,
                any(len(marker) in (2, 3) for marker in active_markers),
                any(len(marker) in (1, 3) for marker in active_markers),
                token.alignment,
            )
        )
    return tuple(characters)


_STAGE_CUE = re.compile(r"^\s*\[pan\s+(up|down|left|right)\]\s*(.*)$", re.IGNORECASE)
_PAUSE_CUE = re.compile(r"\[pause(?:\s+(\d+))?\]", re.IGNORECASE)


def parse_stage_directions(text: str) -> tuple[StageText, ...]:
    """Split input into text blocks, removing recognized video directives."""
    blocks: list[StageText] = []
    parts: list[str] = []
    pauses: list[tuple[int, int]] = []
    direction: str | None = None
    line_started = False
    alignment = "left"
    block_alignment = "left"

    def append_text(value: str) -> None:
        parts.append(value)

    def process_line(line: str, *, is_direction_line: bool = False) -> None:
        nonlocal alignment, line_started
        tokens: list[tuple[str, int | None]] = []
        cursor = 0
        for cue in _PAUSE_CUE.finditer(line):
            tokens.append((line[cursor:cue.start()], None))
            seconds = int(cue.group(1)) if cue.group(1) is not None else 1
            tokens.append((cue.group(0), seconds if seconds > 0 else None))
            cursor = cue.end()
        tokens.append((line[cursor:], None))
        has_pause = any(seconds is not None for _, seconds in tokens)
        line_text = "".join(value for value, seconds in tokens if seconds is None)
        pause_only = has_pause and not line_text.strip()
        for cue in _ALIGNMENT_CUE.finditer(line_text):
            alignment = cue.group(1).lower()
        alignment_only = bool(_ALIGNMENT_CUE.search(line_text)) and not _ALIGNMENT_CUE.sub("", line_text).strip()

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
        cue = _STAGE_CUE.match(line)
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
    return DocumentLayout(preview, blocks)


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
            stroke = strokes[index]
            strokes[index] = Stroke(tuple((x + shift, y) for x, y in stroke.points))

    width = max(glyph.x + glyph.image.width for glyph in glyphs)
    return replace(layout, strokes=tuple(strokes), glyphs=tuple(glyphs), width=width)


def realign_document_layout(document: DocumentLayout, viewport_width: float) -> DocumentLayout:
    """Return a document whose preview and stage layouts fit the export viewport."""
    blocks = tuple(replace(block, layout=realign_text_layout(block.layout, viewport_width)) for block in document.blocks)
    return replace(document, preview=realign_text_layout(document.preview, viewport_width), blocks=blocks)


def layout_text(
    text: str,
    max_width: float,
    *,
    font_name: str = DEFAULT_FONT_NAME,
    initial_alignment: str = "left",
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
    ascent, descent = font.getmetrics()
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
                )
                stroke = strokes[glyph_index]
                strokes[glyph_index] = Stroke(tuple((x + shift, y) for x, y in stroke.points))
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

    def word_width(word: list[_StyledCharacter]) -> float:
        return sum(
            _glyph_metrics(
                character.character,
                font,
                bold=character.bold,
                italic=character.italic,
            )[0]
            for character in word
        ) + character_gap * max(0, len(word) - 1)

    def draw_character(character: _StyledCharacter) -> None:
        nonlocal x, widest, tallest
        image, advance, offset_x, offset_y = _render_glyph(
            character.character,
            font,
            bold=character.bold,
            italic=character.italic,
        )
        glyph_x = x + offset_x
        glyph_y = y + offset_y
        glyph = Glyph(character.character, glyph_x, glyph_y, image, character.bold, character.italic)
        glyphs.append(glyph)
        glyph_alignments.append(character.alignment)
        glyph_lines.append(line_index)
        baseline = glyph_y + ascent + max(1, round(font.size / 36)) if character.bold else glyph_y + ascent
        strokes.append(Stroke(((glyph_x, baseline), (glyph_x + image.width, baseline))))
        widest = max(widest, glyph_x + image.width)
        tallest = max(tallest, glyph_y + image.height)
        x += advance + character_gap

    paragraphs: list[list[list[_StyledCharacter]]] = [[]]
    word: list[_StyledCharacter] = []

    def finish_word() -> None:
        if word:
            paragraphs[-1].append(word.copy())
            word.clear()

    for character in _parse_inline_markdown(
        text.replace("\r\n", "\n").replace("\r", "\n"),
        initial_alignment,
    ):
        if character.character == "\n":
            finish_word()
            paragraphs.append([])
        elif character.character.isspace():
            finish_word()
        else:
            word.append(character)
    finish_word()

    for paragraph_index, paragraph in enumerate(paragraphs):
        for word_index, paragraph_word in enumerate(paragraph):
            measured_width = word_width(paragraph_word)
            if x > left and x + word_gap + measured_width > line_limit:
                new_line()
            elif x > left and word_index > 0:
                x += word_gap

            for character in paragraph_word:
                advance = _glyph_metrics(
                    character.character,
                    font,
                    bold=character.bold,
                    italic=character.italic,
                )[0]
                if x > left and x + advance > line_limit:
                    new_line()
                draw_character(character)

        if paragraph_index < len(paragraphs) - 1:
            new_line()

    align_current_line()
    return TextLayout(
        tuple(strokes),
        tuple(glyphs),
        widest,
        max(tallest, y + line_height),
        line_count,
        tuple(glyph_alignments),
        tuple(glyph_lines),
        left,
    )