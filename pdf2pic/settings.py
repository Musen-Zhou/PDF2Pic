from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path


SETTINGS_SCHEMA_VERSION = 1


def app_data_dir() -> Path:
    base = os.environ.get("APPDATA")
    return Path(base) / "PDF2Pic" if base else Path.home() / ".pdf2pic"


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def logs_dir() -> Path:
    return app_data_dir() / "logs"


@dataclass
class AppSettings:
    schema_version: int = SETTINGS_SCHEMA_VERSION
    preset: str = "custom"
    sizing_mode: str = "dpi"
    dpi: int = 300
    target_pixels: int = 1920
    output_format: str = "png"
    jpeg_quality: int = 92
    page_mode: str = "all"
    page_expression: str = ""
    conflict_policy: str = "new"
    backend: str = "auto"
    custom_output: bool = False
    conversion_output: str = ""
    media_custom_output: bool = False
    media_output: str = ""
    media_images: bool = True
    media_audio: bool = True
    media_video: bool = True
    media_other: bool = False
    media_overwrite: bool = False
    advanced_visible: bool = False


def _settings_are_valid(settings: AppSettings) -> bool:
    boolean_fields = (
        "custom_output",
        "media_custom_output",
        "media_images",
        "media_audio",
        "media_video",
        "media_other",
        "media_overwrite",
        "advanced_visible",
    )
    return (
        settings.preset in {"custom", "web", "4k", "print", "high_print"}
        and settings.sizing_mode in {"dpi", "width", "height"}
        and type(settings.dpi) is int
        and 72 <= settings.dpi <= 600
        and type(settings.target_pixels) is int
        and 100 <= settings.target_pixels <= 30000
        and settings.output_format in {"png", "jpeg"}
        and type(settings.jpeg_quality) is int
        and 1 <= settings.jpeg_quality <= 100
        and settings.page_mode in {"all", "odd", "even", "custom"}
        and isinstance(settings.page_expression, str)
        and settings.conflict_policy in {"new", "skip", "overwrite"}
        and settings.backend in {"auto", "office", "libreoffice"}
        and isinstance(settings.conversion_output, str)
        and isinstance(settings.media_output, str)
        and all(type(getattr(settings, name)) is bool for name in boolean_fields)
    )


def load_settings(path: Path | None = None) -> AppSettings:
    target = path or settings_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("schema_version") != SETTINGS_SCHEMA_VERSION:
            return AppSettings()
        known = AppSettings.__dataclass_fields__
        filtered = {key: value for key, value in payload.items() if key in known}
        settings = AppSettings(**filtered)
        return settings if _settings_are_valid(settings) else AppSettings()
    except (OSError, ValueError, TypeError):
        return AppSettings()


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    target = path or settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(asdict(settings), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(target)
