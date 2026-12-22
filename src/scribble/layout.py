import math
from dataclasses import dataclass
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


@dataclass(frozen=True)
class _StyledCharacter:
    character: str
    source_index: int
    bold: bool
    italic: bool


@dataclass(frozen=True)
class TextLayout:
    strokes: tuple[Stroke, ...]
    glyphs: tuple[Glyph, ...]
    width: float
    height: float
    line_count: int


@dataclass(frozen=True)
class StagePause:
    glyph_index: int
    seconds: int


@dataclass(frozen=True)
class StageText:
    direction: str | None
    text: str
    pauses: tuple[StagePause, ...]


@dataclass(frozen=True)
class StageLayoutBlock:
    direction: str | None
    text: str
    layout: TextLayout
    pauses: tuple[StagePause, ...]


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


def _parse_inline_markdown(text: str) -> tuple[_StyledCharacter, ...]:
    tokens: list[_InlineToken] = []
    index = 0
    while index < len(text):
        character = text[index]
        if character == "\\" and index + 1 < len(text) and text[index + 1] in "*_":
            tokens.append(_InlineToken(text[index + 1], index))
            index += 2
            continue
        if character in "*_":
            run_end = index + 1
            while run_end < len(text) and text[run_end] == character:
                run_end += 1
            run_length = run_end - index
            if run_length <= 3:
                tokens.append(_InlineToken(text[index:run_end], index, marker=True))
                index = run_end
                continue
        tokens.append(_InlineToken(character, index))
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
                        )
                    )
            continue
        characters.append(
            _StyledCharacter(
                token.value,
                token.source_index,
                any(len(marker) in (2, 3) for marker in active_markers),
                any(len(marker) in (1, 3) for marker in active_markers),
            )
        )
    return tuple(characters)


_STAGE_CUE = re.compile(r"^\s*\[(up|down|left|right)\]\s*(.*)$", re.IGNORECASE)
_PAUSE_CUE = re.compile(r"\[pause(?:\s+(\d+))?\]", re.IGNORECASE)


def parse_stage_directions(text: str) -> tuple[StageText, ...]:
    """Split input into text blocks, removing recognized video directives."""
    blocks: list[StageText] = []
    parts: list[str] = []
    pauses: list[tuple[int, int]] = []
    direction: str | None = None
    line_started = False

    def append_text(value: str) -> None:
        parts.append(value)

    def process_line(line: str, *, is_direction_line: bool = False) -> None:
        nonlocal line_started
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
        nonlocal line_started
        raw_content = "".join(parts)
        leading_whitespace = len(raw_content) - len(raw_content.lstrip())
        content = raw_content.strip()
        if content:
            styled_characters = _parse_inline_markdown(content)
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
            blocks.append(StageText(direction, content, mapped_pauses))
        parts.clear()
        pauses.clear()
        line_started = False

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
            layout_text(stage.text, max_width, font_name=font_name, **layout_options),
            stage.pauses,
        )
        for stage in parse_stage_directions(text)
    )
    preview_text = "\n\n".join(block.text for block in blocks)
    preview = layout_text(preview_text, max_width, font_name=font_name, **layout_options)
    return DocumentLayout(preview, blocks)


def layout_text(
    text: str,
    max_width: float,
    *,
    font_name: str = DEFAULT_FONT_NAME,
    left: float = 48,
    top: float = 54,
    font_size: int = 42,
    character_gap: float = 4,
    word_gap: float = 20,
    line_gap: float = 12,
) -> TextLayout:
    """Render text in the bundled font and position glyphs with wrapping."""
    if not text:
        return TextLayout((), (), left, top, 0)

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

    def new_line() -> None:
        nonlocal x, y, line_count
        x = left
        y += line_advance
        line_count += 1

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

    for character in _parse_inline_markdown(text.replace("\r\n", "\n").replace("\r", "\n")):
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

    return TextLayout(tuple(strokes), tuple(glyphs), widest, max(tallest, y + line_height), line_count)