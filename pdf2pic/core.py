from __future__ import annotations

import csv
import hashlib
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Literal
from xml.etree import ElementTree


SUPPORTED_DOCUMENTS = {".pdf", ".doc", ".docx", ".ppt", ".pptx"}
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


class ConversionError(RuntimeError):
    """A user-facing conversion failure."""


class CancelledError(ConversionError):
    """Raised when the user cancels a conversion."""


class SkippedError(ConversionError):
    """Raised when an existing result is skipped by policy."""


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
            return list(range(1, total_pages, 2))
        if self.mode != "custom":
            raise ValueError("未知的页面选择方式")

        expression = self.expression.strip().replace("，", ",")
        if not expression:
            raise ValueError("请输入页码范围，例如 1-5,8,10-12")
        selected: set[int] = set()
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
            if start < 1 or end > total_pages:
                raise ValueError(f"页码范围 {token} 超出文档的 1-{total_pages} 页")
            selected.update(range(start - 1, end))
        return sorted(selected)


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

    def __post_init__(self) -> None:
        if not 72 <= self.dpi <= 600:
            raise ValueError("DPI 必须在 72 到 600 之间")
        if self.output_format not in {"png", "jpeg"}:
            raise ValueError("输出格式只支持 PNG 或 JPEG")
        if not 1 <= self.jpeg_quality <= 100:
            raise ValueError("JPEG 质量必须在 1 到 100 之间")
        if self.sizing_mode not in {"dpi", "width", "height"}:
            raise ValueError("尺寸模式只支持 DPI、指定宽度或指定高度")
        if not 100 <= self.target_pixels <= 30000:
            raise ValueError("目标边长必须在 100 到 30000 像素之间")
        if self.conflict_policy not in {"new", "skip", "overwrite"}:
            raise ValueError("未知的输出冲突策略")
        if self.preset not in RENDER_PRESETS:
            raise ValueError("未知的图片预设")


@dataclass(frozen=True)
class ConversionResult:
    source: Path
    output_dir: Path
    page_count: int
    backend: str
    source_page_count: int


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


def discover_documents(folder: Path, recursive: bool = False) -> list[Path]:
    iterator: Iterable[Path] = folder.rglob("*") if recursive else folder.iterdir()
    return sorted(
        path
        for path in iterator
        if path.is_file()
        and path.suffix.lower() in SUPPORTED_DOCUMENTS
        and not path.name.startswith("~$")
    )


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


def unique_output_dir(root: Path, source: Path) -> Path:
    """Keep files with the same stem but different extensions separate."""
    component_limit = _output_component_limit(root)
    safe_stem = safe_output_stem(root, source)
    base = root / safe_stem
    if not base.exists():
        return base
    marker = base / ".pdf2pic-source"
    try:
        if marker.read_text(encoding="utf-8") == str(source.resolve()):
            return base
    except OSError:
        pass
    extension_label = sanitize_windows_component(
        source.suffix.lower().lstrip("."),
        fallback="file",
        max_length=16,
    )
    candidate_name = sanitize_windows_component(
        f"{safe_stem}_{extension_label}",
        max_length=component_limit,
    )
    candidate = root / candidate_name
    index = 2
    while candidate.exists():
        candidate = root / sanitize_windows_component(
            f"{safe_stem}_{extension_label}_{index}",
            max_length=component_limit,
        )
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


def _prepare_output_dir(root: Path, source: Path, policy: OutputConflictPolicy) -> Path:
    root = validate_output_location(root)
    output_dir = unique_output_dir(root, source)
    if output_dir.exists():
        if policy == "skip":
            raise SkippedError(f"输出目录已存在，已跳过：{output_dir}")
        if policy == "overwrite":
            shutil.rmtree(output_dir)
        else:
            base = output_dir
            index = 2
            while output_dir.exists():
                output_dir = base.with_name(f"{base.name}_{index}")
                index += 1
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / ".pdf2pic-source").write_text(str(source.resolve()), encoding="utf-8")
    return output_dir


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
    try:
        if source.suffix.lower() in {".ppt", ".pptx"}:
            app = win32com.client.DispatchEx("PowerPoint.Application")
            document = app.Presentations.Open(str(source.resolve()), ReadOnly=True, Untitled=False, WithWindow=False)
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
                document.Close(False)
            except Exception:
                pass
        if app is not None:
            try:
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
    if width_points <= 0 or height_points <= 0:
        raise ConversionError("PDF 页面尺寸无效")
    if options.sizing_mode == "dpi":
        scale = options.dpi / 72.0
        return max(1, round(width_points * scale)), max(1, round(height_points * scale)), scale
    if options.sizing_mode == "width":
        scale = options.target_pixels / width_points
        return options.target_pixels, max(1, round(height_points * scale)), scale
    scale = options.target_pixels / height_points
    return max(1, round(width_points * scale)), options.target_pixels, scale


def inspect_pdf(pdf_path: Path, options: RenderOptions) -> PdfInspection:
    document = _open_pdf(pdf_path)
    try:
        page_count = len(document)
        selected = options.page_selection.resolve(page_count)
        estimated_pixels = 0
        for page_index in selected:
            page = document[page_index]
            try:
                width, height = page.get_size()
                desired_width, desired_height, _ = _desired_size(width, height, options)
                estimated_pixels += desired_width * desired_height
            finally:
                page.close()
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
) -> ConversionResult:
    from PIL import Image

    document = _open_pdf(pdf_path)
    output_dir: Path | None = None
    created_files: list[Path] = []
    try:
        source_page_count = len(document)
        selected_pages = options.page_selection.resolve(source_page_count)
        output_dir = _prepare_output_dir(output_root, source, options.conflict_policy)
        extension = "jpg" if options.output_format == "jpeg" else "png"
        number_width = max(4, len(str(source_page_count)))
        page_name_stem = sanitize_windows_component(
            source.stem,
            max_length=80,
        )

        for selected_index, page_index in enumerate(selected_pages, 1):
            if cancel_event and cancel_event.is_set():
                raise CancelledError("任务已取消")
            page = document[page_index]
            bitmap = None
            image = None
            try:
                page_width, page_height = page.get_size()
                desired_width, desired_height, scale = _desired_size(page_width, page_height, options)
                bitmap = page.render(scale=scale, fill_color=(255, 255, 255, 255))
                image = bitmap.to_pil()
                if image.size != (desired_width, desired_height):
                    resized = image.resize((desired_width, desired_height), Image.Resampling.LANCZOS)
                    image.close()
                    image = resized
                if image.mode != "RGB":
                    converted = image.convert("RGB")
                    image.close()
                    image = converted
                output = output_dir / f"{page_name_stem}_page_{page_index + 1:0{number_width}d}.{extension}"
                if extension == "jpg":
                    image.save(output, format="JPEG", quality=options.jpeg_quality, optimize=True)
                else:
                    image.save(output, format="PNG", compress_level=6)
                created_files.append(output)
            finally:
                if image is not None:
                    image.close()
                if bitmap is not None:
                    bitmap.close()
                page.close()
            if progress:
                progress(source.name, selected_index, len(selected_pages))
        return ConversionResult(source, output_dir, len(selected_pages), "pdfium", source_page_count)
    except Exception:
        for item in created_files:
            try:
                item.unlink()
            except OSError:
                pass
        if output_dir is not None:
            try:
                marker = output_dir / ".pdf2pic-source"
                marker.unlink(missing_ok=True)
                output_dir.rmdir()
            except OSError:
                pass
        raise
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
) -> ConversionResult:
    source = source.resolve()
    if not source.is_file():
        raise ConversionError(f"文件不存在：{source}")
    if source.suffix.lower() not in SUPPORTED_DOCUMENTS:
        raise ConversionError(f"不支持的文件格式：{source.suffix}")
    if source.name.startswith("~$"):
        raise ConversionError("已跳过 Office 临时文件")
    if source.suffix.lower() == ".pdf":
        return render_pdf(source, source, output_root, options, progress, cancel_event)

    with tempfile.TemporaryDirectory(prefix="pdf2pic-") as temp_dir:
        # A fixed short name keeps Office COM exports away from legacy path
        # limits.  The temporary directory is already unique per conversion.
        temp_pdf = Path(temp_dir) / "document.pdf"
        selected = convert_to_pdf(source, temp_pdf, backend, libreoffice_path)
        result = render_pdf(temp_pdf, source, output_root, options, progress, cancel_event)
        return ConversionResult(result.source, result.output_dir, result.page_count, selected, result.source_page_count)


def classify_media(path: str) -> MediaType:
    extension = PurePosixPath(path).suffix.lower()
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    return "other"


def _slide_media_map(archive: zipfile.ZipFile) -> dict[str, set[int]]:
    mapping: dict[str, set[int]] = {}
    slide_rels = re.compile(r"^ppt/slides/_rels/slide(\d+)\.xml\.rels$")
    for name in archive.namelist():
        match = slide_rels.match(name.replace("\\", "/"))
        if not match:
            continue
        slide_number = int(match.group(1))
        try:
            root = ElementTree.fromstring(archive.read(name))
        except ElementTree.ParseError:
            continue
        for relationship in root:
            if relationship.attrib.get("TargetMode") == "External":
                continue
            target = relationship.attrib.get("Target", "")
            if not target:
                continue
            resolved = posixpath.normpath(posixpath.join("ppt/slides", target))
            if resolved.startswith("ppt/media/"):
                mapping.setdefault(resolved, set()).add(slide_number)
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
    type_labels = {"image": "图片", "audio": "音频", "video": "视频", "other": "其他"}
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    "源PPTX": record.source_pptx,
                    "包内路径": record.package_path,
                    "提取路径": record.extracted_path,
                    "媒体类型": type_labels[record.media_type],
                    "扩展名": record.extension,
                    "文件大小": record.byte_size,
                    "图片宽度": record.width or "",
                    "图片高度": record.height or "",
                    "引用幻灯片页码": ",".join(map(str, record.slide_numbers)) or "未直接引用",
                    "SHA256": record.sha256,
                    "重复组": record.duplicate_group,
                }
            )


def extract_pptx_media(
    source: Path,
    output_root: Path | None = None,
    media_filter: MediaFilter | None = None,
    overwrite: bool = False,
    images_only: bool | None = None,
) -> MediaExtractionResult:
    source = source.resolve()
    if source.suffix.lower() != ".pptx" or not source.is_file():
        raise ConversionError("媒体提取仅支持有效的 .pptx 文件")
    if images_only is not None:
        media_filter = MediaFilter(images=True, audio=not images_only, video=not images_only, other=False)
    media_filter = media_filter or MediaFilter()
    if not any((media_filter.images, media_filter.audio, media_filter.video, media_filter.other)):
        raise ConversionError("请至少选择一种媒体类型")

    root = validate_output_location(output_root if output_root else source.parent)
    media_stem = sanitize_windows_component(
        source.stem,
        max_length=_output_component_limit(root, reserve=64),
    )
    output_dir = root / f"{media_stem}_原始媒体"
    if output_dir.exists():
        if overwrite:
            shutil.rmtree(output_dir)
        else:
            base = output_dir
            index = 2
            while output_dir.exists():
                output_dir = base.with_name(f"{base.name}_{index}")
                index += 1
    output_dir.mkdir(parents=True, exist_ok=True)

    folder_names = {"image": "图片", "audio": "音频", "video": "视频", "other": "其他"}
    records: list[MediaRecord] = []
    try:
        with zipfile.ZipFile(source) as archive:
            slide_mapping = _slide_media_map(archive)
            for info in archive.infolist():
                package_path = info.filename.replace("\\", "/")
                if info.is_dir() or not package_path.startswith("ppt/media/"):
                    continue
                media_type = classify_media(package_path)
                if not media_filter.allows(media_type):
                    continue
                safe_name = sanitize_windows_filename(
                    PurePosixPath(package_path).name,
                    max_length=120,
                )
                if not safe_name or safe_name in {".", ".."}:
                    continue
                type_dir = output_dir / folder_names[media_type]
                type_dir.mkdir(parents=True, exist_ok=True)
                destination = type_dir / safe_name
                if destination.exists():
                    stem, suffix = destination.stem, destination.suffix
                    duplicate_index = 2
                    while destination.exists():
                        destination = type_dir / f"{stem}_{duplicate_index}{suffix}"
                        duplicate_index += 1

                digest = hashlib.sha256()
                with archive.open(info) as source_stream, destination.open("wb") as target_stream:
                    while chunk := source_stream.read(1024 * 1024):
                        target_stream.write(chunk)
                        digest.update(chunk)
                width, height = _image_size(destination)
                records.append(
                    MediaRecord(
                        source_pptx=source.name,
                        package_path=package_path,
                        extracted_path=str(destination.relative_to(output_dir)),
                        media_type=media_type,
                        extension=destination.suffix.lower(),
                        byte_size=destination.stat().st_size,
                        width=width,
                        height=height,
                        slide_numbers=tuple(sorted(slide_mapping.get(package_path, set()))),
                        sha256=digest.hexdigest(),
                    )
                )
    except zipfile.BadZipFile as exc:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise ConversionError("PPTX 文件已损坏或不是有效的 Office 文档") from exc
    except Exception:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise

    if not records:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise ConversionError("PPTX 中没有找到符合条件的媒体文件")

    groups: dict[str, list[MediaRecord]] = {}
    for record in records:
        groups.setdefault(record.sha256, []).append(record)
    duplicate_number = 1
    for same_hash in groups.values():
        if len(same_hash) > 1:
            group_name = f"DUP-{duplicate_number:03d}"
            for record in same_hash:
                record.duplicate_group = group_name
            duplicate_number += 1

    manifest_path = output_dir / "媒体清单.csv"
    _write_media_manifest(manifest_path, records)
    return MediaExtractionResult(output_dir, len(records), tuple(records), manifest_path)
