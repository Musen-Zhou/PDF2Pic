from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from tkinterdnd2 import TkinterDnD

from .core import (
    RENDER_PRESETS,
    NAMING_LABELS,
    SUPPORTED_DOCUMENTS,
    MediaFilter,
    PageSelection,
    RenderOptions,
    find_libreoffice,
    office_available,
)
from .dialogs import manage_profiles, show_plan, show_recovery
from .jobs import JobItem, JobRequest, run_batch, scan_inputs
from .planning import plan_worker
from .recovery import load_recovery, recovery_compatible
from .preview import show_preview
from .widgets import TaskPane, button, rule, scrollable_settings
from .metadata import APP_METADATA
from .settings import AppSettings, ImageProfile, load_profiles, load_settings, logs_dir, save_settings
from .theme import ThemeManager


STATUS_LABELS = {
    "waiting": "等待",
    "processing": "处理中",
    "completed": "完成",
    "failed": "失败",
    "skipped": "已跳过",
    "cancelled": "已取消",
}

PRESET_LABELS = {preset.label: key for key, preset in RENDER_PRESETS.items()}
PRESET_KEYS = {key: preset.label for key, preset in RENDER_PRESETS.items()}
PROFILE_PREFIX = "我的 · "
NAMING_KEYS = {label: key for key, label in NAMING_LABELS.items()}
SIZE_MODE_LABELS = {"dpi": "按 DPI", "width": "指定宽度", "height": "指定高度"}
SIZE_MODE_KEYS = {value: key for key, value in SIZE_MODE_LABELS.items()}
PAGE_MODE_LABELS = {"all": "全部页面", "odd": "奇数页", "even": "偶数页", "custom": "自定义范围"}
PAGE_MODE_KEYS = {value: key for key, value in PAGE_MODE_LABELS.items()}
CONFLICT_LABELS = {"new": "创建新目录", "skip": "跳过已有结果", "overwrite": "覆盖已有结果"}
ENGINE_LABELS = {"auto": "自动选择", "office": "Microsoft Office", "libreoffice": "LibreOffice"}
ENGINE_KEYS = {v: k for k, v in ENGINE_LABELS.items()}
CONFLICT_KEYS = {value: key for key, value in CONFLICT_LABELS.items()}


@dataclass
class TaskItem:
    iid: str
    source: Path
    status: str = "waiting"
    page_count: int | None = None
    progress: str = "—"
    result_path: Path | None = None
    error: str = ""


class PDF2PicApp(TkinterDnD.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_METADATA.app_name} · 文档图片工具")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.theme = ThemeManager(self)
        self.theme.apply()
        px = self.theme.px
        width = min(px(1140), self.winfo_screenwidth() - 16)
        height = min(px(778), self.winfo_screenheight() - 80)
        self.geometry(f"{width}x{height}")
        self.minsize(px(840), px(500))
        self.settings = load_settings()
        self.profiles = load_profiles()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.conversion_tasks: dict[str, TaskItem] = {}
        self.media_tasks: dict[str, TaskItem] = {}
        self._task_sequence = 0
        self._run_log_path: Path | None = None
        self._log_visible = False
        self._closing = False
        self._active_kind = None
        self._status = {"conversion": "等待添加文件", "media": "等待添加文件"}
        self.panes = {}
        self.sidebars = {}
        self.start_buttons = {}
        self.plan_buttons = {}
        self.resume_vars = {kind: tk.BooleanVar(value=False) for kind in ("conversion", "media")}
        self.output_rows = {}
        self.recursive_var = tk.BooleanVar(value=False)
        self.page_expression_placeholder = "例如：1-5,8,10-12"
        self._page_placeholder_active = False

        default_output = Path.home() / "Documents" / "PDF2Pic输出"
        self.conversion_output_var = tk.StringVar(value=self.settings.conversion_output or str(default_output / "文档图片"))
        self.media_output_var = tk.StringVar(value=self.settings.media_output or str(default_output / "PPT媒体"))
        self.preset_var = tk.StringVar(value=PRESET_KEYS.get(self.settings.preset, "自定义"))
        self.dpi_var = tk.StringVar(value=self.settings.dpi)
        self.sizing_mode_var = tk.StringVar(value=SIZE_MODE_LABELS.get(self.settings.sizing_mode, "按 DPI"))
        self.target_pixels_var = tk.StringVar(value=self.settings.target_pixels)
        self.format_var = tk.StringVar(value=self.settings.output_format)
        self.quality_var = tk.StringVar(value=self.settings.jpeg_quality)
        self.naming_var = tk.StringVar(value=NAMING_LABELS[self.settings.naming])
        self.tiled_var = tk.BooleanVar(value=self.settings.tiled)
        self.sheet_var = tk.BooleanVar(value=self.settings.contact_sheet)
        self.page_mode_var = tk.StringVar(value=PAGE_MODE_LABELS.get(self.settings.page_mode, "全部页面"))
        self.page_expression_var = tk.StringVar(value=self.settings.page_expression)
        self.conflict_var = tk.StringVar(value=CONFLICT_LABELS.get(self.settings.conflict_policy, "创建新目录"))
        self.backend_var = tk.StringVar(value=ENGINE_LABELS[self.settings.backend])
        self.custom_output_var = tk.BooleanVar(value=self.settings.custom_output)
        self.media_custom_output_var = tk.BooleanVar(value=self.settings.media_custom_output)
        self.media_images_var = tk.BooleanVar(value=self.settings.media_images)
        self.media_audio_var = tk.BooleanVar(value=self.settings.media_audio)
        self.media_video_var = tk.BooleanVar(value=self.settings.media_video)
        self.media_other_var = tk.BooleanVar(value=self.settings.media_other)
        self.media_overwrite_var = tk.BooleanVar(value=self.settings.media_overwrite)
        self.advanced_visible_var = tk.BooleanVar(value=self.settings.advanced_visible)
        self.status_var = tk.StringVar(value="就绪")
        self.progress_var = tk.DoubleVar(value=0)

        self._build_ui()
        self._set_profiles(self.profiles)
        if self.settings.profile in self.profiles and self.profiles[self.settings.profile] == ImageProfile.from_options(
            self._render_options()
        ):
            self.preset_var.set(PROFILE_PREFIX + self.settings.profile)
        self._sync_controls()
        self._refresh()
        self._update_recovery()
        # Wheel input scrolls the panel, even above the overwrite selector.
        for control in ("TCombobox", "TSpinbox"):
            self.unbind_class(control, "<MouseWheel>")
        for var in (self.sizing_mode_var, self.dpi_var, self.target_pixels_var, self.format_var, self.quality_var,
                    self.naming_var, self.tiled_var):
            var.trace_add("write", self._mark_custom)
        self.bind("<Control-o>", lambda _: self._pick_files(self.active_kind))
        self.bind("<Control-Shift-O>", lambda _: self._pick_folder(self.active_kind))
        self.bind("<Control-Return>", lambda _: self._start(self.active_kind))
        self.bind("<Control-p>", lambda _: self._start(self.active_kind, preview_plan=True))
        self.bind("<Escape>", lambda _: self._cancel() if self.running else None)
        self._poll = self.after(80, self._drain_events)

    @property
    def running(self):
        return self.worker is not None

    @property
    def active_kind(self):
        return "media" if self.notebook.index("current") == 1 else "conversion"

    def _build_ui(self):
        theme, px = self.theme, self.theme.px
        self._build_activity()
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True)
        for kind, text, icon in (("conversion", "文档转图片", "doc"), ("media", "PPTX 媒体提取", "photo")):
            page = ttk.Frame(self.notebook, padding=(px(22), px(20), px(22), 0), style="App.TFrame")
            self.notebook.add(page, text="  " + text, image=theme.icon(icon), compound="left")
            page.rowconfigure(0, weight=1)
            page.columnconfigure(0, weight=1)
            page.columnconfigure(1, minsize=px(364))
            pane = self.panes[kind] = TaskPane(page, self, kind)
            pane.grid(row=0, column=0, sticky="nswe", padx=(0, px(18)))
            panel = ttk.Frame(page, style="Card.TFrame", width=px(364))
            panel.grid(row=0, column=1, sticky="nswe")
            panel.pack_propagate(False)
            action = ttk.Frame(panel, style="Surface.TFrame")
            action.pack(side="bottom", fill="x", padx=px(20), pady=(px(8), px(20)))
            label = "开始转换" if kind == "conversion" else "开始提取"
            plan = self.plan_buttons[kind] = button(
                action, theme, "输出计划", lambda k=kind: self._start(k, preview_plan=True), "log", "", "accent")
            plan.pack(side="left", fill="y", padx=(0, px(9)))
            start = self.start_buttons[kind] = button(
                action, theme, label, lambda k=kind: self._start(k), "play", "Primary", "surface")
            start.pack(side="right", fill="x", expand=True)
            host = ttk.Frame(panel, style="Surface.TFrame")
            host.pack(fill="both", expand=True, pady=(px(18), 0), padx=px(1))
            content = self.sidebars[kind] = scrollable_settings(host, theme)
            self._build_settings(content, kind)
        self.convert_button, self.extract_button = self.start_buttons.values()
        self.conversion_tree, self.media_tree = (pane.tree for pane in self.panes.values())
        self.notebook.enable_traversal()
        self.notebook.bind("<<NotebookTabChanged>>", self._tab_changed)
        brand = ttk.Label(self, text="  PDF2Pic", image=theme.images["logo"], compound="left", style="Brand.TLabel")
        brand.place(x=px(24), y=px(14))
        extra = ttk.Frame(self, style="Surface.TFrame")
        extra.place(relx=1, x=-px(20), y=px(16), anchor="ne")
        ttk.Label(extra, text="  本机处理", image=theme.icon("shield", "success"), compound="left",
                  style="SurfaceMuted.TLabel").pack(side="left", padx=px(15))
        self.recovery_button = button(extra, theme, "续跑记录", self._manage_recovery, "retry")
        self.recovery_button.pack(side="left", padx=(0, px(6)))
        button(extra, theme, "关于", self._show_about, "about").pack(side="left")

    def _tab_changed(self, _event=None):
        for index, icon in enumerate(("doc", "photo")):
            color = "accent" if self.notebook.index("current") == index else "muted"
            self.notebook.tab(index, image=self.theme.icon(icon, color))
        if not self.running:
            self.status_var.set(self._status[self.active_kind])

    def _build_activity(self):
        theme, px = self.theme, self.theme.px
        self.log_container = ttk.Frame(self, style="App.TFrame", padding=(px(22), 0, px(22), px(12)))
        self.log = tk.Text(self.log_container, height=4, state="disabled", wrap="word", relief="flat",
                           padx=px(12), pady=px(8), font=theme.font(13), foreground=theme.colors["text"])
        scroll = ttk.Scrollbar(self.log_container, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        self.activity = bar = ttk.Frame(self, style="App.TFrame", padding=(px(22), px(10)))
        bar.pack(side="bottom", fill="x")
        self.log_toggle_button = button(bar, theme, "运行日志", self._toggle_log, "log", "Bar")
        self.log_toggle_button.pack(side="left")
        ttk.Label(bar, text="  ·  ", style="Muted.TLabel").pack(side="left")
        ttk.Label(bar, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        self.progress = ttk.Progressbar(bar, variable=self.progress_var, maximum=100, length=px(154))
        self.cancel_button = button(bar, theme, "取消任务", self._cancel, "cancel", "Stop", "danger")
        if APP_METADATA.author_name and APP_METADATA.is_safe_url(APP_METADATA.author_url):
            author = ttk.Label(bar, text=f"{APP_METADATA.author_name}  ↗", style="Link.TLabel", cursor="hand2")
            author.pack(side="right", padx=(px(12), 0))
            author.bind("<Button-1>", lambda _: self._open_url(APP_METADATA.author_url))
        ttk.Label(bar, text=f"v{APP_METADATA.version}  ·  {APP_METADATA.license_name}", style="Muted.TLabel").pack(side="right")

    def _build_settings(self, parent, kind):
        theme, px = self.theme, self.theme.px
        media = kind == "media"
        title = ttk.Frame(parent, style="Surface.TFrame")
        title.pack(fill="x", pady=(0, px(13)))
        heading = "提取设置" if media else "转换设置"
        ttk.Label(title, text="  " + heading, image=theme.icon("tune", "accent", 19),
                  compound="left", style="Heading.TLabel").pack(side="left")
        button(title, theme, "重置", lambda: self._reset(kind), "reset").pack(side="right")
        if not media:
            ttk.Button(title, text="我的方案", style="Plain.TButton",
                       command=lambda: manage_profiles(self)).pack(side="right", padx=px(6))
        if media:
            self._media_options(parent)
        else:
            self._image_options(parent)
        rule(parent).pack(fill="x", pady=px(14))
        ttk.Label(parent, text="  输出位置", image=theme.icon("folder", "accent", 18),
                  compound="left", style="Heading.TLabel").pack(anchor="w")
        custom = self.media_custom_output_var if media else self.custom_output_var
        path = self.media_output_var if media else self.conversion_output_var
        output = ttk.Frame(parent, style="Surface.TFrame")
        output.pack(fill="x", pady=(px(9), px(12)))
        output.columnconfigure(0, weight=1)
        ttk.Checkbutton(output, text="指定统一输出目录", variable=custom,
                        command=self._sync_output_controls).grid(row=0, column=0, sticky="w")
        hint = "默认在源文件旁创建“文件名_原始媒体”目录" if media else "默认在源文件旁创建同名文件夹"
        note = ttk.Label(output, text=hint, style="SurfaceMuted.TLabel")
        note.grid(row=1, column=0, sticky="w", pady=(px(4), 0))
        destination = ttk.Frame(output, style="Surface.TFrame")
        destination.grid(row=1, column=0, sticky="ew", pady=(px(6), 0))
        ttk.Button(destination, text="浏览", command=lambda: self._choose_output(path)).pack(side="right", padx=(px(6), 0))
        ttk.Entry(destination, textvariable=path, width=6).pack(side="left", fill="x", expand=True)
        self.output_rows[kind] = custom, note, destination
        if media:
            ttk.Checkbutton(parent, text="覆盖此文件的已有提取结果", variable=self.media_overwrite_var).pack(anchor="w")
        else:
            self._field_combo(parent, "已有结果", self.conflict_var, CONFLICT_KEYS)
            rule(parent).pack(fill="x", pady=(px(14), px(6)))
            self.advanced_button = ttk.Button(parent, style="Plain.TButton", command=self._toggle_advanced,
                                              compound="right", cursor="hand2")
            self.advanced_button.pack(fill="x")
            self.advanced_frame = ttk.Frame(parent, style="Surface.TFrame")
            self._field_combo(self.advanced_frame, "转换引擎", self.backend_var, ENGINE_KEYS)
            self.engine_status = ttk.Label(self.advanced_frame, style="SurfaceMuted.TLabel", wraplength=px(285))
            self.engine_status.pack(fill="x", pady=(px(8), 0))

    def _field_combo(self, parent, label, variable, values, command=None):
        line = self._field(parent, label)
        combo = ttk.Combobox(line, textvariable=variable, values=tuple(values), state="readonly", width=6)
        combo.pack(side="left", expand=True, fill="x")
        if command:
            combo.bind("<<ComboboxSelected>>", command)
        return combo

    def _field(self, parent, label):
        line = ttk.Frame(parent, style="Surface.TFrame")
        line.pack(fill="x")
        ttk.Label(line, text=label, style="Field.TLabel", width=9).pack(side="left")
        return line

    def _image_options(self, parent):
        px = self.theme.px
        self.preset_combo = self._field_combo(parent, "图片预设", self.preset_var, PRESET_LABELS, self._apply_preset)
        choices = self._field(parent, "输出格式")
        choices.pack_configure(pady=(px(11), 0))
        for fmt in ("png", "jpeg"):
            ttk.Radiobutton(choices, text=fmt.upper(), value=fmt, variable=self.format_var, width=6,
                            style="Option.TRadiobutton", command=self._sync_quality_controls).pack(
                side="left", fill="x", expand=True, padx=(px(6) if fmt == "jpeg" else 0, 0))
        self.quality_row = self._field(parent, "图片质量")
        self.quality_spin = ttk.Spinbox(self.quality_row, from_=1, to=100, textvariable=self.quality_var, width=6)
        self.quality_spin.pack(side="left", fill="x", expand=True)
        self.size_row = size = self._field(parent, "图像尺寸")
        size.pack_configure(pady=(px(11), 0))
        mode = ttk.Combobox(size, textvariable=self.sizing_mode_var, values=tuple(SIZE_MODE_KEYS),
                            state="readonly", width=7)
        mode.pack(side="left", expand=True, fill="x", padx=(0, px(6)))
        mode.bind("<<ComboboxSelected>>", self._sync_size_controls)
        self.dpi_combo = ttk.Combobox(size, textvariable=self.dpi_var, values=(72, 96, 150, 200, 300, 600),
                                     state="readonly", width=5)
        self.pixel_spin = ttk.Spinbox(size, from_=100, to=30000, textvariable=self.target_pixels_var, width=6)
        pages = ttk.Frame(parent, style="Surface.TFrame")
        pages.pack(fill="x", pady=(px(11), 0))
        self._field_combo(pages, "页面范围", self.page_mode_var, PAGE_MODE_KEYS, self._sync_page_controls)
        self.page_expression_entry = ttk.Entry(pages, textvariable=self.page_expression_var)
        self.page_expression_entry.bind("<FocusIn>", self._clear_page_placeholder)
        self.page_expression_entry.bind("<FocusOut>", self._restore_page_placeholder)
        naming = self._field_combo(parent, "文件命名", self.naming_var, NAMING_KEYS)
        naming.master.pack_configure(pady=(px(11), 0))
        self.tiled_check = ttk.Checkbutton(parent, text="超大 PNG 分块渲染", variable=self.tiled_var,
                                           command=self._sync_size_controls)
        self.tiled_check.pack(anchor="w", pady=(px(9), 0))

    def _media_options(self, parent):
        px = self.theme.px
        ttk.Label(parent, text="选择需要提取的原始素材", style="SurfaceMuted.TLabel").pack(anchor="w")
        choices = ttk.Frame(parent, style="Surface.TFrame")
        choices.pack(fill="x", pady=(px(12), px(15)))
        choices.columnconfigure((0, 1), weight=1)
        for i, (label, var) in enumerate((("图片", self.media_images_var), ("音频", self.media_audio_var),
                                          ("视频", self.media_video_var), ("其他", self.media_other_var))):
            ttk.Checkbutton(choices, text=label, variable=var).grid(row=i//2, column=i%2, sticky="w", pady=px(5))
        ttk.Label(parent, text="生成 CSV 媒体清单，记录引用页码、\n图片尺寸和重复素材。", wraplength=px(268),
                  style="SurfaceMuted.TLabel", justify="left").pack(anchor="w")
        ttk.Checkbutton(parent, text="同时生成缩略图索引", variable=self.sheet_var).pack(
            anchor="w", pady=(px(18), px(4)))
        ttk.Label(parent, text="离线查看素材，按文件名、页码或重复组筛选。", style="Small.TLabel").pack(anchor="w")

    def _tasks_for(self, kind):
        return self.conversion_tasks if kind == "conversion" else self.media_tasks

    def _tree_for(self, kind):
        return self.panes[kind].tree

    def _refresh(self):
        self.recovery_button.state(["disabled" if self.running else "!disabled"])
        for kind, pane in self.panes.items():
            tasks = self._tasks_for(kind)
            pane.refresh(tasks)
            waiting = sum(t.status in {"waiting", "cancelled"} for t in tasks.values())
            self.plan_buttons[kind].state(["!disabled" if waiting and not self.running else "disabled"])
            label = "开始转换" if kind == "conversion" else "开始提取"
            self.start_buttons[kind].configure(
                state="normal" if waiting and not self.running else "disabled",
                text=f"  {label}" + (f"  ({waiting})" if waiting else ""),
            )

    def _queue_changed(self, kind, message=None):
        tasks = self._tasks_for(kind)
        count = sum(t.status in {"waiting", "cancelled"} for t in tasks.values())
        self._status[kind] = message or (f"{count} 个文件待处理" if tasks else "等待添加文件")
        self._refresh()
        if kind == self.active_kind and not self.running:
            self.status_var.set(self._status[kind])

    def _add_tasks(self, kind, paths, *, resolved=False):
        if self.running:
            return
        tasks, tree = self._tasks_for(kind), self._tree_for(kind)
        existing = {task.source for task in tasks.values()}
        supported = SUPPORTED_DOCUMENTS if kind == "conversion" else {".pptx"}
        new = []
        for path in paths:
            path = Path(path)
            if path.name.startswith("~$") or path.suffix.lower() not in supported:
                continue
            source = path if resolved else path.resolve()
            if source in existing:
                continue
            self._task_sequence += 1
            iid = f"{kind}-{self._task_sequence}"
            task = TaskItem(iid=iid, source=source)
            tasks[iid] = task
            tree.insert("", "end", iid=iid, values=self._task_values(task), tags=(task.status,))
            existing.add(source)
            new.append(iid)
        if new:
            tree.selection_set(new[0])
            tree.focus(new[0])
            tree.see(new[0])
        self._queue_changed(kind, None if new else "没有可添加的新文件，请检查格式或重复项")

    @staticmethod
    def _task_values(task: TaskItem) -> tuple[str, str, str, str, str, str]:
        # The result column is narrow. The details menu shows the complete path.
        result = task.error or (task.result_path.name if task.result_path else "")
        return (
            task.source.name,
            task.source.suffix.upper().lstrip("."),
            str(task.page_count) if task.page_count is not None else "—",
            STATUS_LABELS[task.status],
            task.progress,
            result,
        )

    def _set_task(self, kind: str, iid: str, **changes) -> None:
        task = self._tasks_for(kind).get(iid)
        if task is None:
            return
        for key, value in changes.items():
            setattr(task, key, value)
        tree = self._tree_for(kind)
        if tree.exists(iid):
            tree.item(iid, values=self._task_values(task), tags=(task.status,))

    def _pick_files(self, kind):
        if self.running:
            return
        types = [("PowerPoint 演示文稿", "*.pptx")] if kind == "media" else [
            ("支持的文档", "*.pdf *.doc *.docx *.ppt *.pptx")]
        selected = filedialog.askopenfilenames(filetypes=types)
        if selected:
            self._import_paths(kind, [Path(path) for path in selected])

    def _pick_folder(self, kind):
        if self.running:
            return
        selected = filedialog.askdirectory()
        if selected:
            self._import_paths(kind, [Path(selected)])

    def _drop(self, kind, event):
        if self.running:
            return "refuse_drop"
        self._import_paths(kind, [Path(p) for p in self.tk.splitlist(event.data)])
        return "copy"

    def _import_paths(self, kind, paths):
        if self.running:
            return
        self._launch(kind, scan_inputs, (tuple(paths), self.recursive_var.get()), "正在查找文件…")

    def _scanned(self, files, error):
        self.worker = None
        self._set_running(False)
        if self.cancel_event.is_set():
            self._queue_changed(self._active_kind, "已取消添加文件")
        else:
            self._add_tasks(self._active_kind, files, resolved=True)
            if error:
                messagebox.showerror("导入未完成", error)
        self._active_kind = None
        self.status_var.set(self._status[self.active_kind])

    def _remove_selected(self, kind):
        if self.running:
            return
        tree, tasks = self._tree_for(kind), self._tasks_for(kind)
        for iid in tree.selection():
            tree.delete(iid)
            tasks.pop(iid, None)
        self._queue_changed(kind)

    def _clear_finished(self, kind):
        if self.running:
            return
        tasks, tree = self._tasks_for(kind), self._tree_for(kind)
        for iid, task in list(tasks.items()):
            if task.status in {"completed", "skipped"}:
                tree.delete(iid)
                del tasks[iid]
        self._queue_changed(kind)

    def _requeue(self, kind):
        if self.running:
            return
        for iid in self._tree_for(kind).selection():
            self._set_task(kind, iid, status="waiting", progress="—", error="", result_path=None, page_count=None)
        self._queue_changed(kind)

    def _retry_failed(self, kind):
        self._start(kind, retry=True)

    def _resume_changed(self, kind):
        if self.resume_vars[kind].get():
            note = "本机记录源路径和设置，未完成页暂存在输出位置" if kind == "conversion" else "本机记录路径和设置，按文件续跑"
            self.status_var.set(note)
        else:
            self.status_var.set("本批不记录断点，已有记录可在“续跑记录”中清除")

    def _update_recovery(self):
        records = {}
        for kind in self.resume_vars:
            saved = load_recovery(kind)
            if saved:
                records[kind] = saved
        count = sum(len(r.items) for r in records.values())
        self.recovery_button.configure(text=f"  续跑记录 ({count})" if count else "  续跑记录")
        return records

    def _prepare_recovery(self, request):
        saved = load_recovery(request.kind)
        if saved and not recovery_compatible(saved, request):
            messagebox.showwarning("存在其他设置的断点",
                                   "本次设置与未完成批次不同。可在“续跑记录”中载入或清除旧记录，"
                                   "也可取消勾选“保留断点”后单独处理本批。")
            return False
        return True

    def _manage_recovery(self):
        if not self.running:
            request = show_recovery(self, self._update_recovery())
            if request:
                self._restore_request(request)
            self._update_recovery()

    def _restore_request(self, request):
        kind = request.kind
        self.notebook.select(0 if kind == "conversion" else 1)
        self.resume_vars[kind].set(True)
        self.output_rows[kind][0].set(request.output is not None)
        if kind == "conversion":
            options = request.options
            self._apply_image_settings(options, PRESET_KEYS[options.preset])
            self.page_mode_var.set(PAGE_MODE_LABELS[options.page_selection.mode])
            self._clear_page_placeholder()
            self.page_expression_var.set(options.page_selection.expression)
            self.conflict_var.set(CONFLICT_LABELS[options.conflict_policy])
            self.backend_var.set(ENGINE_LABELS[request.backend])
            if request.output:
                self.conversion_output_var.set(str(request.output))
        else:
            choices = request.media_filter
            self.media_images_var.set(choices.images)
            self.media_audio_var.set(choices.audio)
            self.media_video_var.set(choices.video)
            self.media_other_var.set(choices.other)
            self.media_overwrite_var.set(request.overwrite)
            self.sheet_var.set(request.contact_sheet)
            if request.output:
                self.media_output_var.set(str(request.output))
        self._sync_controls()
        tree = self._tree_for(kind)
        tree.delete(*tree.get_children())
        self._tasks_for(kind).clear()
        self._add_tasks(kind, (i.source for i in request.items), resolved=True)
        self._queue_changed(kind, "已载入续跑记录，请确认设置后开始")

    def _selected(self, kind):
        selection = self._tree_for(kind).selection()
        return self._tasks_for(kind).get(selection[0]) if len(selection) == 1 else None

    def _activate(self, kind):
        task = self._selected(kind)
        if not task:
            return
        if task.result_path:
            self._open_selected_output(kind)
        elif kind == "conversion" and task.source.suffix.lower() == ".pdf" and not self.running:
            self._preview()
        else:
            self._details(kind, task.iid)

    def _details(self, kind, iid):
        task = self._tasks_for(kind)[iid]
        messagebox.showinfo(STATUS_LABELS[task.status], f"{task.source}\n\n{task.error or task.result_path or ''}")

    def _preview(self):
        task = self._selected("conversion")
        if not self.running and task and task.source.suffix.lower() == ".pdf":
            try:
                options = self._render_options()
            except ValueError as exc:
                messagebox.showerror("设置错误", str(exc))
                return
            show_preview(self, task.source, options)

    def _open_selected_output(self, kind):
        task = self._selected(kind)
        if task and task.result_path:
            self._open_directory(task.result_path)

    def _open_sheet(self):
        from .contact_sheet import CONTACT_SHEET_NAME
        task = self._selected("media")
        if not task or not task.result_path:
            return
        sheet = task.result_path / CONTACT_SHEET_NAME
        try:
            if not sheet.is_file() or sheet.is_symlink():
                raise FileNotFoundError("找不到索引，请勾选“同时生成缩略图索引”后重新提取。")
            os.startfile(sheet)
        except OSError as exc:
            messagebox.showerror("无法打开素材索引", str(exc))

    @staticmethod
    def _open_directory(target):
        if not target.is_dir():
            messagebox.showerror("目录不存在", f"文件夹已被移动或删除\n{target}")
            return
        try:
            os.startfile(target)
        except OSError as exc:
            messagebox.showerror("无法打开", str(exc))

    def _reset(self, kind):
        self.resume_vars[kind].set(False)
        if kind == "conversion":
            self._apply_preset(key="print")
            self.preset_var.set(PRESET_KEYS["custom"])
            self.page_mode_var.set(PAGE_MODE_LABELS["all"])
            self._clear_page_placeholder()
            self.page_expression_var.set("")
            self.conflict_var.set(CONFLICT_LABELS["new"])
            self.backend_var.set(ENGINE_LABELS["auto"])
            self.advanced_visible_var.set(False)
            self.custom_output_var.set(False)
        else:
            self.sheet_var.set(False)
            self.media_images_var.set(True)
            self.media_audio_var.set(True)
            self.media_video_var.set(True)
            self.media_other_var.set(False)
            self.media_overwrite_var.set(False)
            self.media_custom_output_var.set(False)
        self._sync_controls()

    def _mark_custom(self, *_args):
        if self.preset_var.get() != PRESET_KEYS["custom"]:
            self.preset_var.set(PRESET_KEYS["custom"])

    def _profile_name(self):
        label = self.preset_var.get()
        return label.removeprefix(PROFILE_PREFIX) if label.startswith(PROFILE_PREFIX) else ""

    def _set_profiles(self, profiles):
        self.profiles = profiles
        labels = tuple(PRESET_LABELS) + tuple(PROFILE_PREFIX + name for name in profiles)
        self.preset_combo.configure(values=labels)
        if self.preset_var.get() not in labels:
            self._mark_custom()

    def _select_profile(self, name):
        self._apply_image_settings(self.profiles[name], PROFILE_PREFIX + name)

    def _apply_image_settings(self, preset, label):
        self.sizing_mode_var.set(SIZE_MODE_LABELS[preset.sizing_mode])
        self.dpi_var.set(preset.dpi)
        self.target_pixels_var.set(preset.target_pixels)
        self.format_var.set(preset.output_format)
        self.quality_var.set(preset.jpeg_quality)
        self.naming_var.set(NAMING_LABELS[getattr(preset, "naming", "default")])
        self.tiled_var.set(getattr(preset, "tiled", False))
        self._sync_quality_controls()
        self.preset_var.set(label)

    def _apply_preset(self, _event=None, key=None):
        if not key and self._profile_name():
            self._select_profile(self._profile_name())
            return
        key = key or PRESET_LABELS[self.preset_var.get()]
        if key != "custom":
            preset = RENDER_PRESETS[key]
            self._apply_image_settings(preset, preset.label)

    def _sync_size_controls(self, _event=None):
        self.pixel_spin.configure(to=120000 if self.tiled_var.get() else 30000)
        dpi = self.sizing_mode_var.get() == SIZE_MODE_LABELS["dpi"]
        active, hidden = (self.dpi_combo, self.pixel_spin) if dpi else (self.pixel_spin, self.dpi_combo)
        hidden.pack_forget()
        active.pack(side="left", fill="x", expand=True)

    def _sync_page_controls(self, _event=None):
        if self.page_mode_var.get() == PAGE_MODE_LABELS["custom"]:
            self.page_expression_entry.pack(fill="x", pady=(self.theme.px(8), 0))
            self._restore_page_placeholder()
        else:
            self.page_expression_entry.pack_forget()

    def _clear_page_placeholder(self, _event=None) -> None:
        if self._page_placeholder_active:
            self.page_expression_var.set("")
            self._page_placeholder_active = False
            self.page_expression_entry.configure(style="TEntry")

    def _restore_page_placeholder(self, _event=None) -> None:
        if not self.page_expression_var.get().strip():
            self.page_expression_var.set(self.page_expression_placeholder)
            self._page_placeholder_active = True
            self.page_expression_entry.configure(style="Placeholder.TEntry")

    def _sync_quality_controls(self, _event=None):
        if self.format_var.get() == "jpeg":
            if self.tiled_var.get():
                self.tiled_var.set(False)
            self.tiled_check.state(["disabled"])
            self.quality_row.pack(fill="x", before=self.size_row, pady=(self.theme.px(11), 0))
        else:
            self.quality_row.pack_forget()
            self.tiled_check.state(["!disabled"])
        self._sync_size_controls()

    def _sync_output_controls(self):
        for var, note, destination in self.output_rows.values():
            if var.get():
                note.grid_remove()
                destination.grid()
            else:
                destination.grid_remove()
                note.grid()

    def _sync_controls(self):
        self._sync_page_controls()
        self._sync_quality_controls()
        self._sync_output_controls()
        self._show_advanced()

    def _toggle_advanced(self):
        self.advanced_visible_var.set(not self.advanced_visible_var.get())
        self._show_advanced()
        if self.advanced_visible_var.get():
            self.advanced_frame.update_idletasks()
            self.advanced_frame.master.master.yview_moveto(1)

    def _show_advanced(self):
        visible = self.advanced_visible_var.get()
        self.advanced_button.configure(text="Office 高级设置   ", image=self.theme.icon("up" if visible else "down", size=12))
        if visible:
            detected = [name for name, found in (("Word", office_available("word")),
                        ("PowerPoint", office_available("powerpoint")), ("LibreOffice", find_libreoffice())) if found]
            self.engine_status.configure(text="已检测到 " + "、".join(detected) if detected else "未检测到 Office 或 LibreOffice")
            self.advanced_frame.pack(fill="x", pady=(self.theme.px(8), 0))
        else:
            self.advanced_frame.pack_forget()

    @staticmethod
    def _choose_output(variable: tk.StringVar) -> None:
        selected = filedialog.askdirectory()
        if selected:
            variable.set(selected)

    def _numbers(self, strict):
        def parse(var, label, low, high, fallback, active):
            value = var.get().strip()
            if value.isdecimal() and len(value) <= 8 and low <= int(value) <= high:
                return int(value)
            if strict and active:
                raise ValueError(f"{label}请输入 {low} 到 {high} 之间的整数")
            return fallback

        dpi = self.sizing_mode_var.get() == SIZE_MODE_LABELS["dpi"]
        limit = 120000 if self.tiled_var.get() else 30000
        return (
            parse(self.dpi_var, "DPI", 72, 600, self.settings.dpi, dpi),
            parse(self.target_pixels_var, "目标像素", 100, limit, min(limit, self.settings.target_pixels), not dpi),
            parse(self.quality_var, "JPEG 质量", 1, 100, self.settings.jpeg_quality, self.format_var.get() == "jpeg"),
        )

    def _render_options(self):
        dpi, pixels, quality = self._numbers(strict=True)
        return RenderOptions(
            dpi=dpi, target_pixels=pixels, jpeg_quality=quality,
            output_format=self.format_var.get(),
            sizing_mode=SIZE_MODE_KEYS[self.sizing_mode_var.get()],
            page_selection=PageSelection(
                PAGE_MODE_KEYS[self.page_mode_var.get()],
                "" if self._page_placeholder_active else self.page_expression_var.get(),
            ),
            conflict_policy=CONFLICT_KEYS[self.conflict_var.get()],
            preset=PRESET_LABELS.get(self.preset_var.get(), "custom"),
            naming=NAMING_KEYS[self.naming_var.get()],
            tiled=self.tiled_var.get(),
        )

    def _request(self, kind, retry):
        accepted = {"failed"} if retry else {"waiting", "cancelled"}
        items = tuple(JobItem(t.iid, t.source) for t in self._tasks_for(kind).values() if t.status in accepted)
        if not items:
            return None
        media = kind == "media"
        output = None
        if self.output_rows[kind][0].get():
            path = (self.media_output_var if media else self.conversion_output_var).get().strip()
            if not path:
                raise ValueError("请选择输出文件夹，或取消勾选“指定统一输出目录”")
            output = Path(path).expanduser()
            if not output.is_absolute():
                raise ValueError("请选择完整的输出文件夹路径")
        if media:
            choices = MediaFilter(self.media_images_var.get(), self.media_audio_var.get(),
                                  self.media_video_var.get(), self.media_other_var.get())
            if not any((choices.images, choices.audio, choices.video, choices.other)):
                raise ValueError("请至少选择一种媒体类型")
            return JobRequest(kind, items, output, overwrite=self.media_overwrite_var.get(), media_filter=choices,
                              contact_sheet=self.sheet_var.get(), resume=self.resume_vars[kind].get())
        options = self._render_options()
        if options.page_selection.mode == "custom":
            options.page_selection.ranges()
        return JobRequest(kind, items, output, options, ENGINE_KEYS[self.backend_var.get()],
                          resume=self.resume_vars[kind].get())

    def _start(self, kind, retry=False, preview_plan=False):
        if self.running or self._closing or self.grab_current():
            return
        try:
            request = self._request(kind, retry)
        except (ValueError, RuntimeError, OSError) as exc:
            messagebox.showerror("设置错误", str(exc))
            return
        if request is None:
            return
        if preview_plan:
            self._launch(kind, plan_worker, (request,), "正在生成输出计划…")
            return
        self._execute(request)

    def _planned(self, request, rows, error):
        self.worker = None
        self._set_running(False)
        self._active_kind = None
        self.status_var.set(self._status[self.active_kind])
        if self._closing or self.cancel_event.is_set():
            return
        if error:
            messagebox.showerror("无法生成计划", error)
        elif rows and show_plan(self, request, rows):
            self._execute(request, rows)

    def _execute(self, request, plan=()):
        kind = request.kind
        if request.resume and not self._prepare_recovery(request):
            return
        self._save_settings()
        self._run_log_path = None
        try:
            logs_dir().mkdir(parents=True, exist_ok=True)
            self._run_log_path = logs_dir() / f"pdf2pic-{datetime.now():%Y%m%d-%H%M%S-%f}.log"
        except OSError as exc:
            self._append_log(f"无法保存到日志目录，本次仅在窗口内显示（{exc}）")
        self._append_log(f"{'媒体提取' if kind == 'media' else '文档转换'} · 共 {len(request.items)} 个文件")
        target = partial(run_batch, plan=plan) if plan else run_batch
        self._launch(kind, target, (request,), "正在检查文件…")

    def _launch(self, kind, target, args, status):
        self._active_kind = kind
        self.cancel_event.clear()
        self.progress_var.set(0)
        self.status_var.set(status)
        self.worker = threading.Thread(target=target, args=(*args, self.events, self.cancel_event))
        self._set_running(True)
        try:
            self.worker.start()
        except RuntimeError as exc:
            self.worker = None
            self._set_running(False)
            self._active_kind = None
            self.status_var.set("任务未启动")
            messagebox.showerror("无法启动后台任务", str(exc))

    def _set_running(self, running):
        def lock(parent):
            for child in parent.winfo_children():
                if isinstance(child, ttk.Frame):
                    lock(child)
                elif not isinstance(child, ttk.Label):
                    child.state(["disabled" if running else "!disabled"])

        lock(self.sidebars[self._active_kind])
        if running:
            self.cancel_button.state(["!disabled"])
            self.cancel_button.pack(side="left", padx=self.theme.px(10))
            self.progress.pack(side="left", padx=self.theme.px(6))
        else:
            self.cancel_button.pack_forget()
            self.progress.pack_forget()
            if self._active_kind == "conversion":
                self._sync_quality_controls()
        self._refresh()

    def _cancel(self):
        if self.running:
            self.cancel_event.set()
            self.cancel_button.state(["disabled"])
            self.status_var.set("正在取消，等待当前操作结束…")

    def _toggle_log(self):
        if self._log_visible:
            self.log_container.pack_forget()
        else:
            self.log_container.pack(side="bottom", fill="x", after=self.activity)
        self._log_visible = not self._log_visible
        self.log_toggle_button.configure(text="  收起日志" if self._log_visible else "  运行日志")

    def _show_log(self) -> None:
        if not self._log_visible:
            self._toggle_log()

    def _append_log(self, message: str) -> None:
        timestamped = f"[{datetime.now():%H:%M:%S}] {message}"
        self.log.configure(state="normal")
        self.log.insert("end", timestamped + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
        if self._run_log_path:
            try:
                with self._run_log_path.open("a", encoding="utf-8") as stream:
                    stream.write(timestamped + "\n")
            except OSError:
                pass

    def _drain_events(self):
        try:
            # Leave room for pointer and keyboard events during long batches.
            for _ in range(120):
                kind, payload = self.events.get_nowait()
                if kind in {"log", "warning"}:
                    self._append_log(payload)
                    if kind == "warning":
                        self._show_log()
                elif kind == "status" and not self.cancel_event.is_set():
                    self.status_var.set(payload)
                elif kind == "confirm":
                    payload.answer(not self.cancel_event.is_set() and
                                   messagebox.askyesno(payload.title, payload.message, parent=self))
                elif kind == "task":
                    task_kind, iid, changes = payload
                    self._set_task(task_kind, iid, **changes)
                    if changes.get("status") == "failed":
                        self._show_log()
                elif kind == "page":
                    task_kind, iid, current, total, file_index, file_total = payload
                    self._set_task(task_kind, iid, progress=f"{current}/{total}")
                    self.progress_var.set(((file_index - 1) + current / total) / file_total * 100)
                    if not self.cancel_event.is_set():
                        unit = "页" if task_kind == "conversion" else "个素材"
                        self.status_var.set(f"文件 {file_index}/{file_total}   ·   {current}/{total} {unit}")
                elif kind == "overall":
                    self.progress_var.set(payload)
                elif kind in {"scan_done", "plan_done", "done"}:
                    if kind == "scan_done":
                        self._scanned(*payload)
                    elif kind == "plan_done":
                        self._planned(*payload)
                    else:
                        self._finish(*payload)
                    if self._closing:
                        self.destroy()
                        return
        except queue.Empty:
            pass
        self._poll = self.after(60 if self.events.empty() else 5, self._drain_events)

    def _finish(self, succeeded, failed, skipped, cancelled):
        self.worker = None
        self._set_running(False)
        self._update_recovery()
        if not cancelled:
            self.progress_var.set(100)
        label = "已取消" if cancelled else "已完成"
        summary = f"{label}   ·   成功 {succeeded}   失败 {failed}   跳过 {skipped}"
        self._status[self._active_kind] = summary
        self.status_var.set(self._status[self.active_kind])
        if failed:
            self._show_log()
        self._active_kind = None

    def _save_settings(self) -> None:
        try:
            dpi, pixels, quality = self._numbers(strict=False)
            settings = AppSettings(
                preset=PRESET_LABELS.get(self.preset_var.get(), "custom"),
                sizing_mode=SIZE_MODE_KEYS.get(self.sizing_mode_var.get(), "dpi"),
                dpi=dpi,
                target_pixels=pixels,
                output_format=self.format_var.get(),
                jpeg_quality=quality,
                page_mode=PAGE_MODE_KEYS.get(self.page_mode_var.get(), "all"),
                page_expression=(
                    ""
                    if self._page_placeholder_active
                    else self.page_expression_var.get()
                ),
                conflict_policy=CONFLICT_KEYS.get(self.conflict_var.get(), "new"),
                backend=ENGINE_KEYS[self.backend_var.get()],
                custom_output=self.custom_output_var.get(),
                conversion_output=self.conversion_output_var.get(),
                media_custom_output=self.media_custom_output_var.get(),
                media_output=self.media_output_var.get(),
                media_images=self.media_images_var.get(),
                media_audio=self.media_audio_var.get(),
                media_video=self.media_video_var.get(),
                media_other=self.media_other_var.get(),
                media_overwrite=self.media_overwrite_var.get(),
                advanced_visible=self.advanced_visible_var.get(),
                naming=NAMING_KEYS[self.naming_var.get()],
                profile=self._profile_name(),
                tiled=self.tiled_var.get(),
                contact_sheet=self.sheet_var.get(),
            )
            save_settings(settings)
        except (OSError, tk.TclError):
            pass

    def _on_close(self):
        if self._closing:
            return
        if self.running:
            if not messagebox.askyesno("任务仍在运行", "取消任务并退出？程序会等到当前操作安全结束再关闭。"):
                return
            if self.running:
                self._closing = True
                self._cancel()
                return
        self._save_settings()
        self.destroy()

    def destroy(self):
        if getattr(self, "_poll", None):
            self.after_cancel(self._poll)
        super().destroy()

    def _show_about(self) -> None:
        window = tk.Toplevel(self)
        window.title(f"关于 {APP_METADATA.app_name}")
        window.resizable(False, False)
        window.transient(self)
        frame = ttk.Frame(window, padding=24, style="App.TFrame")
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=APP_METADATA.app_name, style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            frame,
            text=f"版本 {APP_METADATA.version} · {APP_METADATA.license_name} 开源软件",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 16))
        ttk.Label(frame, text="离线批量文档出图与 PPTX 原始媒体整理工具。").pack(anchor="w")
        if APP_METADATA.author_name:
            ttk.Label(frame, text=f"作者：{APP_METADATA.author_name}").pack(anchor="w", pady=(12, 0))
        links = ttk.Frame(frame, style="App.TFrame")
        links.pack(fill="x", pady=(18, 0))
        if APP_METADATA.is_safe_url(APP_METADATA.author_url):
            ttk.Button(links, text="作者主页", command=lambda: self._open_url(APP_METADATA.author_url)).pack(side="left", padx=(8, 0))
        if APP_METADATA.is_safe_url(APP_METADATA.github_profile_url):
            ttk.Button(
                links,
                text="GitHub 主页",
                command=lambda: self._open_url(APP_METADATA.github_profile_url),
            ).pack(side="left", padx=(8, 0))
        if APP_METADATA.is_safe_url(APP_METADATA.repository_url):
            ttk.Button(links, text="GitHub 项目", command=lambda: self._open_url(APP_METADATA.repository_url)).pack(side="left", padx=(8, 0))
        ttk.Button(links, text="第三方许可", command=lambda: self._open_local_file("THIRD_PARTY_NOTICES.md")).pack(side="left", padx=(8, 0))
        ttk.Button(frame, text="关闭", command=window.destroy).pack(anchor="e", pady=(20, 0))

    def _open_url(self, url: str) -> None:
        if not APP_METADATA.is_safe_url(url):
            messagebox.showerror("链接无效", "只允许打开有效的 HTTPS 链接")
            return
        if not webbrowser.open(url):
            messagebox.showerror("无法打开链接", url)

    def _open_local_file(self, name: str) -> None:
        candidates = [
            Path(sys.executable).resolve().parent / name,
            Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / name,
            Path(__file__).resolve().parents[1] / name,
        ]
        target = next((path for path in candidates if path.is_file()), None)
        if target is None:
            messagebox.showerror("文件不存在", name)
            return
        try:
            os.startfile(target)  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("无法打开", str(exc))


def main() -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.SetProcessDPIAware()
    PDF2PicApp().mainloop()


if __name__ == "__main__":
    main()
