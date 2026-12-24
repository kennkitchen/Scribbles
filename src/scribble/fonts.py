from pathlib import Path


FONT_FILES = {
    "Architects Daughter": "ArchitectsDaughter-Regular.ttf",
    "Coming Soon": "ComingSoon-Regular.ttf",
    "Covered By Your Grace": "CoveredByYourGrace-Regular.ttf",
    "Fuzzy Bubbles": "FuzzyBubbles-Regular.ttf",
    "Handlee": "Handlee-Regular.ttf",
    "Permanent Marker": "PermanentMarker-Regular.ttf",
}
FONT_NAMES = tuple(FONT_FILES)
DEFAULT_FONT_NAME = FONT_NAMES[0]
FONT_DIR = Path(__file__).with_name("fonts")
FONT_PATHS = {name: FONT_DIR / filename for name, filename in FONT_FILES.items()}
CODE_FONT_NAME = "Myna Nerd Font"
CODE_FONT_PATH = FONT_DIR / "MynaNerdFont-Regular.otf"