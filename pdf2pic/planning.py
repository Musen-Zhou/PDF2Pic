"""Read-only output planning. No mkdir, write probes or Office automation here."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .core import (
    CancelledError, ConversionError, PdfInspection, inspect_media, inspect_pdf,
    _owns_output, page_filename, safe_output_stem, unique_output_dir,
)

if TYPE_CHECKING:
    from .jobs import JobItem, JobRequest

_Stamp = tuple[int, int, int, int]


@dataclass(frozen=True)
class PlanRow:
    item: JobItem
    directory: Path | None
    action: str
    note: str
    example: str = ""
    count: int | None = None
    size: int | None = None
    inspection: PdfInspection | None = None
    stamp: _Stamp | None = None
    destination_stamp: tuple[_Stamp, _Stamp] | None = None

    def check_source(self):
        if self.action == "错误":
            raise ConversionError(self.note)
        if self.stamp != _stamp(self.item.source):
            raise ConversionError("源文件在预览后已变化，请重新查看输出计划")

    def check_destination(self, request: JobRequest) -> Path:
        """Validate this exact reservation even if an earlier job failed."""
        self.check_source()
        source = self.item.source
        root = (request.output or source.parent).expanduser().resolve()
        target = self.directory
        if target is not None and target.parent == root:
            if self.action in {"覆盖", "跳过"}:
                overwrite = self.action == "覆盖"
                if (
                    _policy(request) == ("overwrite" if overwrite else "skip")
                    and _owns_output(target, source, unchanged=overwrite)
                    and self.destination_stamp == _destination_stamp(target)
                ):
                    return target
            elif not os.path.lexists(target):
                return target
        raise ConversionError("输出目录在预览后已变化，请重新查看输出计划")


def _stamp(source: Path) -> _Stamp:
    info = source.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _destination_stamp(target: Path) -> tuple[_Stamp, _Stamp]:
    return _stamp(target), _stamp(target / ".pdf2pic-source")


def _policy(request: JobRequest):
    if request.kind == "media":
        return "overwrite" if request.overwrite else "new"
    return request.options.conflict_policy


def _destination(request: JobRequest, source: Path, reserved=None):
    root = (request.output or source.parent).expanduser().resolve()
    ancestor = next((p for p in (root, *root.parents) if p.exists()), None)
    if ancestor is None or not ancestor.is_dir():
        raise ConversionError(f"输出位置不可用，请检查路径或磁盘（{root}）")
    media = request.kind == "media"
    policy = _policy(request)
    target = unique_output_dir(root, source, media=media, policy=policy, reserved=reserved)
    if target.exists():
        return target, "跳过" if policy == "skip" else "覆盖"
    if media:
        changed = not target.name.endswith("_原始媒体")
    else:
        changed = target.name != safe_output_stem(root, source)
    return target, "另建" if changed else "新建"


def _plan_row(request: JobRequest, item: JobItem, reserved: set[Path], cancel) -> PlanRow:
    source = item.source
    if not source.is_file():
        raise ConversionError("文件不存在或无法访问")
    stamp = _stamp(source)
    target, action = _destination(request, source, reserved)
    destination_stamp = _destination_stamp(target) if action in {"跳过", "覆盖"} else None
    if action == "跳过":
        return PlanRow(item, target, action, "已有同来源结果，按当前策略跳过。",
                       stamp=stamp, destination_stamp=destination_stamp)
    notes = []
    if action == "覆盖":
        notes.append("新结果完整生成后，将替换此来源的已有结果。")
    if action == "另建":
        notes.append("同名目录已占用或需要保护，将另建目录。")
    info = count = size = None
    options = request.options
    if request.kind == "media":
        count, size, example = inspect_media(source, request.media_filter, cancel)
        notes.append("原始素材字节数，不含清单和索引。")
    elif source.suffix.lower() == ".pdf":
        info = inspect_pdf(source, options, cancel)
        count = info.selected_page_count
        size = info.estimated_output_bytes
        pages = options.page_selection.resolve(info.page_count)
        example = page_filename(source, pages[0], info.page_count, options)
        if count > 1:
            example += "   …   " + page_filename(source, pages[-1], info.page_count, options)
        notes.append(f"原文共 {info.page_count} 页，选中 {count} 页。大小为估算值。")
    else:
        selection = options.page_selection
        first = 2 if selection.mode == "even" else 1
        if selection.mode == "custom":
            first = min(start for start, _ in selection.ranges())
        example = page_filename(source, first - 1, first, options)
        notes.append("Office 文档转换后才能确定页数、页码位数和大小。")
    return PlanRow(item, target, action, "".join(notes), example, count, size, info, stamp, destination_stamp)


def build_plan(request: JobRequest, cancel, progress=None) -> tuple[PlanRow, ...]:
    reserved = set()
    rows = []
    for index, item in enumerate(request.items, 1):
        if cancel.is_set():
            raise CancelledError("已取消预览")
        if progress:
            progress(index, len(request.items))
        try:
            row = _plan_row(request, item, reserved, cancel)
            reserved.add(row.directory)
        except CancelledError:
            raise
        except Exception as exc:
            row = PlanRow(item, None, "错误", str(exc) or type(exc).__name__)
        rows.append(row)
    return tuple(rows)


def plan_worker(request, events, cancel):
    rows, error = (), ""
    try:
        def progress(current, total):
            events.put(("status", f"正在生成计划 {current}/{total}"))
        rows = build_plan(request, cancel, progress)
    except CancelledError:
        pass
    except Exception as exc:
        error = str(exc)
    finally:
        events.put(("plan_done", (request, rows, error)))
