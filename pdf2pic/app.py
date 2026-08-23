from __future__ import annotations

import os
import queue
import shutil
import sys
import threading
import tkinter as tk
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from tkinterdnd2 import DND_FILES, TkinterDnD

from .core import (
    RENDER_PRESETS,
    CancelledError,
    ConversionError,
    MediaFilter,
    PageSelection,
    RenderOptions,
    SkippedError,
    convert_document,
    discover_documents,
    extract_pptx_media,
    find_libreoffice,
    inspect_pdf,
    office_available,
    validate_output_location,
)
from .metadata import APP_METADATA
from .settings import AppSettings, load_settings, logs_dir, save_settings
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
SIZE_MODE_LABELS = {"dpi": "按 DPI", "width": "指定宽度", "height": "指定高度"}
SIZE_MODE_KEYS = {value: key for key, value in SIZE_MODE_LABELS.items()}
PAGE_MODE_LABELS = {"all": "全部页面", "odd": "奇数页", "even": "偶数页", "custom": "自定义范围"}
PAGE_MODE_KEYS = {value: key for key, value in PAGE_MODE_LABELS.items()}
CONFLICT_LABELS = {"new": "创建新目录", "skip": "跳过已有结果", "overwrite": "覆盖已有结果"}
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
        self.geometry("1060x760")
        self.minsize(820, 560)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.theme = ThemeManager(self)
        self.theme.apply()
        self.settings = load_settings()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.conversion_tasks: dict[str, TaskItem] = {}
        self.media_tasks: dict[str, TaskItem] = {}
        self._task_sequence = 0
        self._run_log_path: Path | None = None
        self._log_visible = False
        self.page_canvases: list[tk.Canvas] = []
        self.page_expression_placeholder = "例如：1-5,8,10-12"
        self._page_placeholder_active = False

        default_output = Path.home() / "Documents" / "PDF2Pic输出"
        self.conversion_output_var = tk.StringVar(value=self.settings.conversion_output or str(default_output / "文档图片"))
        self.media_output_var = tk.StringVar(value=self.settings.media_output or str(default_output / "PPT媒体"))
        self.preset_var = tk.StringVar(value=PRESET_KEYS.get(self.settings.preset, "自定义"))
        self.dpi_var = tk.IntVar(value=self.settings.dpi)
        self.sizing_mode_var = tk.StringVar(value=SIZE_MODE_LABELS.get(self.settings.sizing_mode, "按 DPI"))
        self.target_pixels_var = tk.IntVar(value=self.settings.target_pixels)
        self.format_var = tk.StringVar(value=self.settings.output_format)
        self.quality_var = tk.IntVar(value=self.settings.jpeg_quality)
        self.page_mode_var = tk.StringVar(value=PAGE_MODE_LABELS.get(self.settings.page_mode, "全部页面"))
        self.page_expression_var = tk.StringVar(value=self.settings.page_expression)
        self.conflict_var = tk.StringVar(value=CONFLICT_LABELS.get(self.settings.conflict_policy, "创建新目录"))
        self.backend_var = tk.StringVar(value=self.settings.backend)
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
        self._sync_controls()
        self.after(100, self._drain_events)

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=10, style="App.TFrame")
        root.pack(fill="both", expand=True)

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True)
        conversion_host = ttk.Frame(self.notebook, style="Surface.TFrame")
        media_host = ttk.Frame(self.notebook, style="Surface.TFrame")
        self.notebook.add(conversion_host, text="文档转图片")
        self.notebook.add(media_host, text="PPTX 媒体提取")
        conversion_page = self._create_scrollable_page(conversion_host)
        media_page = self._create_scrollable_page(media_host)

        self._build_conversion_page(conversion_page)
        self._build_media_page(media_page)

        activity = ttk.Frame(root, style="App.TFrame")
        activity.pack(fill="x", pady=(12, 0))
        self.cancel_button = ttk.Button(activity, text="取消当前任务", command=self._cancel, state="disabled")
        self.cancel_button.pack(side="left")
        self.log_toggle_button = ttk.Button(activity, text="显示日志", command=self._toggle_log)
        self.log_toggle_button.pack(side="left", padx=(8, 0))
        ttk.Label(activity, textvariable=self.status_var, style="Muted.TLabel").pack(side="right")
        ttk.Progressbar(root, variable=self.progress_var, maximum=100).pack(fill="x", pady=(8, 0))

        self.log_container = ttk.Frame(root, style="App.TFrame")
        self.log = tk.Text(self.log_container, height=7, state="disabled", wrap="word", relief="flat", padx=10, pady=8)
        self.log.pack(fill="both", expand=True)
        self._apply_text_theme()

        footer = ttk.Frame(root, style="App.TFrame")
        footer.pack(fill="x", pady=(8, 0))
        ttk.Label(footer, text=f"v{APP_METADATA.version} · {APP_METADATA.license_name}", style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="关于", command=self._show_about).pack(side="right")
        if APP_METADATA.author_name and APP_METADATA.is_safe_url(APP_METADATA.author_url):
            author = ttk.Label(footer, text=f"作者：{APP_METADATA.author_name}", style="Link.TLabel", cursor="hand2")
            author.pack(side="right", padx=(0, 12))
            author.bind("<Button-1>", lambda _event: self._open_url(APP_METADATA.author_url))
        else:
            ttk.Label(footer, text="", width=24, style="Muted.TLabel").pack(side="right", padx=(0, 12))

    def _create_scrollable_page(self, host: ttk.Frame) -> ttk.Frame:
        """Keep the two feature pages usable on small or high-DPI displays."""
        canvas = tk.Canvas(
            host,
            highlightthickness=0,
            borderwidth=0,
            background=self.theme.colors["surface"],
        )
        self.page_canvases.append(canvas)
        scrollbar = ttk.Scrollbar(host, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)

        content = ttk.Frame(canvas, padding=12, style="Surface.TFrame")
        window_id = canvas.create_window((0, 0), window=content, anchor="nw")
        scrollbar_visible = False

        def sync_scroll_region(_event=None) -> None:
            nonlocal scrollbar_visible
            canvas.configure(scrollregion=canvas.bbox("all"))
            needs_scrollbar = content.winfo_reqheight() > canvas.winfo_height() + 2
            if needs_scrollbar and not scrollbar_visible:
                scrollbar.pack(side="right", fill="y", before=canvas)
                scrollbar_visible = True
            elif not needs_scrollbar and scrollbar_visible:
                scrollbar.pack_forget()
                canvas.yview_moveto(0)
                scrollbar_visible = False

        def sync_width(event) -> None:
            canvas.itemconfigure(window_id, width=event.width)

        def on_mousewheel(event) -> str | None:
            if canvas.winfo_height() < content.winfo_reqheight():
                canvas.yview_scroll(int(-event.delta / 120), "units")
                return "break"
            return None

        content.bind("<Configure>", sync_scroll_region, add="+")
        canvas.bind("<Configure>", sync_width, add="+")
        canvas.bind("<MouseWheel>", on_mousewheel, add="+")
        content.bind("<MouseWheel>", on_mousewheel, add="+")
        return content

    def _build_conversion_page(self, page: ttk.Frame) -> None:
        ttk.Label(
            page,
            text="把 PDF、Word 或 PowerPoint 文档逐页转换为 PNG/JPEG，文件始终在本机处理。",
            style="SurfaceMuted.TLabel",
        ).pack(anchor="w")

        toolbar = ttk.Frame(page, style="Surface.TFrame")
        toolbar.pack(fill="x", pady=(12, 8))
        ttk.Button(toolbar, text="添加文件", command=self._add_conversion_files).pack(side="left")
        ttk.Button(toolbar, text="添加文件夹", command=self._add_conversion_folder).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="移除选中", command=lambda: self._remove_selected("conversion")).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="清除已完成", command=lambda: self._clear_finished("conversion")).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="重试失败", command=lambda: self._retry_failed("conversion")).pack(side="right")
        ttk.Button(toolbar, text="打开输出", command=lambda: self._open_selected_output("conversion")).pack(side="right", padx=(0, 8))

        table_frame = ttk.Frame(page, style="Surface.TFrame")
        table_frame.pack(fill="both", expand=True)
        self.conversion_tree = self._create_task_tree(table_frame)
        self.conversion_hint = ttk.Label(
            self.conversion_tree,
            text="将文件或文件夹拖到这里\n支持 PDF、DOC、DOCX、PPT、PPTX",
            style="SurfaceMuted.TLabel",
            anchor="center",
            justify="center",
        )
        self.conversion_hint.place(relx=0.5, rely=0.5, anchor="center")
        self._enable_drop(self.conversion_tree, self._drop_conversion)
        self._enable_drop(self.conversion_hint, self._drop_conversion)

        settings_row = ttk.Frame(page, style="Surface.TFrame")
        settings_row.pack(fill="x", pady=(12, 0))
        common = ttk.LabelFrame(settings_row, text="常用设置", padding=12, style="Card.TLabelframe")
        common.pack(side="left", fill="both", expand=True)
        output = ttk.LabelFrame(settings_row, text="输出位置", padding=12, style="Card.TLabelframe")
        output.pack(side="left", fill="both", expand=True, padx=(12, 0))

        ttk.Label(common, text="预设", style="Surface.TLabel").grid(row=0, column=0, sticky="w")
        preset_combo = ttk.Combobox(common, textvariable=self.preset_var, values=tuple(PRESET_LABELS), state="readonly", width=13)
        preset_combo.grid(row=0, column=1, sticky="ew", padx=(8, 16))
        preset_combo.bind("<<ComboboxSelected>>", self._apply_preset)

        ttk.Label(common, text="页面", style="Surface.TLabel").grid(row=0, column=2, sticky="w")
        page_combo = ttk.Combobox(common, textvariable=self.page_mode_var, values=tuple(PAGE_MODE_KEYS), state="readonly", width=12)
        page_combo.grid(row=0, column=3, sticky="ew", padx=(8, 0))
        page_combo.bind("<<ComboboxSelected>>", self._sync_page_controls)
        self.page_expression_entry = ttk.Entry(common, textvariable=self.page_expression_var)
        self.page_expression_entry.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        self.page_expression_entry.bind("<FocusIn>", self._clear_page_placeholder)
        self.page_expression_entry.bind("<FocusOut>", self._restore_page_placeholder)

        ttk.Label(common, text="尺寸", style="Surface.TLabel").grid(row=2, column=0, sticky="w", pady=(10, 0))
        size_combo = ttk.Combobox(common, textvariable=self.sizing_mode_var, values=tuple(SIZE_MODE_KEYS), state="readonly", width=13)
        size_combo.grid(row=2, column=1, sticky="ew", padx=(8, 16), pady=(10, 0))
        size_combo.bind("<<ComboboxSelected>>", self._customize_size)
        self.size_value_label = ttk.Label(common, text="DPI", style="Surface.TLabel")
        self.size_value_label.grid(row=2, column=2, sticky="w", pady=(10, 0))
        self.dpi_combo = ttk.Combobox(common, textvariable=self.dpi_var, values=(150, 200, 300, 600), state="readonly", width=10)
        self.dpi_combo.grid(row=2, column=3, sticky="ew", padx=(8, 0), pady=(10, 0))
        self.pixel_spin = ttk.Spinbox(common, from_=100, to=30000, textvariable=self.target_pixels_var, width=10)

        ttk.Label(common, text="格式", style="Surface.TLabel").grid(row=3, column=0, sticky="w", pady=(10, 0))
        format_combo = ttk.Combobox(common, textvariable=self.format_var, values=("png", "jpeg"), state="readonly", width=13)
        format_combo.grid(row=3, column=1, sticky="ew", padx=(8, 16), pady=(10, 0))
        format_combo.bind("<<ComboboxSelected>>", self._sync_quality_controls)
        self.quality_label = ttk.Label(common, text="JPEG 质量", style="Surface.TLabel")
        self.quality_label.grid(row=3, column=2, sticky="w", pady=(10, 0))
        self.quality_spin = ttk.Spinbox(common, from_=1, to=100, textvariable=self.quality_var, width=10)
        self.quality_spin.grid(row=3, column=3, sticky="ew", padx=(8, 0), pady=(10, 0))
        common.columnconfigure(1, weight=1)
        common.columnconfigure(3, weight=1)

        ttk.Checkbutton(
            output,
            text="使用统一的自定义输出目录",
            variable=self.custom_output_var,
            command=self._sync_output_controls,
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        self.output_entry = ttk.Entry(output, textvariable=self.conversion_output_var)
        self.output_entry.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.output_button = ttk.Button(output, text="浏览", command=lambda: self._choose_output(self.conversion_output_var))
        self.output_button.grid(row=1, column=1, padx=(8, 0), pady=(10, 0))
        ttk.Label(
            output,
            text="未勾选时，在每个源文档旁创建同名文件夹。",
            style="SurfaceMuted.TLabel",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(output, text="已有结果", style="Surface.TLabel").grid(row=3, column=0, sticky="w", pady=(12, 0))
        ttk.Combobox(
            output,
            textvariable=self.conflict_var,
            values=tuple(CONFLICT_KEYS),
            state="readonly",
            width=16,
        ).grid(row=3, column=1, sticky="e", pady=(12, 0))
        output.columnconfigure(0, weight=1)

        advanced_bar = ttk.Frame(page, style="Surface.TFrame")
        advanced_bar.pack(fill="x", pady=(10, 0))
        self.advanced_button = ttk.Button(advanced_bar, text="高级设置", command=self._toggle_advanced)
        self.advanced_button.pack(side="left")
        self.advanced_frame = ttk.Frame(advanced_bar, style="Surface.TFrame")
        ttk.Label(self.advanced_frame, text="Office 转换引擎", style="Surface.TLabel").pack(side="left")
        ttk.Combobox(
            self.advanced_frame,
            textvariable=self.backend_var,
            values=("auto", "office", "libreoffice"),
            state="readonly",
            width=12,
        ).pack(side="left", padx=(8, 12))
        word_state = "可用" if office_available("word") else "未检测到"
        ppt_state = "可用" if office_available("powerpoint") else "未检测到"
        lo_state = "可用" if find_libreoffice() else "未检测到"
        ttk.Label(
            self.advanced_frame,
            text=f"Word {word_state} · PowerPoint {ppt_state} · LibreOffice {lo_state}",
            style="SurfaceMuted.TLabel",
        ).pack(side="left")

        self.convert_button = ttk.Button(page, text="开始转换", style="Primary.TButton", command=self._start_conversion)
        self.convert_button.pack(anchor="e", pady=(12, 0))

    def _build_media_page(self, page: ttk.Frame) -> None:
        ttk.Label(
            page,
            text="提取 PPTX 中的原始图片、音频和视频，并生成页码映射与重复素材清单。",
            style="SurfaceMuted.TLabel",
        ).pack(anchor="w")
        toolbar = ttk.Frame(page, style="Surface.TFrame")
        toolbar.pack(fill="x", pady=(12, 8))
        ttk.Button(toolbar, text="添加 PPTX", command=self._add_media_files).pack(side="left")
        ttk.Button(toolbar, text="添加文件夹", command=self._add_media_folder).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="移除选中", command=lambda: self._remove_selected("media")).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="清除已完成", command=lambda: self._clear_finished("media")).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="重试失败", command=lambda: self._retry_failed("media")).pack(side="right")
        ttk.Button(toolbar, text="打开输出", command=lambda: self._open_selected_output("media")).pack(side="right", padx=(0, 8))

        table_frame = ttk.Frame(page, style="Surface.TFrame")
        table_frame.pack(fill="both", expand=True)
        self.media_tree = self._create_task_tree(table_frame)
        self.media_hint = ttk.Label(
            self.media_tree,
            text="将 PPTX 文件或文件夹拖到这里\n所有素材都在本机提取",
            style="SurfaceMuted.TLabel",
            anchor="center",
            justify="center",
        )
        self.media_hint.place(relx=0.5, rely=0.5, anchor="center")
        self._enable_drop(self.media_tree, self._drop_media)
        self._enable_drop(self.media_hint, self._drop_media)

        options = ttk.LabelFrame(page, text="提取设置", padding=12, style="Card.TLabelframe")
        options.pack(fill="x", pady=(12, 0))
        ttk.Label(options, text="提取类型", style="Surface.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(options, text="图片", variable=self.media_images_var).grid(row=0, column=1, padx=(12, 0))
        ttk.Checkbutton(options, text="音频", variable=self.media_audio_var).grid(row=0, column=2, padx=(12, 0))
        ttk.Checkbutton(options, text="视频", variable=self.media_video_var).grid(row=0, column=3, padx=(12, 0))
        ttk.Checkbutton(options, text="其他", variable=self.media_other_var).grid(row=0, column=4, padx=(12, 0))
        ttk.Checkbutton(options, text="覆盖同名提取结果", variable=self.media_overwrite_var).grid(row=0, column=5, padx=(20, 0))

        ttk.Checkbutton(
            options,
            text="使用统一的自定义输出目录",
            variable=self.media_custom_output_var,
            command=self._sync_media_output_controls,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(12, 0))
        self.media_output_entry = ttk.Entry(options, textvariable=self.media_output_var)
        self.media_output_entry.grid(row=1, column=2, columnspan=3, sticky="ew", padx=(12, 8), pady=(12, 0))
        self.media_output_button = ttk.Button(options, text="浏览", command=lambda: self._choose_output(self.media_output_var))
        self.media_output_button.grid(row=1, column=5, sticky="e", pady=(12, 0))
        ttk.Label(
            options,
            text="未勾选时，在每个 PPTX 旁创建“文件名_原始媒体”文件夹。",
            style="SurfaceMuted.TLabel",
        ).grid(row=2, column=0, columnspan=6, sticky="w", pady=(8, 0))
        options.columnconfigure(2, weight=1)

        self.extract_button = ttk.Button(page, text="开始提取", style="Primary.TButton", command=self._start_extraction)
        self.extract_button.pack(anchor="e", pady=(12, 0))

    def _create_task_tree(self, parent: ttk.Frame) -> ttk.Treeview:
        columns = ("name", "type", "count", "status", "progress", "result")
        tree = ttk.Treeview(parent, columns=columns, show="headings", selectmode="extended", height=6)
        headings = {
            "name": "文件",
            "type": "格式",
            "count": "页数/数量",
            "status": "状态",
            "progress": "进度",
            "result": "结果",
        }
        widths = {"name": 230, "type": 65, "count": 80, "status": 80, "progress": 90, "result": 300}
        for column in columns:
            tree.heading(column, text=headings[column])
            tree.column(column, width=widths[column], minwidth=55, stretch=column in {"name", "result"})
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._configure_tree_tags(tree)
        return tree

    def _configure_tree_tags(self, tree: ttk.Treeview) -> None:
        colors = self.theme.colors
        tree.tag_configure("completed", foreground=colors["success"])
        tree.tag_configure("failed", foreground=colors["danger"])
        tree.tag_configure("processing", foreground=colors["accent"])
        tree.tag_configure("skipped", foreground=colors["muted"])
        tree.tag_configure("cancelled", foreground=colors["muted"])

    def _tasks_for(self, kind: str) -> dict[str, TaskItem]:
        return self.conversion_tasks if kind == "conversion" else self.media_tasks

    def _tree_for(self, kind: str) -> ttk.Treeview:
        return self.conversion_tree if kind == "conversion" else self.media_tree

    def _add_tasks(self, kind: str, paths) -> None:
        tasks = self._tasks_for(kind)
        tree = self._tree_for(kind)
        existing = {task.source.resolve() for task in tasks.values()}
        for path in paths:
            resolved = Path(path).resolve()
            if resolved in existing:
                continue
            self._task_sequence += 1
            iid = f"{kind}-{self._task_sequence}"
            task = TaskItem(iid=iid, source=resolved)
            tasks[iid] = task
            tree.insert("", "end", iid=iid, values=self._task_values(task), tags=(task.status,))
            existing.add(resolved)
        self._update_empty_hints()

    @staticmethod
    def _task_values(task: TaskItem) -> tuple[str, str, str, str, str, str]:
        result = task.error or (str(task.result_path) if task.result_path else "")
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

    def _add_conversion_files(self) -> None:
        selected = filedialog.askopenfilenames(
            filetypes=[("支持的文档", "*.pdf *.doc *.docx *.ppt *.pptx"), ("所有文件", "*.*")]
        )
        self._add_tasks("conversion", (Path(item) for item in selected))

    def _add_conversion_folder(self) -> None:
        selected = filedialog.askdirectory()
        if selected:
            self._add_tasks("conversion", discover_documents(Path(selected)))

    def _add_media_files(self) -> None:
        selected = filedialog.askopenfilenames(filetypes=[("PowerPoint 演示文稿", "*.pptx")])
        self._add_tasks("media", (Path(item) for item in selected))

    def _add_media_folder(self) -> None:
        selected = filedialog.askdirectory()
        if selected:
            self._add_tasks(
                "media",
                (path for path in discover_documents(Path(selected)) if path.suffix.lower() == ".pptx"),
            )

    @staticmethod
    def _enable_drop(widget, callback) -> None:
        widget.drop_target_register(DND_FILES)
        widget.dnd_bind("<<Drop>>", callback)

    def _dropped_paths(self, event) -> list[Path]:
        return [Path(item) for item in self.tk.splitlist(event.data)]

    def _drop_conversion(self, event) -> str:
        files: list[Path] = []
        for path in self._dropped_paths(event):
            if path.is_dir():
                files.extend(discover_documents(path))
            elif path.suffix.lower() in {".pdf", ".doc", ".docx", ".ppt", ".pptx"}:
                files.append(path)
        self._add_tasks("conversion", files)
        return getattr(event, "action", "copy")

    def _drop_media(self, event) -> str:
        files: list[Path] = []
        for path in self._dropped_paths(event):
            if path.is_dir():
                files.extend(item for item in discover_documents(path) if item.suffix.lower() == ".pptx")
            elif path.suffix.lower() == ".pptx":
                files.append(path)
        self._add_tasks("media", files)
        return getattr(event, "action", "copy")

    def _update_empty_hints(self) -> None:
        if self.conversion_tasks:
            self.conversion_hint.place_forget()
        else:
            self.conversion_hint.place(relx=0.5, rely=0.5, anchor="center")
        if self.media_tasks:
            self.media_hint.place_forget()
        else:
            self.media_hint.place(relx=0.5, rely=0.5, anchor="center")

    def _remove_selected(self, kind: str) -> None:
        if self.worker and self.worker.is_alive():
            return
        tree = self._tree_for(kind)
        tasks = self._tasks_for(kind)
        for iid in tree.selection():
            tree.delete(iid)
            tasks.pop(iid, None)
        self._update_empty_hints()

    def _clear_finished(self, kind: str) -> None:
        if self.worker and self.worker.is_alive():
            return
        tree = self._tree_for(kind)
        tasks = self._tasks_for(kind)
        for iid, task in list(tasks.items()):
            if task.status in {"completed", "skipped", "cancelled"}:
                tree.delete(iid)
                del tasks[iid]
        self._update_empty_hints()

    def _retry_failed(self, kind: str) -> None:
        if self.worker and self.worker.is_alive():
            return
        failed = [task for task in self._tasks_for(kind).values() if task.status == "failed"]
        if not failed:
            messagebox.showinfo("没有失败任务", "当前列表中没有可重试的失败任务")
            return
        for task in failed:
            self._set_task(kind, task.iid, status="waiting", progress="—", error="")
        if kind == "conversion":
            self._start_conversion()
        else:
            self._start_extraction()

    def _open_selected_output(self, kind: str) -> None:
        tree = self._tree_for(kind)
        selection = tree.selection()
        if not selection:
            messagebox.showinfo("未选择任务", "请先选择一个任务")
            return
        task = self._tasks_for(kind)[selection[0]]
        target = task.result_path if task.result_path and task.result_path.exists() else task.source.parent
        try:
            os.startfile(target)  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("无法打开", str(exc))

    def _apply_preset(self, _event=None) -> None:
        key = PRESET_LABELS.get(self.preset_var.get(), "custom")
        preset = RENDER_PRESETS[key]
        if key != "custom":
            self.sizing_mode_var.set(SIZE_MODE_LABELS[preset.sizing_mode])
            self.dpi_var.set(preset.dpi)
            self.target_pixels_var.set(preset.target_pixels)
            self.format_var.set(preset.output_format)
            self.quality_var.set(preset.jpeg_quality)
        self._sync_size_controls()
        self._sync_quality_controls()

    def _customize_size(self, _event=None) -> None:
        self.preset_var.set(PRESET_KEYS["custom"])
        self._sync_size_controls()

    def _sync_size_controls(self) -> None:
        if self.sizing_mode_var.get() == "按 DPI":
            self.size_value_label.configure(text="DPI")
            self.pixel_spin.grid_remove()
            self.dpi_combo.grid(row=2, column=3, sticky="ew", padx=(8, 0), pady=(10, 0))
        else:
            self.size_value_label.configure(text="像素")
            self.dpi_combo.grid_remove()
            self.pixel_spin.grid(row=2, column=3, sticky="ew", padx=(8, 0), pady=(10, 0))

    def _sync_page_controls(self, _event=None) -> None:
        if self.page_mode_var.get() == "自定义范围":
            self.page_expression_entry.grid()
            self._restore_page_placeholder()
        else:
            self.page_expression_entry.grid_remove()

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

    def _sync_quality_controls(self, _event=None) -> None:
        if _event is not None:
            self.preset_var.set(PRESET_KEYS["custom"])
        if self.format_var.get() == "jpeg":
            self.quality_label.grid()
            self.quality_spin.grid()
        else:
            self.quality_label.grid_remove()
            self.quality_spin.grid_remove()

    def _sync_output_controls(self) -> None:
        state = "normal" if self.custom_output_var.get() else "disabled"
        self.output_entry.configure(state=state)
        self.output_button.configure(state=state)

    def _sync_media_output_controls(self) -> None:
        state = "normal" if self.media_custom_output_var.get() else "disabled"
        self.media_output_entry.configure(state=state)
        self.media_output_button.configure(state=state)

    def _sync_controls(self) -> None:
        self._sync_size_controls()
        self._sync_page_controls()
        self._sync_quality_controls()
        self._sync_output_controls()
        self._sync_media_output_controls()
        if self.advanced_visible_var.get():
            self.advanced_frame.pack(side="left", padx=(12, 0))
            self.advanced_button.configure(text="收起高级设置")

    def _toggle_advanced(self) -> None:
        visible = not self.advanced_visible_var.get()
        self.advanced_visible_var.set(visible)
        if visible:
            self.advanced_frame.pack(side="left", padx=(12, 0))
            self.advanced_button.configure(text="收起高级设置")
        else:
            self.advanced_frame.pack_forget()
            self.advanced_button.configure(text="高级设置")

    @staticmethod
    def _choose_output(variable: tk.StringVar) -> None:
        selected = filedialog.askdirectory()
        if selected:
            variable.set(selected)

    def _render_options(self) -> RenderOptions:
        return RenderOptions(
            dpi=self.dpi_var.get(),
            output_format=self.format_var.get(),
            jpeg_quality=self.quality_var.get(),
            sizing_mode=SIZE_MODE_KEYS[self.sizing_mode_var.get()],
            target_pixels=self.target_pixels_var.get(),
            page_selection=PageSelection(
                PAGE_MODE_KEYS[self.page_mode_var.get()],
                "" if self._page_placeholder_active else self.page_expression_var.get(),
            ),
            conflict_policy=CONFLICT_KEYS[self.conflict_var.get()],
            preset=PRESET_LABELS.get(self.preset_var.get(), "custom"),
        )

    def _start_conversion(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        pending = [task for task in self.conversion_tasks.values() if task.status == "waiting"]
        if not pending:
            messagebox.showwarning("没有待处理文件", "请先添加文件，或使用“重试失败”")
            return
        try:
            options = self._render_options()
        except (ValueError, tk.TclError, KeyError) as exc:
            messagebox.showerror("设置错误", str(exc))
            return

        estimated_by_root: dict[Path, int] = {}
        total_pixels = 0
        valid: list[TaskItem] = []
        for task in pending:
            if not task.source.is_file():
                self._set_task("conversion", task.iid, status="failed", error="文件不存在")
                continue
            root = (
                Path(self.conversion_output_var.get()).expanduser()
                if self.custom_output_var.get()
                else task.source.parent
            )
            estimated_by_root.setdefault(root, 0)
            if task.source.suffix.lower() == ".pdf":
                try:
                    inspection = inspect_pdf(task.source, options)
                    self._set_task("conversion", task.iid, page_count=inspection.selected_page_count)
                    estimated_by_root[root] = estimated_by_root.get(root, 0) + inspection.estimated_output_bytes
                    total_pixels += inspection.estimated_pixels
                except Exception as exc:
                    self._set_task("conversion", task.iid, status="failed", error=str(exc))
                    continue
            valid.append(task)
        if not valid:
            self._show_log()
            messagebox.showerror("无法开始", "所有待处理文件都未通过检查，请查看任务结果")
            return
        for root, estimated in estimated_by_root.items():
            try:
                checked_root = validate_output_location(root)
                free = shutil.disk_usage(checked_root).free
                if estimated > free * 0.8:
                    if not messagebox.askyesno(
                        "磁盘空间可能不足",
                        f"{root}\n预计输出约 {self._format_bytes(estimated)}，可用空间 {self._format_bytes(free)}。仍要继续吗？",
                    ):
                        return
            except (ConversionError, OSError) as exc:
                messagebox.showerror("输出目录不可用", str(exc))
                return
        if total_pixels > 500_000_000 and not messagebox.askyesno(
            "任务规模较大",
            f"选中 PDF 预计输出约 {total_pixels / 1_000_000:.0f} 百万像素，"
            "处理时间和磁盘占用可能较高。仍要继续吗？",
        ):
            return

        output = Path(self.conversion_output_var.get()).expanduser() if self.custom_output_var.get() else None
        backend = self.backend_var.get()
        self._save_settings()
        self._begin_run(
            lambda: self._convert_worker(tuple(valid), output, options, backend),
            f"开始文档转换：{len(valid)} 个文件，预设={options.preset}",
        )

    def _start_extraction(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        pending = [task for task in self.media_tasks.values() if task.status == "waiting"]
        if not pending:
            messagebox.showwarning("没有待处理文件", "请先添加 PPTX，或使用“重试失败”")
            return
        media_filter = MediaFilter(
            images=self.media_images_var.get(),
            audio=self.media_audio_var.get(),
            video=self.media_video_var.get(),
            other=self.media_other_var.get(),
        )
        if not any((media_filter.images, media_filter.audio, media_filter.video, media_filter.other)):
            messagebox.showerror("设置错误", "请至少选择一种媒体类型")
            return
        output = Path(self.media_output_var.get()).expanduser() if self.media_custom_output_var.get() else None
        roots = {output} if output is not None else {task.source.parent for task in pending}
        try:
            for root in roots:
                validate_output_location(root)
        except ConversionError as exc:
            messagebox.showerror("输出目录不可用", str(exc))
            return
        self._save_settings()
        self._begin_run(
            lambda: self._extract_worker(tuple(pending), output, self.media_overwrite_var.get(), media_filter),
            f"开始 PPTX 媒体提取：{len(pending)} 个文件",
        )

    def _begin_run(self, target, first_log: str) -> None:
        logs_dir().mkdir(parents=True, exist_ok=True)
        self._run_log_path = logs_dir() / f"pdf2pic-{datetime.now():%Y%m%d-%H%M%S}.log"
        self.cancel_event.clear()
        self.progress_var.set(0)
        self.status_var.set("正在启动任务…")
        self._set_running(True)
        self.events.put(("log", first_log))
        self.worker = threading.Thread(target=target, daemon=True)
        self.worker.start()

    def _convert_worker(
        self,
        tasks: tuple[TaskItem, ...],
        output: Path | None,
        options: RenderOptions,
        backend: str,
    ) -> None:
        succeeded = failed = skipped = 0
        total_files = len(tasks)
        for file_index, task in enumerate(tasks, 1):
            if self.cancel_event.is_set():
                self.events.put(("task", ("conversion", task.iid, {"status": "cancelled", "progress": "—"})))
                break
            self.events.put(("task", ("conversion", task.iid, {"status": "processing", "progress": "0%"})))
            self.events.put(("log", f"[{file_index}/{total_files}] 处理：{task.source}"))
            try:
                result = convert_document(
                    task.source,
                    output if output is not None else task.source.parent,
                    options,
                    backend,
                    progress=lambda _name, current, total, iid=task.iid, index=file_index: self.events.put(
                        ("page", ("conversion", iid, current, total, index, total_files))
                    ),
                    cancel_event=self.cancel_event,
                )
                succeeded += 1
                self.events.put(
                    (
                        "task",
                        (
                            "conversion",
                            task.iid,
                            {
                                "status": "completed",
                                "page_count": result.page_count,
                                "progress": "100%",
                                "result_path": result.output_dir,
                                "error": "",
                            },
                        ),
                    )
                )
                self.events.put(("log", f"完成：{task.source.name} → {result.output_dir}（{result.backend}）"))
            except SkippedError as exc:
                skipped += 1
                self.events.put(("task", ("conversion", task.iid, {"status": "skipped", "error": str(exc)})))
            except CancelledError:
                self.events.put(("task", ("conversion", task.iid, {"status": "cancelled", "error": "任务已取消"})))
                break
            except Exception as exc:
                failed += 1
                self.events.put(("task", ("conversion", task.iid, {"status": "failed", "error": str(exc)})))
                self.events.put(("log", f"失败：{task.source}：{exc}"))
        self.events.put(("done", (succeeded, failed, skipped, self.cancel_event.is_set())))

    def _extract_worker(
        self,
        tasks: tuple[TaskItem, ...],
        output: Path | None,
        overwrite: bool,
        media_filter: MediaFilter,
    ) -> None:
        succeeded = failed = 0
        total_files = len(tasks)
        for file_index, task in enumerate(tasks, 1):
            if self.cancel_event.is_set():
                self.events.put(("task", ("media", task.iid, {"status": "cancelled"})))
                break
            self.events.put(("task", ("media", task.iid, {"status": "processing", "progress": "处理中"})))
            self.events.put(("log", f"[{file_index}/{total_files}] 提取：{task.source}"))
            try:
                result = extract_pptx_media(task.source, output, media_filter=media_filter, overwrite=overwrite)
                succeeded += 1
                self.events.put(
                    (
                        "task",
                        (
                            "media",
                            task.iid,
                            {
                                "status": "completed",
                                "page_count": result.count,
                                "progress": "100%",
                                "result_path": result.output_dir,
                                "error": "",
                            },
                        ),
                    )
                )
                self.events.put(("log", f"完成：{task.source.name}，{result.count} 个媒体 → {result.output_dir}"))
            except (ConversionError, OSError) as exc:
                failed += 1
                self.events.put(("task", ("media", task.iid, {"status": "failed", "error": str(exc)})))
                self.events.put(("log", f"失败：{task.source}：{exc}"))
            self.events.put(("overall", file_index / total_files * 100))
        self.events.put(("done", (succeeded, failed, 0, self.cancel_event.is_set())))

    def _set_running(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        self.convert_button.configure(state=state)
        self.extract_button.configure(state=state)
        self.cancel_button.configure(state="normal" if running else "disabled")

    def _cancel(self) -> None:
        self.cancel_event.set()
        self.status_var.set("正在取消；Office 转换会在当前文件结束后停止…")

    def _toggle_log(self) -> None:
        if self._log_visible:
            self.log_container.pack_forget()
            self.log_toggle_button.configure(text="显示日志")
            self._log_visible = False
        else:
            self.log_container.pack(fill="both", pady=(8, 0))
            self.log_toggle_button.configure(text="隐藏日志")
            self._log_visible = True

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

    def _drain_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "task":
                    task_kind, iid, changes = payload
                    self._set_task(task_kind, iid, **changes)
                    if changes.get("status") == "failed":
                        self._show_log()
                elif kind == "page":
                    task_kind, iid, current, total, file_index, file_total = payload
                    self._set_task(task_kind, iid, progress=f"{current}/{total}")
                    self.progress_var.set(((file_index - 1) + current / total) / file_total * 100)
                    self.status_var.set(f"正在处理：{current}/{total} 页")
                elif kind == "overall":
                    self.progress_var.set(float(payload))
                elif kind == "done":
                    succeeded, failed, skipped, cancelled = payload
                    self._set_running(False)
                    self.status_var.set(
                        "已取消"
                        if cancelled
                        else f"完成：成功 {succeeded}，失败 {failed}，跳过 {skipped}"
                    )
                    if not cancelled:
                        self.progress_var.set(100)
                    if failed:
                        self._show_log()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(100, self._drain_events)

    def _save_settings(self) -> None:
        try:
            settings = AppSettings(
                preset=PRESET_LABELS.get(self.preset_var.get(), "custom"),
                sizing_mode=SIZE_MODE_KEYS.get(self.sizing_mode_var.get(), "dpi"),
                dpi=self.dpi_var.get(),
                target_pixels=self.target_pixels_var.get(),
                output_format=self.format_var.get(),
                jpeg_quality=self.quality_var.get(),
                page_mode=PAGE_MODE_KEYS.get(self.page_mode_var.get(), "all"),
                page_expression=(
                    ""
                    if self._page_placeholder_active
                    else self.page_expression_var.get()
                ),
                conflict_policy=CONFLICT_KEYS.get(self.conflict_var.get(), "new"),
                backend=self.backend_var.get(),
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
            )
            save_settings(settings)
        except (OSError, tk.TclError):
            pass

    def _on_close(self) -> None:
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("任务仍在运行", "确定退出吗？当前任务将被取消。"):
                return
            self.cancel_event.set()
        self._save_settings()
        self.destroy()

    def _on_focus(self, _event=None) -> None:
        if self.theme.refresh_if_needed():
            self._apply_text_theme()
            self._configure_tree_tags(self.conversion_tree)
            self._configure_tree_tags(self.media_tree)

    def _apply_text_theme(self) -> None:
        colors = self.theme.colors
        for canvas in self.page_canvases:
            canvas.configure(background=colors["surface"])
        self.log.configure(
            background=colors["surface"],
            foreground=colors["text"],
            insertbackground=colors["text"],
            selectbackground=colors["select"],
        )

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

    @staticmethod
    def _format_bytes(value: int) -> str:
        amount = float(value)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if amount < 1024 or unit == "TB":
                return f"{amount:.1f} {unit}"
            amount /= 1024
        return f"{amount:.1f} TB"


def main() -> None:
    PDF2PicApp().mainloop()


if __name__ == "__main__":
    main()
