"""Modal tools for checking a batch and managing user-owned settings."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from .core import NAMING_LABELS
from .jobs import _format_bytes
from .settings import ImageProfile, save_profiles, validate_profile_name


def _window(parent, title):
    window = tk.Toplevel(parent)
    window.withdraw()
    window.transient(parent)
    window.title(title)
    window.bind("<Escape>", lambda _: window.destroy())
    window.configure(background=parent.theme.colors["bg"])
    return window


def _display(parent, window, width, height):
    px = parent.theme.px
    w = min(px(width), window.winfo_screenwidth() - 30)
    h = min(px(height), window.winfo_screenheight() - 90)
    window.minsize(min(px(540), w), min(px(410), h))
    x = max(0, parent.winfo_rootx() + (parent.winfo_width() - w) // 2)
    y = max(0, parent.winfo_rooty() + (parent.winfo_height() - h) // 2)
    window.geometry(f"{w}x{h}+{x}+{y}")
    window.deiconify()
    window.grab_set()
    window.focus_set()
    window.wait_window()


def _table(parent, px, columns):
    frame = ttk.Frame(parent, style="Card.TFrame", padding=px(12))
    frame.pack(expand=True, fill="both", pady=px(12))
    table = ttk.Treeview(frame, columns=[key for key, *_ in columns], show="headings",
                         selectmode="browse", height=2)
    for key, label, width, flexible in columns:
        table.heading(key, text=label, anchor="w")
        table.column(key, width=px(width), minwidth=px(55), stretch=flexible, anchor="w")
    scroll = ttk.Scrollbar(frame, command=table.yview)
    scroll.pack(side="right", fill="y")
    table.configure(yscrollcommand=scroll.set)
    table.pack(fill="both", expand=True)
    return table


def show_plan(parent, request, rows) -> bool:
    px = parent.theme.px
    window = _window(parent, "输出计划")
    body = ttk.Frame(window, style="App.TFrame", padding=px(22))
    body.pack(fill="both", expand=True)
    media = request.kind == "media"
    unit = "项素材" if media else "页"
    active = [row for row in rows if row.action not in {"跳过", "错误"}]
    known = [row for row in active if row.size is not None]
    total = sum(row.size for row in known)
    count = sum(row.count for row in known)
    unknown = len(active) - len(known)
    header = ttk.Frame(body, style="App.TFrame")
    header.pack(fill="x")
    ttk.Label(header, text="输出计划", style="Title.TLabel").pack(side="left")
    if known:
        text = f"{count} {unit}   ·   {'原始素材' if media else '预计'} {_format_bytes(total)}"
        ttk.Label(header, text=text, style="Link.TLabel").pack(side="right")
    note = f"共 {len(rows)} 个文件，将处理 {len(active)} 个"
    if unknown:
        note += f"。其中 {unknown} 份 Office 文档的页数与体积待转换后确定"
    if media:
        note += "。体积不含清单和索引"
    ttk.Label(body, text=note, style="Muted.TLabel").pack(anchor="w", pady=(px(6), 0))
    footer = ttk.Frame(body, style="App.TFrame")
    footer.pack(side="bottom", fill="x", pady=(px(14), 0))
    accepted = False

    def accept():
        nonlocal accepted
        accepted = True
        window.destroy()

    run = ttk.Button(footer, text="按计划开始", command=accept, style="Primary.TButton")
    run.pack(side="right")
    if all(row.action == "错误" for row in rows):
        run.state(["disabled"])
    ttk.Button(footer, text="返回调整", command=window.destroy).pack(side="right", padx=px(10))
    ttk.Label(footer, text="选择一行查看完整路径和命名示例", style="Muted.TLabel").pack(side="left")
    detail = tk.Text(body, height=5, wrap="char", bg="white", relief="flat", padx=px(14), pady=px(10),
                     fg=parent.theme.colors["text"], font=parent.theme.font(13), state="disabled")
    detail.pack(fill="x", side="bottom")
    table = _table(body, px, [
        ("name", "源文件", 224, True), ("action", "处理方式", 92, False),
        ("folder", "输出文件夹", 213, True), ("count", "素材数" if media else "页数", 78, False),
        ("bytes", "原始体积" if media else "预计体积", 102, False),
    ])
    for key, color in (("覆盖", "danger"), ("另建", "accent"), ("跳过", "muted"), ("错误", "danger")):
        table.tag_configure(key, foreground=parent.theme.colors[color])
    for index, row in enumerate(rows):
        fallback = "—" if row.action in {"跳过", "错误"} else "待转换"
        table.insert("", "end", iid=str(index), tags=(row.action,), values=(
            row.item.source.name, row.action, row.directory.name if row.directory else "—",
            row.count if row.count is not None else fallback, _format_bytes(row.size) if row.size is not None else fallback,
        ))

    def describe(_event=None):
        if not table.selection():
            return
        row = rows[int(table.selection()[0])]
        lines = [f"来源    {row.item.source}"]
        if row.directory:
            lines.append(f"输出    {row.directory}")
        if row.example:
            lines.append(f"示例    {row.example}")
        lines.append(row.note)
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        detail.insert("1.0", "\n".join(lines))
        detail.configure(state="disabled")

    table.bind("<<TreeviewSelect>>", describe)
    table.selection_set("0")
    table.focus("0")
    describe()
    _display(parent, window, 880, 560)
    return accepted


def _profile_summary(profile):
    size = {"dpi": f"{profile.dpi} DPI", "width": f"宽 {profile.target_pixels} px",
            "height": f"高 {profile.target_pixels} px"}[profile.sizing_mode]
    kind = "PNG" if profile.output_format == "png" else f"JPEG {profile.jpeg_quality}"
    return f"{size}  ·  {kind}" + (" 分块" if profile.tiled else "")


def manage_profiles(parent):
    px = parent.theme.px
    window = _window(parent, "我的方案")
    body = ttk.Frame(window, style="App.TFrame", padding=px(20))
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="我的方案", style="Title.TLabel").pack(anchor="w")
    ttk.Label(body, text="保存尺寸、格式、质量、分块与命名。应用方案时保留当前页码和输出位置。",
              style="Muted.TLabel").pack(anchor="w", pady=(px(6), px(14)))
    edit = ttk.Frame(body, style="App.TFrame")
    edit.pack(fill="x")
    value = tk.StringVar(window, value=parent._profile_name())
    ttk.Label(edit, text="方案名称").pack(side="left", padx=(0, px(10)))
    name = ttk.Entry(edit, textvariable=value, width=16)
    name.pack(side="left", fill="x", expand=True)
    footer = ttk.Frame(body, style="App.TFrame")
    footer.pack(side="bottom", fill="x")
    table = _table(body, px, [("name", "已存方案", 147, True), ("size", "图像规格", 195, True),
                              ("rule", "命名示例", 139, True)])

    def populate():
        table.delete(*table.get_children())
        for key, profile in parent.profiles.items():
            table.insert("", "end", iid=key, values=(key, _profile_summary(profile), NAMING_LABELS[profile.naming]))
        if parent.profiles:
            selected = value.get() if value.get() in parent.profiles else next(iter(parent.profiles))
            table.selection_set(selected)
            table.see(selected)
        for control in (apply_button, remove_button):
            control.state(["!disabled" if parent.profiles else "disabled"])

    def commit(profiles):
        try:
            save_profiles(profiles)
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法保存方案", str(exc), parent=window)
            return False
        parent._set_profiles(profiles)
        return True

    def save():
        try:
            key = validate_profile_name(value.get())
            current = ImageProfile.from_options(parent._render_options())
        except ValueError as exc:
            messagebox.showerror("无法保存方案", str(exc), parent=window)
            return
        if key in parent.profiles and not messagebox.askyesno(
            "更新方案", f"用当前图像参数替换「{key}」？", parent=window
        ):
            return
        if commit({**parent.profiles, key: current}):
            parent._select_profile(key)
            window.destroy()

    def apply():
        if table.selection():
            parent._select_profile(table.selection()[0])
            window.destroy()

    def remove():
        if not table.selection():
            return
        key = table.selection()[0]
        if messagebox.askyesno("删除方案", f"删除「{key}」？已导出的文件不受影响。", parent=window):
            if commit({k: v for k, v in parent.profiles.items() if k != key}):
                value.set("")
                populate()

    ttk.Button(edit, text="保存当前参数", command=save, style="Soft.TButton").pack(side="right", padx=(px(8), 0))
    remove_button = ttk.Button(footer, text="删除所选", command=remove)
    remove_button.pack(side="left")
    apply_button = ttk.Button(footer, text="应用所选", style="Primary.TButton", command=apply)
    apply_button.pack(side="right")
    ttk.Button(footer, text="关闭", command=window.destroy).pack(side="right", padx=px(10))
    table.bind("<Double-1>", lambda event: apply() if table.identify_row(event.y) else None)
    table.bind("<Return>", lambda _: apply())
    name.bind("<Return>", lambda _: save())
    populate()
    _display(parent, window, 670, 462)


def show_recovery(parent, records):
    """Return a selected batch for restoration, without ever running it automatically."""
    from concurrent.futures import ThreadPoolExecutor
    from .recovery import discard_recovery
    px = parent.theme.px
    window = _window(parent, "续跑记录")
    body = ttk.Frame(window, style="App.TFrame", padding=px(20))
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="续跑记录", style="Title.TLabel").pack(anchor="w")
    ttk.Label(body, text="仅记录勾选“保留断点”的任务。载入后请确认设置，再手动开始。",
              style="Muted.TLabel").pack(anchor="w", pady=(px(8), 0))
    footer = ttk.Frame(body, style="App.TFrame")
    footer.pack(side="bottom", fill="x")
    note = ttk.Label(body, style="Muted.TLabel", wraplength=px(490), justify="left")
    note.pack(side="bottom", anchor="w", pady=(0, px(12)))
    table = _table(body, px, [("kind", "功能", 150, False), ("count", "未完成", 80, False),
                              ("first", "首个文件", 260, True)])
    labels = {"conversion": "文档转图片", "media": "PPTX 媒体提取"}
    for kind, request in records.items():
        table.insert("", "end", iid=kind, values=(labels[kind], len(request.items), request.items[0].source.name))
    chosen = None

    def describe(_event=None):
        if table.selection():
            item = records[table.selection()[0]]
            conflict = (item.options.conflict_policy == "overwrite" if item.kind == "conversion" else item.overwrite)
            note.configure(text=f"输出位置    {item.output or '各源文件旁'}\n"
                           + ("将覆盖同来源且未改动的结果。" if conflict else "载入会还原当时的处理设置。"))

    def restore():
        nonlocal chosen
        if table.selection():
            selected = records[table.selection()[0]]
            if parent._tasks_for(selected.kind) and not messagebox.askyesno(
                "载入记录", "用记录替换此功能的当前队列和设置？已导出的文件会保留。", parent=window
            ):
                return
            chosen = selected
            window.destroy()

    def discard():
        if not table.selection():
            return
        kind = table.selection()[0]
        if not messagebox.askyesno("清除断点", f"清除「{labels[kind]}」的记录和未发布的缓存？已导出的结果会保留。",
                                   parent=window):
            return
        # Clearing may hash gigabytes of images. Keep all Tk operations on the UI thread.
        for control in footer.winfo_children():
            control.state(["disabled"])
        window.unbind("<Escape>")
        window.protocol("WM_DELETE_WINDOW", lambda: None)
        table.unbind("<<TreeviewSelect>>")
        note.configure(text="正在核验并清理缓存，请稍候…")
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(discard_recovery, kind, records[kind])
        pool.shutdown(wait=False)

        def check_result():
            if not future.done():
                window.after(60, check_result)
                return
            try:
                future.result()
            except Exception as exc:
                messagebox.showerror("清除失败", str(exc), parent=window)
            window.destroy()

        check_result()

    table.bind("<<TreeviewSelect>>", describe)
    if records:
        table.selection_set(parent.active_kind if parent.active_kind in records else next(iter(records)))
        describe()
        ttk.Button(footer, text="清除断点", command=discard).pack(side="left")
        ttk.Button(footer, text="载入队列", style="Primary.TButton", command=restore).pack(side="right")
    else:
        note.configure(text="暂无未完成的批次。启用后，文档会保留已完成页面，媒体提取按文件续跑。")
    ttk.Button(footer, text="关闭", command=window.destroy).pack(side="right", padx=px(10))
    _display(parent, window, 610, 424)
    return chosen
