from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pdf2pic.metadata import APP_METADATA


REQUIRED_FILES = (
    "PDF2Pic.exe",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "README.md",
    "简明使用说明.md",
    "DEPENDENCIES.txt",
)


def check_distribution(root: Path, final: bool, expected_version: str) -> list[str]:
    errors: list[str] = []
    for name in REQUIRED_FILES:
        if not (root / name).is_file():
            errors.append(f"发布目录缺少 {name}")

    pdfium_license = list(
        (root / "_internal").glob(
            "pypdfium2-*.dist-info/LicenseRef-PdfiumThirdParty.txt"
        )
    )
    if not pdfium_license:
        errors.append("发布目录缺少 PDFium 第三方许可证文件")
    python_license = root / "_internal" / "licenses" / "Python" / "LICENSE.txt"
    if not python_license.is_file():
        errors.append("发布目录缺少 Python 许可证文件")

    normalized_expected = expected_version.removeprefix("v")
    if normalized_expected and normalized_expected != APP_METADATA.version:
        errors.append(
            f"标签版本 {normalized_expected} 与 AppMetadata {APP_METADATA.version} 不一致"
        )

    if final:
        required_metadata = {
            "author_name": APP_METADATA.author_name,
            "author_url": APP_METADATA.author_url,
            "repository_url": APP_METADATA.repository_url,
        }
        for field, value in required_metadata.items():
            if not value:
                errors.append(f"正式发布前必须填写 AppMetadata.{field}")
        for field in ("author_url", "repository_url"):
            value = required_metadata[field]
            if value and not APP_METADATA.is_safe_url(value):
                errors.append(f"AppMetadata.{field} 必须是有效的 HTTPS URL")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("distribution", type=Path)
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--expected-version", default="")
    args = parser.parse_args()

    errors = check_distribution(
        args.distribution.resolve(),
        args.final,
        args.expected_version,
    )
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print("发布目录结构与许可证检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
