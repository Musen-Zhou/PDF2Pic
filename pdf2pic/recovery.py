"""Opt-in batch journal and same-volume PDF page checkpoints."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

from .core import (
    SUPPORTED_DOCUMENTS,
    ConversionError,
    MediaFilter,
    PageSelection,
    RenderOptions,
    _check_cancelled,
    _is_link,
)
from .settings import app_data_dir

if TYPE_CHECKING:
    from .jobs import JobRequest


def _journal(kind: str) -> Path:
    if kind not in ("conversion", "media"):
        raise ValueError("未知的任务类型")
    return app_data_dir() / f"recovery-{kind}.json"


def _plain(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and not _is_link(info)


def _lock(path: Path):
    """The OS releases the lock on close, including abrupt process termination."""
    if os.path.lexists(path) and not _plain(path):
        raise ConversionError("断点记录位置异常，请检查是否存在链接")
    stream = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            stream.seek(4096)  # Lock beyond any owner signature.
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return stream
    except OSError as exc:
        stream.close()
        raise ConversionError("另一个任务正在使用断点记录，请稍后重试") from exc


def _absolute(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or "\0" in value:
        raise ValueError("无效的恢复路径")
    return path


def load_recovery(kind: str) -> JobRequest | None:
    """Read local settings and paths only. Never start work or probe a source here."""
    from .jobs import JobItem, JobRequest

    path = _journal(kind)
    try:
        if not _plain(path) or path.stat().st_size > 16 * 1024 * 1024:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] != 1 or data["kind"] != kind or not isinstance(data["sources"], list):
            return None
        output = _absolute(data["output"]) if data["output"] is not None else None
        sources = dict.fromkeys(_absolute(value) for value in data["sources"])
        allowed = SUPPORTED_DOCUMENTS if kind == "conversion" else {".pptx"}
        if not sources or any(p.suffix.lower() not in allowed or p.name.startswith("~$") for p in sources):
            return None
        items = tuple(JobItem(f"{kind}-{i}", path) for i, path in enumerate(sources, 1))
        raw = data["options"]
        pages = PageSelection(**raw.pop("page_selection"))
        if pages.mode not in {"all", "odd", "even", "custom"} or not isinstance(pages.expression, str):
            return None
        if pages.mode == "custom":
            pages.ranges()
        options = RenderOptions(**raw, page_selection=pages)
        media = MediaFilter(**data["media_filter"])
        flags = (*asdict(media).values(), data["overwrite"], data["contact_sheet"], options.tiled)
        if any(type(value) is not bool for value in flags):
            return None
        if any(type(value) is not int for value in (options.dpi, options.target_pixels, options.jpeg_quality)):
            return None
        if data["backend"] not in {"auto", "office", "libreoffice"}:
            return None
        return JobRequest(kind, items, output, options, data["backend"], data["overwrite"], media,
                          contact_sheet=data["contact_sheet"], resume=True)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return None


def _effective(options: RenderOptions) -> RenderOptions:
    """Exclude presentation labels and values from inactive controls."""
    selection = options.page_selection
    if selection.mode != "custom":
        selection = PageSelection(selection.mode)
    return replace(
        options, preset="custom", page_selection=selection,
        dpi=options.dpi if options.sizing_mode == "dpi" else 300,
        target_pixels=options.target_pixels if options.sizing_mode != "dpi" else 1920,
        jpeg_quality=options.jpeg_quality if options.output_format == "jpeg" else 92,
    )


def recovery_compatible(saved: JobRequest, request: JobRequest) -> bool:
    def destination(job):
        return Path(os.path.abspath(job.output)) if job.output else None

    if saved.kind != request.kind or destination(saved) != destination(request):
        return False
    if saved.kind == "conversion":
        return saved.backend == request.backend and _effective(saved.options) == _effective(request.options)
    return (saved.overwrite == request.overwrite and saved.media_filter == request.media_filter
            and saved.contact_sheet == request.contact_sheet)


class Recovery:
    """One writer per queue. A retry only removes the files it finishes."""

    def __init__(self, request: JobRequest):
        if not request.resume:
            raise ValueError("未启用断点续跑")
        self.request = request
        self.path = _journal(request.kind)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._guard = _lock(self.path.with_suffix(".lock"))
        try:
            if os.path.lexists(self.path) and not _plain(self.path):
                raise ConversionError("断点记录位置异常，请检查是否存在链接")
            saved = load_recovery(request.kind)
            if saved and not recovery_compatible(saved, request):
                raise ConversionError("断点记录的设置不同，请先恢复或丢弃之前的记录")
            self.pending = dict.fromkeys(i.source for i in saved.items) if saved else {}
            self.pending.update(dict.fromkeys(i.source for i in request.items))
            self._save()
        except Exception:
            self.close()
            raise

    def _save(self):
        if not self.pending:
            self.path.unlink(missing_ok=True)
            return
        request = self.request
        data = {
            "version": 1, "kind": request.kind, "sources": list(map(str, self.pending)),
            "output": os.path.abspath(request.output) if request.output else None, "options": asdict(request.options),
            "backend": request.backend, "media_filter": asdict(request.media_filter),
            "overwrite": request.overwrite, "contact_sheet": request.contact_sheet,
        }
        stream = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf-8")
        temporary = Path(stream.name)
        try:
            with stream:
                json.dump(data, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def complete(self, source: Path) -> None:
        if self.request.kind == "conversion":
            _discard_pages(self.request.output or source.parent, source)
        self.pending.pop(source, None)
        self._save()

    def close(self) -> None:
        self._guard.close()


def discard_recovery(kind: str, expected: JobRequest | None = None) -> None:
    path = _journal(kind)
    if not os.path.lexists(path):
        return
    with _lock(path.with_suffix(".lock")):
        saved = load_recovery(kind)
        if expected is not None and saved != expected:
            raise ConversionError("续跑记录已变化，请重新打开记录后再确认")
        if saved and kind == "conversion":
            for item in saved.items:
                _discard_pages(saved.output or item.source.parent, item.source)
        if _plain(path):
            path.unlink()


_PAGE = re.compile(r"([0-9]{1,10})\.([0-9a-f]{24})\.([0-9a-f]{64})\.[0-9a-f]{8}\.page")


def _digest(path, cancel, identity=""):
    digest = hashlib.sha256(identity.encode("ascii"))
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            _check_cancelled(cancel)
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def _storage(root: Path, source: Path, create: bool):
    """Only use a derived direct child with our matching marker. Never remove a tree."""
    owner = hashlib.sha256(os.path.normcase(str(source.absolute())).encode("utf-8")).hexdigest()
    folder = root / f".pdf2pic-resume-{owner[:24]}"
    marker = folder / ".owner"
    if not os.path.lexists(folder):
        if not create:
            yield None
            return
        folder.mkdir()
        with marker.open("x", encoding="ascii") as stream:
            stream.write(owner)
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or _is_link(info) or not os.path.lexists(marker)
            or not _plain(marker) or marker.stat().st_size != 64 or marker.read_bytes() != owner.encode()):
        if create:
            raise ConversionError(f"无法核对断点目录归属，请关闭断点续跑或检查目录：{folder}")
        yield None
        return
    guard = _lock(marker)
    try:
        yield folder
    finally:
        guard.close()
        try:
            if (not _is_link(folder.lstat()) and _plain(marker) and marker.stat().st_size == 64
                    and marker.read_bytes() == owner.encode() and all(path == marker for path in folder.iterdir())):
                marker.unlink()
                folder.rmdir()
        except OSError:
            pass


def _remove_verified(path: Path, match, cancel=None) -> None:
    stamp = _stamp(path)
    identity = f"{match[1]}.{match[2]}."
    if _plain(path) and _digest(path, cancel, identity) == match[3] and _stamp(path) == stamp:
        path.unlink()


def _discard_pages(root: Path, source: Path) -> None:
    with _storage(root, source, False) as folder:
        if folder:
            for path in folder.iterdir():
                match = _PAGE.fullmatch(path.name)
                if match:
                    _remove_verified(path, match)


def _stamp(path: Path):
    info = path.lstat()
    return info.st_ino, info.st_size, info.st_mtime_ns


class _Pages:
    def __init__(self, folder, source, options, backend, count, cancel):
        self.folder, self.source, self.cancel = folder, source, cancel
        self.original = _stamp(source)
        state = [1, _digest(source, cancel), asdict(_effective(options)), backend, count]
        self.key = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:24]
        self.reused = 0
        self.available = {}
        self.finished = {}
        for path in folder.iterdir():
            match = _PAGE.fullmatch(path.name)
            if match and _plain(path):
                if match[2] == self.key:
                    self.available.setdefault(int(match[1]), []).append((path, match[3]))
                else:
                    _remove_verified(path, match, cancel)

    def reuse(self, index: int, output: Path) -> bool:
        for path, digest in self.available.get(index, ()):
            if path.exists() and _plain(path):
                stamp = _stamp(path)
                if _digest(path, self.cancel, f"{index}.{self.key}.") == digest:
                    self.finished[output] = path, stamp
                    self.reused += 1
                    return True
        return False

    def record(self, index: int, output: Path) -> None:
        # Bind the digest to both the source page number and the render settings.
        identity = f"{index}.{self.key}."
        digest = _digest(output, self.cancel, identity)
        path = self.folder / f"{identity}{digest}.{secrets.token_hex(4)}.page"
        if os.path.lexists(path):
            raise ConversionError(f"断点文件已被占用：{path}")
        output.rename(path)
        self.finished[output] = path, _stamp(path)

    def finish(self) -> None:
        if self.original != _stamp(self.source):
            raise ConversionError("处理期间源文件已发生变化，请重试")
        for path, stamp in self.finished.values():
            if not _plain(path) or stamp != _stamp(path):
                raise ConversionError("处理期间断点文件已变化，请重试")
        _check_cancelled(self.cancel)
        for output, (path, _) in self.finished.items():
            path.rename(output)


@contextmanager
def page_checkpoints(enabled, root, source, options, backend, count, cancel):
    if not enabled:
        yield None
        return
    with _storage(root, source, True) as folder:
        cache = _Pages(folder, source, options, backend, count, cancel)
        yield cache
        cache.finish()
