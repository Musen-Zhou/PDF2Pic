"""Serial batch processing. Only the UI thread consumes events and touches Tk."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from queue import Queue
from threading import Event
from typing import Literal

from .core import (
    CancelledError,
    ConversionBackend,
    ConversionError,
    MediaFilter,
    RenderOptions,
    SkippedError,
    convert_document,
    discover_documents,
    extract_pptx_media,
    inspect_media,
    inspect_pdf,
    unique_output_dir,
    validate_output_location,
)
from .planning import PlanRow

EventQueue = Queue[tuple[str, object]]


def scan_inputs(paths: tuple[Path, ...], recursive: bool, events: EventQueue, cancel: Event) -> None:
    """Resolve potentially slow folder and network paths away from the UI thread."""
    files = []
    error = ""
    try:
        for path in paths:
            if cancel.is_set():
                break
            candidates = discover_documents(path, recursive, cancel) if path.is_dir() else [path]
            for candidate in candidates:
                if cancel.is_set():
                    break
                files.append(candidate.resolve())
    except CancelledError:
        pass
    except Exception as exc:
        error = f"无法读取文件夹（{exc}）"
    finally:
        events.put(("scan_done", (files, error)))


@dataclass(frozen=True)
class JobItem:
    iid: str
    source: Path


@dataclass(frozen=True)
class JobRequest:
    kind: Literal["conversion", "media"]
    items: tuple[JobItem, ...]
    output: Path | None = None
    options: RenderOptions = RenderOptions()
    backend: ConversionBackend = "auto"
    overwrite: bool = False
    media_filter: MediaFilter = MediaFilter()
    contact_sheet: bool = False
    resume: bool = False


@dataclass
class Confirmation:
    title: str
    message: str
    _ready: Event = field(default_factory=Event, init=False, repr=False)
    _accepted: bool = field(default=False, init=False, repr=False)

    def answer(self, accepted: bool) -> None:
        self._accepted = accepted
        self._ready.set()

    def wait(self, cancel_event: Event) -> bool:
        while not cancel_event.is_set():
            if self._ready.wait(0.1):
                return self._accepted and not cancel_event.is_set()
        return False


def _format_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024:
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TB"


class _Batch:
    def __init__(self, request: JobRequest, events: EventQueue, cancel_event: Event, plan: tuple[PlanRow, ...]) -> None:
        self.request = request
        self.events = events
        self.cancel_event = cancel_event
        self.succeeded = self.failed = self.skipped = 0
        self.plan = {row.item.iid: row for row in plan}
        self.recovery = None

    def record_completion(self, item):
        if self.recovery is not None:
            try:
                self.recovery.complete(item.source)
            except (OSError, ConversionError) as exc:
                self.events.put(("warning", f"输出已完成，更新断点记录失败（{exc}）"))

    def task(self, item: JobItem, **changes) -> None:
        self.events.put(("task", (self.request.kind, item.iid, changes)))

    def fail(self, item: JobItem, exc: Exception) -> None:
        self.failed += 1
        reason = str(exc) or type(exc).__name__
        self.task(item, status="failed", error=reason, progress="—", result_path=None)
        self.events.put(("log", f"失败：{item.source}（{reason}）"))

    def cancel(self, item: JobItem) -> None:
        self.cancel_event.set()
        self.task(item, status="cancelled", error="任务已取消", progress="—", result_path=None)
        self.events.put(("log", f"已取消：{item.source}"))

    def skip(self, item: JobItem, directory: Path) -> None:
        self.record_completion(item)
        self.skipped += 1
        self.task(item, status="skipped", progress="—", error="", result_path=directory)
        self.events.put(("log", f"已跳过：{item.source} → {directory}"))

    def confirm(self, title: str, message: str) -> bool:
        prompt = Confirmation(title, message)
        self.events.put(("confirm", prompt))
        if prompt.wait(self.cancel_event):
            return True
        self.cancel_event.set()
        return False

    def preflight(self) -> list[JobItem]:
        ready: list[JobItem] = []
        disk_by_root: dict[Path, Path] = {}
        volumes: dict[int, Path] = {}
        free: dict[Path, int] = {}
        estimated: dict[Path, int] = {}
        pixels = 0
        total = len(self.request.items)
        for index, item in enumerate(self.request.items, 1):
            if self.cancel_event.is_set():
                return []
            self.events.put(("status", f"正在检查文件 {index}/{total}"))
            try:
                if not item.source.is_file():
                    raise ConversionError("文件不存在或无法访问")
                root = self.request.output or item.source.parent
                planned = self.plan.get(item.iid)
                if planned:
                    planned.check_source()
                    if planned.action == "跳过":
                        planned.check_destination(self.request)
                        self.skip(item, planned.directory)
                        continue
                elif self.request.kind == "conversion" and self.request.options.conflict_policy == "skip":
                    # Existing results need neither PDF inspection nor an Office export.
                    existing = unique_output_dir(root, item.source)
                    if existing.exists():
                        self.skip(item, existing)
                        continue
                if root not in disk_by_root:
                    path = validate_output_location(root)
                    # A batch may span several directories on the same disk.
                    disk_by_root[root] = volumes.setdefault(path.stat().st_dev, path)
                size = None
                if self.request.kind == "media":
                    size = planned.size if planned else inspect_media(
                        item.source, self.request.media_filter, self.cancel_event
                    )[1]
                elif item.source.suffix.lower() == ".pdf":
                    info = planned.inspection if planned else inspect_pdf(
                        item.source, self.request.options, cancel_event=self.cancel_event
                    )
                    self.task(item, page_count=info.selected_page_count)
                    size = info.estimated_output_bytes
                    pixels += info.estimated_pixels
                if size is not None:
                    disk = disk_by_root[root]
                    if disk not in free:
                        free[disk] = shutil.disk_usage(disk).free
                    estimated[disk] = estimated.get(disk, 0) + size
                ready.append(item)
            except CancelledError:
                self.cancel(item)
                return []
            except Exception as exc:
                self.fail(item, exc)

        if self.cancel_event.is_set():
            return []
        for disk, size in estimated.items():
            if size > free[disk] * 0.8 and not self.confirm(
                "磁盘空间可能不足",
                f"{disk} 所在磁盘预计需写入约 {_format_bytes(size)}，"
                f"可用空间 {_format_bytes(free[disk])}。仍要继续吗？",
            ):
                return []
        if pixels > 500_000_000 and not self.confirm(
            "任务规模较大",
            f"选中 PDF 预计输出约 {pixels / 1_000_000:.0f} 百万像素，"
            "处理时间和磁盘占用可能较高。仍要继续吗？",
        ):
            return []
        return ready

    def process(self, item: JobItem, index: int, total: int) -> None:
        request = self.request

        def progress(_name: str, current: int, count: int) -> None:
            self.events.put(("page", (request.kind, item.iid, current, count, index, total)))
            if request.kind == "media" and request.contact_sheet and current == count:
                self.events.put(("status", "正在生成素材索引…"))

        self.task(item, status="processing", progress="0%", error="", result_path=None)
        self.events.put(("status", f"正在处理文件 {index}/{total}"))
        self.events.put(("log", f"[{index}/{total}] 处理：{item.source}"))
        try:
            planned = self.plan.get(item.iid)
            check_output = (lambda: planned.check_destination(request)) if planned else None
            if check_output:
                check_output()
            if request.kind == "conversion":
                result = convert_document(
                    item.source, request.output or item.source.parent, request.options, request.backend,
                    progress=progress, cancel_event=self.cancel_event, resume=request.resume, check_output=check_output,
                )
                count, details = result.page_count, f"{result.page_count} 页，{result.backend}"
                if result.reused_pages:
                    details += f"，沿用 {result.reused_pages} 页"
            else:
                result = extract_pptx_media(
                    item.source, request.output, media_filter=request.media_filter, overwrite=request.overwrite,
                    progress=progress, cancel_event=self.cancel_event, contact_sheet=request.contact_sheet,
                    check_output=check_output,
                )
                count, details = result.count, f"{result.count} 个媒体"
            if planned and (result.output_dir != planned.directory or planned.count not in (None, count)):
                self.events.put(("warning", f"实际输出与计划不同，请核对 {result.output_dir}（{details}）"))
            self.record_completion(item)
            self.task(item, status="completed", page_count=count, progress="100%", result_path=result.output_dir)
            self.succeeded += 1
            self.events.put(("log", f"完成：{item.source.name} → {result.output_dir}（{details}）"))
        except CancelledError:
            self.cancel(item)
            return
        except SkippedError as exc:
            self.skip(item, exc.directory)
        except Exception as exc:
            self.fail(item, exc)
        self.events.put(("overall", index / total * 100))


def run_batch(request: JobRequest, events: EventQueue, cancel_event: Event, *, plan: tuple[PlanRow, ...] = ()) -> None:
    """Finish exactly once, including on a declined warning or an unexpected error."""
    batch = _Batch(request, events, cancel_event, plan)
    try:
        if plan and request.items != tuple(row.item for row in plan):
            raise ConversionError("计划中的文件与当前队列不同，请重新预览")
        if request.resume:
            from .recovery import Recovery
            batch.recovery = Recovery(request)
        ready = batch.preflight()
        for index, item in enumerate(ready, 1):
            if cancel_event.is_set():
                break
            batch.process(item, index, len(ready))
    except Exception as exc:
        batch.failed += 1
        events.put(("log", f"批处理异常中止：{exc}"))
    finally:
        if batch.recovery is not None:
            try:
                batch.recovery.close()
            except OSError as exc:
                events.put(("warning", f"关闭断点记录失败（{exc}）"))
        cancelled = cancel_event.is_set()
        summary = f"成功 {batch.succeeded}，失败 {batch.failed}，跳过 {batch.skipped}"
        events.put(("log", f"{'已取消' if cancelled else '已结束'}，{summary}"))
        events.put(("done", (batch.succeeded, batch.failed, batch.skipped, cancelled)))
