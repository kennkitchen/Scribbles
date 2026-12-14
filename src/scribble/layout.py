import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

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