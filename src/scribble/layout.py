import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont


Point = tuple[float, float]
_FONT_PATH = Path(__file__).with_name("ArchitectsDaughter-Regular.ttf")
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


@lru_cache(maxsize=4)
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(_FONT_PATH), size)


def _render_glyph(character: str, font: ImageFont.FreeTypeFont) -> tuple[Image.Image, float]:
    ascent, descent = font.getmetrics()
    advance = font.getlength(character)
    left, top, right, bottom = font.getbbox(character, anchor="ls")
    width = max(1, math.ceil(advance), right - left)
    image = Image.new("RGBA", (width, ascent + descent), (0, 0, 0, 0))
    ImageDraw.Draw(image).text((-left, ascent), character, font=font, fill=_INK_COLOR, anchor="ls")
    return image, advance


_STAGE_CUE = re.compile(r"^\s*\[(up|down|left|right)\]\s*(.*)$", re.IGNORECASE)
_PAUSE_CUE = re.compile(r"\[pause(?:\s+(\d+))?\]", re.IGNORECASE)


def parse_stage_directions(text: str) -> tuple[StageText, ...]:
    """Split input into text blocks, removing recognized video directives."""
    blocks: list[StageText] = []
    parts: list[str] = []
    pauses: list[StagePause] = []
    direction: str | None = None
    glyph_count = 0
    line_started = False

    def append_text(value: str) -> None:
        nonlocal glyph_count
        parts.append(value)
        glyph_count += sum(not character.isspace() for character in value)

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
                pauses.append(StagePause(glyph_count, seconds))
        if is_direction_line and line_text.strip():
            line_started = True

    def finish_block() -> None:
        nonlocal glyph_count, line_started
        content = "".join(parts).strip()
        if content:
            blocks.append(StageText(direction, content, tuple(pauses)))
        parts.clear()
        pauses.clear()
        glyph_count = 0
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


def layout_document(text: str, max_width: float, **layout_options: float) -> DocumentLayout:
    """Build cue-free live preview and individual layouts for video stages."""
    blocks = tuple(
        StageLayoutBlock(stage.direction, stage.text, layout_text(stage.text, max_width, **layout_options), stage.pauses)
        for stage in parse_stage_directions(text)
    )
    preview_text = "\n\n".join(block.text for block in blocks)
    preview = layout_text(preview_text, max_width, **layout_options)
    return DocumentLayout(preview, blocks)


def layout_text(
    text: str,
    max_width: float,
    *,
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

    font = _font(font_size)
    ascent, descent = font.getmetrics()
    line_height = ascent + descent
    line_advance = line_height + line_gap
    line_limit = left + max(1, max_width)
    x = left
    y = top
    widest = left
    line_count = 1
    glyphs: list[Glyph] = []
    strokes: list[Stroke] = []

    def new_line() -> None:
        nonlocal x, y, line_count
        x = left
        y += line_advance
        line_count += 1

    def word_width(word: str) -> float:
        return sum(font.getlength(character) for character in word) + character_gap * max(0, len(word) - 1)

    def draw_character(character: str) -> None:
        nonlocal x, widest
        image, advance = _render_glyph(character, font)
        glyph = Glyph(character, x, y, image)
        glyphs.append(glyph)
        baseline = y + ascent
        strokes.append(Stroke(((x, baseline), (x + image.width, baseline))))
        widest = max(widest, x + image.width)
        x += advance + character_gap

    paragraphs = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for paragraph_index, paragraph in enumerate(paragraphs):
        words = paragraph.split()
        for word_index, word in enumerate(words):
            measured_width = word_width(word)
            if x > left and x + word_gap + measured_width > line_limit:
                new_line()
            elif x > left and word_index > 0:
                x += word_gap

            for character in word:
                advance = font.getlength(character)
                if x > left and x + advance > line_limit:
                    new_line()
                draw_character(character)

        if paragraph_index < len(paragraphs) - 1:
            new_line()

    return TextLayout(tuple(strokes), tuple(glyphs), widest, y + line_height, line_count)