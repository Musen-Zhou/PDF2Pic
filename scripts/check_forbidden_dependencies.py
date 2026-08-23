from __future__ import annotations

import argparse
from pathlib import Path


FORBIDDEN = ("pymupdf", "fitz", "mupdf")


def scan_source(root: Path) -> list[Path]:
    candidates = list((root / "pdf2pic").rglob("*.py"))
    candidates.extend([root / "requirements.txt", root / "PDF2Pic.spec"])
    matches: list[Path] = []
    for path in candidates:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        if any(term in text for term in FORBIDDEN):
            matches.append(path)
    return matches


def scan_dist(path: Path) -> list[Path]:
    return [
        item
        for item in path.rglob("*")
        if item.is_file() and any(term in item.name.lower() for term in FORBIDDEN)
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", action="store_true")
    parser.add_argument("--dist", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    matches = scan_source(root) if args.source else scan_dist(args.dist.resolve())
    if matches:
        for match in matches:
            print(f"禁止依赖残留：{match}")
        return 1
    print("禁止依赖扫描通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
