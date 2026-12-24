import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .fonts import DEFAULT_FONT_NAME, FONT_NAMES


SETTINGS_PATH = Path(__file__).resolve().parents[2] / ".settings"


@dataclass(frozen=True)
class AppSettings:
    show_hand: bool = True
    zoom_out_at_end: bool = True
    extra_seconds_at_end: int = 0
    aspect_ratio: str = "16:9"
    font: str = DEFAULT_FONT_NAME
    last_folder: str | None = None


_SETTING_KEYS = (
    "SHOWHAND",
    "ZOOMOUTATEND",
    "EXTRASECONDSATEND",
    "VIDEOASPECTRATIO",
    "FONT",
    "LASTFOLDER",
)


def load_settings(path: Path = SETTINGS_PATH) -> AppSettings:
    settings = AppSettings()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return settings

    values = {
        "SHOWHAND": settings.show_hand,
        "ZOOMOUTATEND": settings.zoom_out_at_end,
        "EXTRASECONDSATEND": settings.extra_seconds_at_end,
        "VIDEOASPECTRATIO": settings.aspect_ratio,
        "FONT": settings.font,
        "LASTFOLDER": settings.last_folder,
    }
    for line in lines:
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        normalized_value = value.casefold()
        if key in ("SHOWHAND", "ZOOMOUTATEND"):
            if normalized_value in ("yes", "no"):
                values[key] = normalized_value == "yes"
        elif key == "EXTRASECONDSATEND":
            if len(normalized_value) == 1 and normalized_value in "0123456789":
                seconds = int(normalized_value)
                values[key] = seconds
        elif key == "VIDEOASPECTRATIO":
            if normalized_value == "43":
                values[key] = "4:3"
            elif normalized_value == "169":
                values[key] = "16:9"
        elif key == "FONT" and normalized_value in {font_name.casefold() for font_name in FONT_NAMES}:
            values[key] = next(font_name for font_name in FONT_NAMES if font_name.casefold() == normalized_value)
        elif key == "LASTFOLDER":
            try:
                last_folder = json.loads(value)
            except json.JSONDecodeError:
                continue
            if last_folder is None or (isinstance(last_folder, str) and Path(last_folder).is_absolute()):
                values[key] = last_folder

    return AppSettings(
        show_hand=values["SHOWHAND"],
        zoom_out_at_end=values["ZOOMOUTATEND"],
        extra_seconds_at_end=values["EXTRASECONDSATEND"],
        aspect_ratio=values["VIDEOASPECTRATIO"],
        font=values["FONT"],
        last_folder=values["LASTFOLDER"],
    )


def save_settings(settings: AppSettings, path: Path = SETTINGS_PATH) -> None:
    if type(settings.show_hand) is not bool or type(settings.zoom_out_at_end) is not bool:
        raise ValueError("Boolean settings must be true or false.")
    if type(settings.extra_seconds_at_end) is not int or not 0 <= settings.extra_seconds_at_end <= 9:
        raise ValueError("Extra seconds at end must be an integer from 0 to 9.")
    if settings.aspect_ratio not in ("4:3", "16:9"):
        raise ValueError("Video aspect ratio must be 4:3 or 16:9.")
    if settings.font not in FONT_NAMES:
        raise ValueError("Font must be one of the supported font names.")
    if settings.last_folder is not None and (
        not isinstance(settings.last_folder, str) or not Path(settings.last_folder).is_absolute()
    ):
        raise ValueError("Last folder must be an absolute path or None.")

    serialized = {
        "SHOWHAND": "yes" if settings.show_hand else "no",
        "ZOOMOUTATEND": "yes" if settings.zoom_out_at_end else "no",
        "EXTRASECONDSATEND": str(settings.extra_seconds_at_end),
        "VIDEOASPECTRATIO": "43" if settings.aspect_ratio == "4:3" else "169",
        "FONT": settings.font,
        "LASTFOLDER": json.dumps(settings.last_folder, ensure_ascii=False),
    }
    try:
        original_lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except FileNotFoundError:
        original_lines = []

    remaining = set(_SETTING_KEYS)
    output_lines: list[str] = []
    for line in original_lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key = line.split("=", 1)[0].strip()
            if key in serialized:
                if key in remaining:
                    output_lines.append(f"{key}={serialized[key]}\n")
                    remaining.remove(key)
                continue
        output_lines.append(line)

    for key in _SETTING_KEYS:
        if key in remaining:
            if output_lines and not output_lines[-1].endswith(("\n", "\r")):
                output_lines[-1] += "\n"
            output_lines.append(f"{key}={serialized[key]}\n")

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.writelines(output_lines)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, path)
    except BaseException:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise