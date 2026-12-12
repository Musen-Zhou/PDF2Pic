from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class AppMetadata:
    app_name: str
    version: str
    author_name: str
    author_url: str
    github_profile_url: str
    repository_url: str
    license_name: str

    @staticmethod
    def is_safe_url(value: str) -> bool:
        if not value:
            return False
        parsed = urlparse(value)
        return parsed.scheme == "https" and bool(parsed.netloc)


APP_METADATA = AppMetadata(
    app_name="PDF2Pic",
    version="0.2.0",
    author_name="天边的那只绵羊",
    author_url="https://space.bilibili.com/8405553",
    github_profile_url="https://github.com/Musen-Zhou",
    repository_url="https://github.com/Musen-Zhou/PDF2Pic",
    license_name="MIT",
)
