import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


SETTINGS_PATH = Path(__file__).resolve().parents[2] / ".settings"


@dataclass(frozen=True)
class AppSettings:
    show_hand: bool = True
    zoom_out_at_end: bool = True
    extra_seconds_at_end: int = 0
    aspect_ratio: str = "16:9"


_SETTING_KEYS = (
    "SHOWHAND",
    "ZOOMOUTATEND",
    "EXTRASECONDSATEND",
    "VIDEOASPECTRATIO",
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
    }
    for line in lines:
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        value = value.casefold()
        if key in ("SHOWHAND", "ZOOMOUTATEND"):
            if value in ("yes", "no"):
                values[key] = value == "yes"
        elif key == "EXTRASECONDSATEND":
            if len(value) == 1 and value in "0123456789":
                seconds = int(value)
                values[key] = seconds
        elif key == "VIDEOASPECTRATIO":
            if value == "43":
                values[key] = "4:3"
            elif value == "169":
                values[key] = "16:9"

    return AppSettings(
        show_hand=values["SHOWHAND"],
        zoom_out_at_end=values["ZOOMOUTATEND"],
        extra_seconds_at_end=values["EXTRASECONDSATEND"],
        aspect_ratio=values["VIDEOASPECTRATIO"],
    )


def save_settings(settings: AppSettings, path: Path = SETTINGS_PATH) -> None:
    if type(settings.show_hand) is not bool or type(settings.zoom_out_at_end) is not bool:
        raise ValueError("Boolean settings must be true or false.")
    if type(settings.extra_seconds_at_end) is not int or not 0 <= settings.extra_seconds_at_end <= 9:
        raise ValueError("Extra seconds at end must be an integer from 0 to 9.")
    if settings.aspect_ratio not in ("4:3", "16:9"):
        raise ValueError("Video aspect ratio must be 4:3 or 16:9.")

    serialized = {
        "SHOWHAND": "yes" if settings.show_hand else "no",
        "ZOOMOUTATEND": "yes" if settings.zoom_out_at_end else "no",
        "EXTRASECONDSATEND": str(settings.extra_seconds_at_end),
        "VIDEOASPECTRATIO": "43" if settings.aspect_ratio == "4:3" else "169",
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