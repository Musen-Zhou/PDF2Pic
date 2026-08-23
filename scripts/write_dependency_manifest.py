from __future__ import annotations

import importlib.metadata
import platform
import sys
from pathlib import Path


RUNTIME_DISTRIBUTIONS = (
    "pypdfium2",
    "Pillow",
    "pywin32",
    "tkinterdnd2",
    "pyinstaller",
)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: write_dependency_manifest.py OUTPUT")
        return 2
    output = Path(sys.argv[1])
    lines = [
        "PDF2Pic build dependency manifest",
        f"Python: {platform.python_version()} ({platform.architecture()[0]})",
        f"Platform: {platform.platform()}",
        "",
    ]
    for name in RUNTIME_DISTRIBUTIONS:
        try:
            version = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            version = "not-installed"
        lines.append(f"{name}=={version}")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
