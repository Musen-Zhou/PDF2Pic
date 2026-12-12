from __future__ import annotations

import csv
import hashlib
import math
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Iterator, Literal
from urllib.parse import unquote
from xml.etree import ElementTree


SUPPORTED_DOCUMENTS = {".pdf", ".doc", ".docx", ".ppt", ".pptx"}
# PDFium, Pillow and the resampler may each hold a full-size page in memory.
MAX_PAGE_PIXELS = 120_000_000
MAX_PAGE_EDGE = 65_500
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".svg", ".emf", ".wmf", ".webp"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".wma", ".ogg", ".flac"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".wmv", ".m4v", ".mpeg", ".mpg", ".webm"}
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
WINDOWS_INVALID_COMPONENT = re.compile(r'[\x00-\x1f<>:"/\\|?*]')

OutputFormat = Literal["png", "jpeg"]
ConversionBackend = Literal["auto", "office", "libreoffice"]
SizingMode = Literal["dpi", "width", "height"]
PageSelectionMode = Literal["all", "odd", "even", "custom"]
OutputConflictPolicy = Literal["new", "skip", "overwrite"]
PresetName = Literal["custom", "web", "4k", "print", "high_print"]
MediaType = Literal["image", "audio", "video", "other"]
ProgressCallback = Callable[[str, int, int], None]
OutputCheck = Callable[[], Path]


class ConversionError(RuntimeError):
    """A user-facing conversion failure."""


class CancelledError(ConversionError):
    """Raised when the user cancels a conversion."""


class SkippedError(ConversionError):
    """Raised when an existing result is skipped by policy."""

    def __init__(self, directory: Path):
        self.directory = directory
        super().__init__(f"输出目录已存在，已跳过：{directory}")


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("任务已取消")


@dataclass(frozen=True)
class PageSelection:
    mode: PageSelectionMode = "all"
    expression: str = ""

    def resolve(self, total_pages: int) -> list[int]:
        if total_pages <= 0:
            raise ConversionError("PDF 没有可渲染的页面")
        if self.mode == "all":
            return list(range(total_pages))
        if self.mode == "odd":
            return list(range(0, total_pages, 2))
        if self.mode == "even":
            if total_pages == 1:
                raise ConversionError("文档只有 1 页，没有偶数页。请选择全部页面或奇数页。")
            return list(range(1, total_pages, 2))
        if self.mode != "custom":
            raise ValueError("未知的页面选择方式")

        selected: set[int] = set()
        for start, end in self.ranges():
            if end > total_pages:
                token = str(start) if start == end else f"{start}-{end}"
                raise ValueError(f"页码范围 {token} 超出文档的 1-{total_pages} 页")
            selected.update(range(start - 1, end))
        return sorted(selected)

    def ranges(self) -> list[tuple[int, int]]:
        """Parse a custom selection without expanding ranges or opening Office."""
        expression = self.expression.strip().replace("，", ",")
        if not expression:
            raise ValueError("请输入页码范围，例如 1-5,8,10-12")
        intervals = []
        for token in expression.split(","):
            token = token.strip()
            if not token:
                raise ValueError("页码范围中存在空项")
            if re.fullmatch(r"\d+", token):
                start = end = int(token)
            else:
                match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", token)
                if not match:
                    raise ValueError(f"无法识别页码范围：{token}")
                start, end = map(int, match.groups())
                if end < start:
                    raise ValueError(f"页码范围顺序错误：{token}")
            if start < 1:
                raise ValueError("页码从 1 开始")
            intervals.append((start, end))
        return intervals


@dataclass(frozen=True)
class RenderPreset:
    name: PresetName
    label: str
    sizing_mode: SizingMode
    dpi: int
    target_pixels: int
    output_format: OutputFormat
    jpeg_quality: int = 92


RENDER_PRESETS: dict[PresetName, RenderPreset] = {
    "custom": RenderPreset("custom", "自定义", "dpi", 300, 1920, "png", 92),
    "web": RenderPreset("web", "网页图片", "width", 300, 1920, "jpeg", 92),
    "4k": RenderPreset("4k", "4K 图片", "width", 300, 3840, "png", 92),
    "print": RenderPreset("print", "普通印刷", "dpi", 300, 1920, "png", 92),
    "high_print": RenderPreset("high_print", "高清印刷", "dpi", 600, 1920, "png", 92),
}


NAMING_LABELS = {
    "default": "文件名_page_0001",
    "compact": "文件名_0001",
    "leading": "0001_文件名",
    "number": "0001",
}


@dataclass(frozen=True)
class RenderOptions:
    dpi: int = 300
    output_format: OutputFormat = "png"
    jpeg_quality: int = 92
    sizing_mode: SizingMode = "dpi"
    target_pixels: int = 1920
    page_selection: PageSelection = field(default_factory=PageSelection)
    conflict_policy: OutputConflictPolicy = "new"
    preset: PresetName = "custom"
    naming: str = "default"
    tiled: bool = False

    def __post_init__(self) -> None:
        if not 72 <= self.dpi <= 600:
            raise ValueError("DPI 必须在 72 到 600 之间")
        if self.output_format not in {"png", "jpeg"}:
            raise ValueError("输出格式只支持 PNG 或 JPEG")
        if not 1 <= self.jpeg_quality <= 100:
            raise ValueError("JPEG 质量必须在 1 到 100 之间")
        if self.sizing_mode not in {"dpi", "width", "height"}:
            raise ValueError("尺寸模式只支持 DPI、指定宽度或指定高度")
        maximum = 120_000 if self.tiled else 30_000
        if not 100 <= self.target_pixels <= maximum:
            raise ValueError(f"目标边长必须在 100 到 {maximum} 像素之间")
        if self.conflict_policy not in {"new", "skip", "overwrite"}:
            raise ValueError("未知的输出冲突策略")
        if self.preset not in RENDER_PRESETS:
            raise ValueError("未知的图片预设")
        if self.naming not in NAMING_LABELS:
            raise ValueError("未知的图片命名方式")
        if self.tiled and self.output_format != "png":
            raise ValueError("分块渲染仅支持 PNG 格式")


def page_filename(source: Path, page_index: int, page_count: int, options: RenderOptions) -> str:
    """Use original, one-based page numbers in both the plan and the export."""
    number = str(page_index + 1).zfill(max(4, len(str(page_count))))
    stem = sanitize_windows_component(source.stem, max_length=80)
    base = {
        "default": f"{stem}_page_{number}",
        "compact": f"{stem}_{number}",
        "leading": f"{number}_{stem}",
        "number": number,
    }[options.naming]
    return base + (".jpg" if options.output_format == "jpeg" else ".png")


@dataclass(frozen=True)
class ConversionResult:
    source: Path
    output_dir: Path
    page_count: int
    backend: str
    source_page_count: int
    reused_pages: int = 0


@dataclass(frozen=True)
class PdfInspection:
    page_count: int
    selected_page_count: int
    estimated_pixels: int
    estimated_output_bytes: int


@dataclass(frozen=True)
class MediaFilter:
    images: bool = True
    audio: bool = True
    video: bool = True
    other: bool = False

    def allows(self, media_type: MediaType) -> bool:
        return {
            "image": self.images,
            "audio": self.audio,
            "video": self.video,
            "other": self.other,
        }[media_type]


@dataclass
class MediaRecord:
    source_pptx: str
    package_path: str
    extracted_path: str
    media_type: MediaType
    extension: str
    byte_size: int
    width: int | None
    height: int | None
    slide_numbers: tuple[int, ...]
    sha256: str
    duplicate_group: str = ""


@dataclass(frozen=True)
class MediaExtractionResult:
    output_dir: Path
    count: int
    records: tuple[MediaRecord, ...]
    manifest_path: Path

    def __iter__(self):
        """Compatibility with the former ``output_dir, count`` return value."""
        yield self.output_dir
        yield self.count


def discover_documents(
    folder: Path, recursive: bool = False, cancel_event: threading.Event | None = None,
) -> list[Path]:
    iterator: Iterable[Path] = folder.rglob("*") if recursive else folder.iterdir()
    files = []
    for path in iterator:
        _check_cancelled(cancel_event)
        if path.suffix.lower() in SUPPORTED_DOCUMENTS and not path.name.startswith("~$") and path.is_file():
            files.append(path)
    return sorted(files)


def sanitize_windows_component(
    value: str,
    *,
    fallback: str = "document",
    max_length: int = 120,
) -> str:
    """Return a legal, bounded Windows path component.

    Windows normalizes trailing spaces and dots even when Python still retains
    them in the Path object.  That mismatch caused marker creation to fail for
    source names such as ``report .docx``.
    """
    if max_length < 12:
        raise ValueError("安全文件名长度至少需要 12 个字符")
    cleaned = WINDOWS_INVALID_COMPONENT.sub("_", value).strip(" .")
    if not cleaned:
        cleaned = fallback
    if cleaned.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    if len(cleaned) > max_length:
        digest = hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:8]
        prefix = cleaned[: max_length - len(digest) - 1].rstrip(" ._")
        cleaned = f"{prefix or fallback}_{digest}"
    return cleaned


def sanitize_windows_filename(value: str, *, max_length: int = 120) -> str:
    """Sanitize a filename while retaining a short, valid extension."""
    pure_name = PurePosixPath(value).name
    suffix = PurePosixPath(pure_name).suffix
    if suffix and len(suffix) <= 16:
        safe_suffix = WINDOWS_INVALID_COMPONENT.sub("_", suffix).rstrip(" .")
        stem_limit = max(12, max_length - len(safe_suffix))
        safe_stem = sanitize_windows_component(
            pure_name[: -len(suffix)],
            fallback="file",
            max_length=stem_limit,
        )
        return f"{safe_stem}{safe_suffix}"
    return sanitize_windows_component(
        pure_name,
        fallback="file",
        max_length=max_length,
    )


def _output_component_limit(root: Path, reserve: int = 48) -> int:
    # Stay below the traditional Win32 path boundary where possible while
    # preserving enough readable text for users to recognize the source.
    available = 240 - len(str(root.expanduser().absolute())) - reserve
    return max(24, min(120, available))


def safe_output_stem(root: Path, source: Path) -> str:
    return sanitize_windows_component(
        source.stem,
        max_length=_output_component_limit(root),
    )


def _is_link(info: os.stat_result) -> bool:
    return (
        stat.S_ISLNK(info.st_mode)
        or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1)
    )


def _output_signature(directory: Path) -> str:
    """Fingerprint the file list and metadata without re-reading large videos."""
    digest = hashlib.sha256()
    folders = [directory]
    for folder in folders:
        for path in sorted(folder.iterdir()):
            if path == directory / ".pdf2pic-source":
                continue
            info = path.lstat()
            if _is_link(info):
                raise ValueError("输出目录中存在链接")
            if stat.S_ISREG(info.st_mode):
                entry = f"file:{info.st_size}:{info.st_mtime_ns}"
            elif stat.S_ISDIR(info.st_mode) and folder == directory:
                # Media categories are the only subdirectories we generate.
                entry = "dir"
                folders.append(path)
            else:
                raise ValueError("输出目录中存在其他内容")
            digest.update(f"{entry}:{path.relative_to(directory).as_posix()}\0".encode("utf-8"))
    return digest.hexdigest()


def _owns_output(directory: Path, source: Path, *, unchanged: bool = False) -> bool:
    """Legacy source-only markers still allow skipping, but not replacing."""
    marker = directory / ".pdf2pic-source"
    try:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or _is_link(info):
            return False
        info = marker.lstat()
        if not stat.S_ISREG(info.st_mode) or _is_link(info) or info.st_size > 131_072:
            return False
        origin, _, signature = marker.read_text(encoding="utf-8").partition("\n")
        if Path(origin) != source.resolve():
            return False
        return not unchanged or (len(signature) == 64 and signature == _output_signature(directory))
    except (OSError, ValueError):
        return False


def unique_output_dir(
    root: Path,
    source: Path,
    *,
    media: bool = False,
    policy: OutputConflictPolicy = "skip",
    reserved: set[Path] | None = None,
) -> Path:
    """Reuse this source's result even when an earlier name was unavailable."""
    if media:
        stem = sanitize_windows_component(source.stem, max_length=_output_component_limit(root, reserve=64))
        base = root / f"{stem}_原始媒体"
    else:
        stem = safe_output_stem(root, source)
        base = root / stem
        if (reserved and base in reserved) or (os.path.lexists(base) and not _owns_output(base, source)):
            extension = source.suffix.lower().lstrip(".") or "file"
            base = root / sanitize_windows_component(f"{stem}_{extension}", max_length=_output_component_limit(root))
    candidate = base
    index = 2
    while (reserved and candidate in reserved) or os.path.lexists(candidate):
        if (not reserved or candidate not in reserved) and policy != "new" and _owns_output(
            candidate, source, unchanged=policy == "overwrite"
        ):
            return candidate
        candidate = base.with_name(f"{base.name}_{index}")
        index += 1
    return candidate


def validate_output_location(root: Path) -> Path:
    """Create and probe an output root before a long-running batch starts."""
    target = root.expanduser().resolve()
    try:
        if target.exists() and not target.is_dir():
            raise ConversionError(f"输出位置不是文件夹：{target}")
        target.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=".pdf2pic-write-test-",
            dir=target,
            delete=True,
        ):
            pass
    except ConversionError:
        raise
    except OSError as exc:
        raise ConversionError(f"输出目录不可写：{target}（{exc}）") from exc
    return target


@contextmanager
def staged_output(
    root: Path,
    source: Path,
    policy: OutputConflictPolicy,
    *,
    media: bool = False,
    check_output: OutputCheck | None = None,
) -> Iterator[tuple[Path, Path]]:
    """Build a complete result beside its destination before replacing anything."""
    planned = check_output() if check_output else None
    root = validate_output_location(root)
    final = planned or unique_output_dir(root, source, media=media, policy=policy)
    if final.parent != root:
        raise ConversionError("输出位置在预览后已变化，请重新查看输出计划")
    replacing = final.exists() and policy == "overwrite"
    if policy == "skip" and final.exists():
        raise SkippedError(final)

    staging = Path(tempfile.mkdtemp(prefix=".pdf2pic-", dir=root))
    backup = staging.with_name(f"{staging.name}.bak")
    try:
        yield staging, final
        signature = _output_signature(staging)
        with (staging / ".pdf2pic-source").open("x", encoding="utf-8") as marker:
            marker.write(f"{source.resolve()}\n{signature}")
        # Office export and page rendering can both outlive the approved plan.
        if check_output and check_output() != final:
            raise ConversionError("输出位置在预览后已变化，请重新查看输出计划")
        if replacing:
            if not _owns_output(final, source, unchanged=True):
                raise ConversionError(f"原输出目录在处理期间已变化，已中止覆盖，请重试：{final}")
            final.rename(backup)
        elif os.path.lexists(final):
            raise ConversionError(f"输出目录已被占用，请重试：{final}")
        try:
            staging.rename(final)
        except OSError:
            if replacing:
                try:
                    backup.rename(final)
                except OSError as exc:
                    raise ConversionError(f"无法还原原输出目录，旧结果已保存在：{backup}") from exc
            raise
        if replacing:
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def find_libreoffice(explicit_path: Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(explicit_path)
    for command in ("soffice.exe", "soffice"):
        found = shutil.which(command)
        if found:
            candidates.append(Path(found))
    candidates.extend(
        Path(root) / "LibreOffice" / "program" / "soffice.exe"
        for root in filter(None, [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")])
    )
    candidates.extend(
        [
            Path(sys.executable).resolve().parent / "libreoffice" / "program" / "soffice.exe",
            Path(__file__).resolve().parents[1] / "libreoffice" / "program" / "soffice.exe",
        ]
    )
    return next((path for path in candidates if path.is_file()), None)


def office_available(document_type: str | None = None) -> bool:
    if os.name != "nt":
        return False
    try:
        import win32com.client  # noqa: F401
        import winreg
    except ImportError:
        return False
    try:
        prog_ids = {
            "word": "Word.Application\\CLSID",
            "powerpoint": "PowerPoint.Application\\CLSID",
        }
        required = [prog_ids[document_type]] if document_type in prog_ids else list(prog_ids.values())
        for key_name in required:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, key_name):
                pass
        return True
    except OSError:
        return False


def choose_backend(
    requested: ConversionBackend,
    libreoffice_path: Path | None = None,
    document_type: str | None = None,
) -> str:
    if requested == "office":
        if not office_available(document_type):
            raise ConversionError("未检测到 Office 自动化组件，请安装 Microsoft Office")
        return "office"
    if requested == "libreoffice":
        if not find_libreoffice(libreoffice_path):
            raise ConversionError("未找到 LibreOffice，请安装后再选择此引擎")
        return "libreoffice"
    if office_available(document_type):
        return "office"
    if find_libreoffice(libreoffice_path):
        return "libreoffice"
    raise ConversionError("未找到可用的 Microsoft Office 或 LibreOffice 转换引擎")


def _office_to_pdf(source: Path, target: Path) -> None:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    app = None
    document = None
    powerpoint = source.suffix.lower() in {".ppt", ".pptx"}
    try:
        if powerpoint:
            app = win32com.client.DispatchEx("PowerPoint.Application")
            # PowerPoint may reuse an interactive instance. Work on a copy and
            # restore the previous macro setting immediately after opening.
            security = app.AutomationSecurity
            try:
                app.AutomationSecurity = 3
                document = app.Presentations.Open(str(source.resolve()), ReadOnly=True, Untitled=True, WithWindow=False)
            finally:
                app.AutomationSecurity = security
            document.SaveAs(str(target.resolve()), 32)
        else:
            app = win32com.client.DispatchEx("Word.Application")
            app.Visible = False
            app.DisplayAlerts = 0
            app.AutomationSecurity = 3
            document = app.Documents.Open(str(source.resolve()), ReadOnly=True, AddToRecentFiles=False)
            document.ExportAsFixedFormat(str(target.resolve()), 17)
    except Exception as exc:
        raise ConversionError(f"Microsoft Office 转 PDF 失败：{exc}") from exc
    finally:
        if document is not None:
            try:
                if powerpoint:
                    document.Close()
                else:
                    document.Close(False)
            except Exception:
                pass
        if app is not None:
            try:
                if not powerpoint or (app.Presentations.Count == 0 and app.Windows.Count == 0):
                    app.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()


def _libreoffice_to_pdf(source: Path, target: Path, soffice: Path, timeout: int = 180) -> None:
    with tempfile.TemporaryDirectory(prefix="pdf2pic-lo-") as profile_dir:
        command = [
            str(soffice),
            f"-env:UserInstallation={Path(profile_dir).as_uri()}",
            "--headless",
            "--nologo",
            "--nodefault",
            "--nolockcheck",
            "--convert-to",
            "pdf",
            "--outdir",
            str(target.parent),
            str(source),
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ConversionError(f"LibreOffice 转换超过 {timeout} 秒，已终止") from exc
    generated = target.parent / f"{source.stem}.pdf"
    if completed.returncode != 0 or not generated.is_file():
        details = (completed.stderr or completed.stdout).strip()
        raise ConversionError(f"LibreOffice 转 PDF 失败：{details or '未生成 PDF'}")
    if generated != target:
        generated.replace(target)


def convert_to_pdf(
    source: Path,
    target: Path,
    backend: ConversionBackend = "auto",
    libreoffice_path: Path | None = None,
) -> str:
    document_type = "powerpoint" if source.suffix.lower() in {".ppt", ".pptx"} else "word"
    selected = choose_backend(backend, libreoffice_path, document_type)
    target.parent.mkdir(parents=True, exist_ok=True)
    if selected == "office":
        _office_to_pdf(source, target)
    else:
        soffice = find_libreoffice(libreoffice_path)
        assert soffice is not None
        _libreoffice_to_pdf(source, target, soffice)
    if not target.is_file() or target.stat().st_size == 0:
        raise ConversionError("转换引擎没有生成有效的 PDF 文件")
    return selected


def _open_pdf(pdf_path: Path):
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ConversionError("缺少 pypdfium2 组件，无法渲染 PDF") from exc
    try:
        return pdfium.PdfDocument(str(pdf_path))
    except Exception as exc:
        message = str(exc).lower()
        if "password" in message or "encrypt" in message:
            raise ConversionError("PDF 已加密，当前版本暂不支持输入密码") from exc
        raise ConversionError("PDF 无法打开，文件可能已加密、损坏或格式无效") from exc


def _desired_size(width_points: float, height_points: float, options: RenderOptions) -> tuple[int, int, float]:
    if not all(math.isfinite(side) and side > 0 for side in (width_points, height_points)):
        raise ConversionError("PDF 页面尺寸无效")
    if options.sizing_mode == "dpi":
        scale = options.dpi / 72.0
    elif options.sizing_mode == "width":
        scale = options.target_pixels / width_points
    else:
        scale = options.target_pixels / height_points

    width, height = width_points * scale, height_points * scale
    desired_width, desired_height = max(1, round(width)), max(1, round(height))
    if options.tiled:
        from .tiles import MAX_TILED_EDGE, MAX_TILED_PIXELS

        edge_limit, pixel_limit = MAX_TILED_EDGE, MAX_TILED_PIXELS
        bitmap_width, bitmap_height = desired_width, desired_height
    else:
        # PDFium rounds the initial bitmap up, before Pillow adjusts it.
        edge_limit, pixel_limit = MAX_PAGE_EDGE, MAX_PAGE_PIXELS
        bitmap_width, bitmap_height = math.ceil(width), math.ceil(height)
    if max(bitmap_width, bitmap_height) > edge_limit or bitmap_width * bitmap_height > pixel_limit:
        raise ConversionError(
            f"单页尺寸过大（{width:.0f} × {height:.0f} 像素）。请降低 DPI 或目标尺寸，"
            f"单边最多 {edge_limit:,} 像素，单页最多 {pixel_limit:,} 像素。"
        )
    if (bitmap_width, bitmap_height) != (desired_width, desired_height):
        # Stay just below the tighter pixel boundary to avoid a full-page
        # resample for a one-pixel rounding difference. Very narrow pages may
        # have no common scale that hits both targets.
        fitted = math.nextafter(min(desired_width / width_points, desired_height / height_points), 0.0)
        if math.ceil(width_points * fitted) == desired_width and math.ceil(height_points * fitted) == desired_height:
            scale = fitted
    return desired_width, desired_height, scale


def inspect_pdf(
    pdf_path: Path,
    options: RenderOptions,
    cancel_event: threading.Event | None = None,
) -> PdfInspection:
    _check_cancelled(cancel_event)
    document = _open_pdf(pdf_path)
    try:
        page_count = len(document)
        selected = options.page_selection.resolve(page_count)
        estimated_pixels = 0
        for page_index in selected:
            _check_cancelled(cancel_event)
            width, height = document.get_page_size(page_index)
            desired_width, desired_height, _ = _desired_size(width, height, options)
            estimated_pixels += desired_width * desired_height
        _check_cancelled(cancel_event)
        bytes_per_pixel = 0.45 if options.output_format == "jpeg" else 1.5
        return PdfInspection(
            page_count=page_count,
            selected_page_count=len(selected),
            estimated_pixels=estimated_pixels,
            estimated_output_bytes=round(estimated_pixels * bytes_per_pixel),
        )
    finally:
        document.close()


def render_pdf(
    pdf_path: Path,
    source: Path,
    output_root: Path,
    options: RenderOptions,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    *,
    resume: bool = False,
    backend: str = "pdfium",
    check_output: OutputCheck | None = None,
) -> ConversionResult:
    from PIL import Image
    from .recovery import page_checkpoints

    _check_cancelled(cancel_event)
    document = _open_pdf(pdf_path)
    try:
        source_page_count = len(document)
        selected_pages = options.page_selection.resolve(source_page_count)
        extension = "jpg" if options.output_format == "jpeg" else "png"
        metadata = {"dpi": (options.dpi, options.dpi)} if options.sizing_mode == "dpi" else {}

        with (
            staged_output(output_root, source, options.conflict_policy, check_output=check_output) as (staging, output_dir),
            page_checkpoints(resume, staging.parent, source, options, backend, source_page_count, cancel_event) as cache,
        ):
            for selected_index, page_index in enumerate(selected_pages, 1):
                _check_cancelled(cancel_event)
                output = staging / page_filename(source, page_index, source_page_count, options)
                if cache and cache.reuse(page_index, output):
                    if progress:
                        progress(source.name, selected_index, len(selected_pages))
                    continue
                if options.tiled:
                    from .tiles import render_tiled_png

                    width, height, _ = _desired_size(*document.get_page_size(page_index), options)
                    dpi = options.dpi if options.sizing_mode == "dpi" else None
                    render_tiled_png(pdf_path, page_index, output, width, height, dpi, cancel_event)
                else:
                    page = document[page_index]
                    bitmap = None
                    image = None
                    try:
                        page_width, page_height = page.get_size()
                        desired_width, desired_height, scale = _desired_size(page_width, page_height, options)
                        bitmap = page.render(scale=scale, fill_color=(255, 255, 255, 255))
                        _check_cancelled(cancel_event)
                        image = bitmap.to_pil()
                        if image.size != (desired_width, desired_height):
                            resized = image.resize((desired_width, desired_height), Image.Resampling.LANCZOS)
                            image.close()
                            image = resized
                        if image.mode != "RGB":
                            converted = image.convert("RGB")
                            image.close()
                            image = converted
                        if extension == "jpg":
                            image.save(output, format="JPEG", quality=options.jpeg_quality, optimize=True, **metadata)
                        else:
                            image.save(output, format="PNG", compress_level=6, **metadata)
                    finally:
                        if image is not None:
                            image.close()
                        if bitmap is not None:
                            bitmap.close()
                        page.close()
                if cache:
                    cache.record(page_index, output)
                if progress:
                    progress(source.name, selected_index, len(selected_pages))
            _check_cancelled(cancel_event)
        return ConversionResult(source, output_dir, len(selected_pages), backend, source_page_count,
                                cache.reused if cache else 0)
    finally:
        document.close()


def convert_document(
    source: Path,
    output_root: Path,
    options: RenderOptions,
    backend: ConversionBackend = "auto",
    libreoffice_path: Path | None = None,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    *,
    resume: bool = False,
    check_output: OutputCheck | None = None,
) -> ConversionResult:
    _check_cancelled(cancel_event)
    source = source.resolve()
    if not source.is_file():
        raise ConversionError(f"文件不存在：{source}")
    if source.suffix.lower() not in SUPPORTED_DOCUMENTS:
        raise ConversionError(f"不支持的文件格式：{source.suffix}")
    if source.name.startswith("~$"):
        raise ConversionError("已跳过 Office 临时文件")
    if source.suffix.lower() == ".pdf":
        return render_pdf(source, source, output_root, options, progress, cancel_event,
                          resume=resume, check_output=check_output)

    with tempfile.TemporaryDirectory(prefix="pdf2pic-") as temp_dir:
        # A fixed short name keeps Office COM exports away from legacy path
        # limits.  The temporary directory is already unique per conversion.
        temp_pdf = Path(temp_dir) / "document.pdf"
        selected = convert_to_pdf(source, temp_pdf, backend, libreoffice_path)
        return render_pdf(temp_pdf, source, output_root, options, progress, cancel_event,
                          resume=resume, backend=selected, check_output=check_output)


def classify_media(path: str) -> MediaType:
    extension = PurePosixPath(path).suffix.lower()
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    return "other"


def _part_target(base: str, relationship: ElementTree.Element, parts: dict[str, zipfile.ZipInfo]) -> str:
    if relationship.get("TargetMode") == "External":
        return ""
    target = relationship.get("Target", "").replace("\\", "/").split("#", 1)[0]
    if not target:
        return ""
    path = posixpath.normpath(posixpath.join(base, target)).lstrip("/")
    # Some producers keep percent escapes in the ZIP entry, others decode them.
    return path if path in parts else unquote(path)


def _slide_media_map(
    archive: zipfile.ZipFile,
    cancel_event: threading.Event | None = None,
) -> dict[str, set[int]]:
    parts = {info.filename.replace("\\", "/"): info for info in archive.infolist()}

    def read_xml(name: str) -> ElementTree.Element | None:
        if name not in parts:
            return None
        try:
            with archive.open(parts[name]) as stream:
                return ElementTree.parse(stream).getroot()
        except ElementTree.ParseError:
            return None

    # Slide part names survive reordering and deletion. Only the presentation
    # list gives the displayed order, and missing links still occupy a position.
    presentation = read_xml("ppt/presentation.xml")
    relationships = read_xml("ppt/_rels/presentation.xml.rels")
    slides: list[tuple[int, str]] = []
    if presentation is not None and relationships is not None:
        targets = {rel.get("Id"): _part_target("ppt", rel, parts) for rel in relationships}
        for index, slide in enumerate(presentation.findall("{*}sldIdLst/{*}sldId"), 1):
            rid = next((value for key, value in slide.items() if key.endswith("}id")), "")
            if target := targets.get(rid):
                slides.append((index, target))
    else:
        # Older/minimal packages can contain only slide relationship files.
        for name in parts:
            match = re.fullmatch(r"ppt/slides/_rels/slide(\d+)\.xml\.rels", name)
            if match:
                slides.append((int(match[1]), f"ppt/slides/slide{match[1]}.xml"))

    mapping: dict[str, set[int]] = {}
    for number, slide_path in slides:
        _check_cancelled(cancel_event)
        base, filename = posixpath.split(slide_path)
        root = read_xml(posixpath.join(base, "_rels", filename + ".rels"))
        if root is None:
            continue
        for relationship in root:
            resolved = _part_target(base, relationship, parts)
            if resolved.startswith("ppt/media/"):
                mapping.setdefault(resolved, set()).add(number)
    return mapping


def _image_size(path: Path) -> tuple[int | None, int | None]:
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        return None, None
    try:
        from PIL import Image

        with Image.open(path) as image:
            return image.width, image.height
    except Exception:
        return None, None


MEDIA_LABELS = {"image": "图片", "audio": "音频", "video": "视频", "other": "其他"}


def _write_media_manifest(path: Path, records: list[MediaRecord]) -> None:
    fields = [
        "源PPTX",
        "包内路径",
        "提取路径",
        "媒体类型",
        "扩展名",
        "文件大小",
        "图片宽度",
        "图片高度",
        "引用幻灯片页码",
        "SHA256",
        "重复组",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    "源PPTX": record.source_pptx,
                    "包内路径": record.package_path,
                    "提取路径": record.extracted_path,
                    "媒体类型": MEDIA_LABELS[record.media_type],
                    "扩展名": record.extension,
                    "文件大小": record.byte_size,
                    "图片宽度": record.width or "",
                    "图片高度": record.height or "",
                    "引用幻灯片页码": ",".join(map(str, record.slide_numbers)) or "未直接引用",
                    "SHA256": record.sha256,
                    "重复组": record.duplicate_group,
                }
            )


_MediaEntry = tuple[zipfile.ZipInfo, str, MediaType, Path]


@contextmanager
def _media_archive(
    source: Path,
    media_filter: MediaFilter,
    cancel_event: threading.Event | None,
) -> Iterator[tuple[zipfile.ZipFile, list[_MediaEntry]]]:
    _check_cancelled(cancel_event)
    if source.suffix.lower() != ".pptx" or not source.is_file():
        raise ConversionError("媒体提取仅支持有效的 .pptx 文件")
    if not any((media_filter.images, media_filter.audio, media_filter.video, media_filter.other)):
        raise ConversionError("请至少选择一种媒体类型")
    try:
        with zipfile.ZipFile(source) as archive:
            selected = []
            for info in archive.infolist():
                _check_cancelled(cancel_event)
                package_path = info.filename.replace("\\", "/")
                if package_path.endswith("/") or not package_path.startswith("ppt/media/"):
                    continue
                media_type = classify_media(package_path)
                if media_filter.allows(media_type):
                    relative = Path(MEDIA_LABELS[media_type]) / sanitize_windows_filename(package_path)
                    selected.append((info, package_path, media_type, relative))
            if not selected:
                raise ConversionError("PPTX 中没有找到符合条件的媒体文件")
            yield archive, selected
    except zipfile.BadZipFile as exc:
        raise ConversionError("PPTX 文件已损坏或不是有效的 Office 文档") from exc


def inspect_media(
    source: Path, media_filter: MediaFilter, cancel_event: threading.Event | None = None,
) -> tuple[int, int, str]:
    """Count selected entries without unpacking media or writing to disk."""
    with _media_archive(source.resolve(), media_filter, cancel_event) as (_, selected):
        return len(selected), sum(info.file_size for info, *_ in selected), str(selected[0][3])


def _extract_media_files(
    archive: zipfile.ZipFile,
    source: Path,
    staging: Path,
    selected: list[_MediaEntry],
    progress: ProgressCallback | None,
    cancel_event: threading.Event | None,
) -> list[MediaRecord]:
    slide_mapping = _slide_media_map(archive, cancel_event)
    records: list[MediaRecord] = []
    for info, package_path, media_type, relative in selected:
        _check_cancelled(cancel_event)
        destination = staging / relative
        destination.parent.mkdir(exist_ok=True)
        stem, suffix = destination.stem, destination.suffix
        duplicate_index = 2
        while destination.exists():
            destination = destination.with_name(f"{stem}_{duplicate_index}{suffix}")
            duplicate_index += 1

        digest = hashlib.sha256()
        with archive.open(info) as source_stream, destination.open("xb") as target_stream:
            while chunk := source_stream.read(1024 * 1024):
                _check_cancelled(cancel_event)
                target_stream.write(chunk)
                digest.update(chunk)
        width, height = _image_size(destination)
        records.append(
            MediaRecord(
                source_pptx=source.name,
                package_path=package_path,
                extracted_path=str(destination.relative_to(staging)),
                media_type=media_type,
                extension=destination.suffix.lower(),
                byte_size=destination.stat().st_size,
                width=width,
                height=height,
                slide_numbers=tuple(sorted(slide_mapping.get(package_path, set()))),
                sha256=digest.hexdigest(),
            )
        )
        if progress:
            progress(source.name, len(records), len(selected))
    return records


def extract_pptx_media(
    source: Path,
    output_root: Path | None = None,
    media_filter: MediaFilter | None = None,
    overwrite: bool = False,
    images_only: bool | None = None,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    contact_sheet: bool = False,
    check_output: OutputCheck | None = None,
) -> MediaExtractionResult:
    source = source.resolve()
    if images_only is not None:
        media_filter = MediaFilter(images=True, audio=not images_only, video=not images_only, other=False)
    root = output_root if output_root is not None else source.parent
    policy: OutputConflictPolicy = "overwrite" if overwrite else "new"
    with (
        _media_archive(source, media_filter or MediaFilter(), cancel_event) as (archive, selected),
        staged_output(root, source, policy, media=True, check_output=check_output) as (staging, final),
    ):
        records = _extract_media_files(archive, source, staging, selected, progress, cancel_event)

        _check_cancelled(cancel_event)
        groups: dict[str, list[MediaRecord]] = {}
        for record in records:
            groups.setdefault(record.sha256, []).append(record)
        duplicates = (group for group in groups.values() if len(group) > 1)
        for index, same_hash in enumerate(duplicates, 1):
            for record in same_hash:
                record.duplicate_group = f"DUP-{index:03d}"

        _write_media_manifest(staging / "媒体清单.csv", records)
        if contact_sheet:
            from .contact_sheet import write_contact_sheet

            write_contact_sheet(staging, records, cancel_event)
        _check_cancelled(cancel_event)
    return MediaExtractionResult(final, len(records), tuple(records), final / "媒体清单.csv")
