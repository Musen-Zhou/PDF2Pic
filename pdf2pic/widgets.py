"""Reusable queue, drop target and scrollable settings pane."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from tkinterdnd2 import DND_FILES

from .artwork import illustration
from .contact_sheet import CONTACT_SHEET_NAME


def button(parent, theme, text, command, icon, style="Plain", color="muted"):
    disabled = "surface" if style == "Primary" else "disabled"
    images = (theme.icon(icon, color), "disabled", theme.icon(icon, disabled))
    return ttk.Button(parent, text="  " + text, image=images, compound="left",
                      style=f"{style}.TButton" if style else "TButton", command=command, cursor="hand2")


def rule(parent):
    return ttk.Frame(parent, height=1, style="Rule.TFrame")


def scrollable_settings(parent, theme):
    canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0, background="white", width=1, height=1)
    scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scrollbar.set, yscrollincrement=theme.px(18))
    canvas.pack(side="left", fill="both", expand=True)
    frame = ttk.Frame(canvas, style="Surface.TFrame", padding=(theme.px(20), 0, theme.px(20), theme.px(10)))
    window = canvas.create_window(0, 0, anchor="nw", window=frame)

    def sync(_event):
        canvas.itemconfigure(window, width=canvas.winfo_width())
        canvas.configure(scrollregion=canvas.bbox("all"))
        if frame.winfo_reqheight() > canvas.winfo_height() + 2:
            if not scrollbar.winfo_manager():
                scrollbar.pack(side="right", fill="y", before=canvas)
        elif scrollbar.winfo_manager():
            scrollbar.pack_forget()
            canvas.yview_moveto(0)

    def wheel(event):
        if str(event.widget).startswith(str(canvas)) and scrollbar.winfo_manager():
            canvas.yview_scroll(-3 if event.delta > 0 else 3, "units")
            return "break"

    def reveal(event):
        if str(event.widget).startswith(str(frame)) and scrollbar.winfo_manager():
            offset = event.widget.winfo_rooty() - canvas.winfo_rooty()
            bottom = offset + event.widget.winfo_height() - canvas.winfo_height()
            distance = min(offset, 0) or max(bottom, 0)
            if distance:
                canvas.yview_moveto((canvas.canvasy(0) + distance) / frame.winfo_height())

    canvas.bind("<Configure>", sync)
    frame.bind("<Configure>", sync)
    parent.winfo_toplevel().bind("<MouseWheel>", wheel, add="+")
    parent.winfo_toplevel().bind("<FocusIn>", reveal, add="+")
    return frame


class TaskPane(ttk.Frame):
    def __init__(self, parent, app, kind):
        self.theme = theme = app.theme
        self.kind = kind
        self.media = media = kind == "media"
        self.app = app
        px = theme.px
        super().__init__(parent, style="Card.TFrame", padding=px(20))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        toolbar = ttk.Frame(self, style="Surface.TFrame")
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, px(17)))
        ttk.Label(toolbar, text="文件队列", style="Heading.TLabel").pack(side="left")
        self.count = ttk.Label(toolbar, style="SurfaceMuted.TLabel")
        self.count.pack(side="left", padx=px(9))

        self.add = button(toolbar, theme, "添加文件", lambda: app._pick_files(kind), "add", "Soft", "accent")
        self.folder = button(toolbar, theme, "添加文件夹", lambda: app._pick_folder(kind), "folder", "", "text")
        self.folder.pack(side="right")
        self.add.pack(side="right", padx=(0, px(8)))

        body = ttk.Frame(self, style="Surface.TFrame")
        body.grid(row=1, column=0, sticky="nswe")
        self.tree = tree = self._create_tree(body)
        self.empty = self._drop_zone(body)
        for widget in (tree, self.empty):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", lambda event: app._drop(kind, event))
        tree.bind("<<TreeviewSelect>>", lambda _: self.refresh_actions())
        tree.bind("<Delete>", lambda _: app._remove_selected(kind))
        tree.bind("<Control-a>", lambda _: tree.selection_set(tree.get_children()))
        tree.bind("<Return>", lambda event: None if event.state & 0x4 else app._activate(kind))
        tree.bind("<Double-1>", self._double_click)
        tree.bind("<Button-3>", self._context_menu)

        self.actions = actions = ttk.Frame(self, style="Surface.TFrame")
        self.remove = button(actions, theme, "移除", lambda: app._remove_selected(kind), "remove")
        self.clear = button(actions, theme, "清除已完成", lambda: app._clear_finished(kind), "clear")
        self.retry = button(actions, theme, "重试失败", lambda: app._retry_failed(kind), "retry")
        self.open = button(actions, theme, "打开输出", lambda: app._open_selected_output(kind), "open")
        self.remove.pack(side="left")
        self.clear.pack(side="left", padx=px(4))
        self.open.pack(side="right")
        self.preview = button(actions, theme, "素材索引" if media else "预览 PDF",
                              app._open_sheet if media else app._preview, "preview", color="accent")
        self.preview.pack(side="right", padx=px(4))
        self.options = ttk.Frame(self, style="Surface.TFrame")
        self.options.grid(row=3, column=0, sticky="ew", pady=(px(12), 0))
        self.recursive = ttk.Checkbutton(self.options, text="包含子文件夹", variable=app.recursive_var)
        self.recursive.pack(side="left")
        self.resume = ttk.Checkbutton(self.options, text="保留断点", variable=app.resume_vars[kind],
                                      command=lambda: app._resume_changed(kind))
        self.resume.pack(side="left", padx=(px(16), 0))
        self.hint = ttk.Label(self.options, style="Small.TLabel")
        self.hint.pack(side="right")
        self._compact = None
        self.bind("<Configure>", self._adapt)

    def _adapt(self, event):
        compact = event.width < self.theme.px(550)
        if compact != self._compact:
            self._compact = compact
            self.tree.configure(displaycolumns=("name", "count", "status", "progress") if compact else "#all")
            controls = [(self.add, "文件", "添加文件"), (self.folder, "文件夹", "添加文件夹"),
                        (self.remove, "移除", "移除"), (self.clear, "清除", "清除已完成"),
                        (self.retry, "重试", "重试失败"), (self.open, "输出", "打开输出")]
            controls.append((self.preview, "索引" if self.media else "预览", "素材索引" if self.media else "预览 PDF"))
            for control, short, long in controls:
                control.configure(text="  " + (short if compact else long))
        # These switches change what gets scanned and what stays on disk.
        # Keep them visible even when the log is expanded on a small screen.
        if compact:
            self.hint.pack_forget()
        elif not self.hint.winfo_manager():
            self.hint.pack(side="right")

    def _create_tree(self, parent):
        px = self.theme.px
        columns = [
            ("name", "文件名", 171), ("type", "格式", 60), ("count", "素材数" if self.media else "页数", 60),
            ("status", "状态", 73), ("progress", "进度", 71), ("result", "结果", 170),
        ]
        tree = ttk.Treeview(parent, columns=[col for col, _, _ in columns], show="headings",
                            selectmode="extended", height=2)
        for key, title, width in columns:
            align = "w" if key in {"name", "result"} else "center"
            tree.heading(key, text=title, anchor=align)
            tree.column(key, width=px(width), minwidth=px(56), stretch=align == "w", anchor=align)
        scroll = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)

        def toggle(first, last):
            if float(first) <= 0 and float(last) >= 1:
                scroll.pack_forget()
            elif not scroll.winfo_manager():
                scroll.pack(side="right", fill="y", before=tree)
            scroll.set(first, last)

        tree.configure(yscrollcommand=toggle)
        tree.pack(side="left", fill="both", expand=True)
        for status, color in (("completed", "success"), ("failed", "danger"), ("processing", "accent"),
                              ("skipped", "muted"), ("cancelled", "muted")):
            tree.tag_configure(status, foreground=self.theme.colors[color])
        return tree

    def _drop_zone(self, parent):
        theme, px = self.theme, self.theme.px
        c = theme.colors
        canvas = tk.Canvas(parent, bg="white", borderwidth=0, highlightthickness=0, cursor="hand2")
        art = theme.photo(("drop", self.kind), illustration(self.media, px(235)))
        detail = "支持 PPTX 演示文稿" if self.media else "支持 PDF、Word 和 PowerPoint 文档"

        def draw(event):
            w, h = event.width, event.height
            x, y = w // 2, h // 2
            canvas.delete("all")
            r = px(15)
            canvas.create_polygon(
                1, r, 1, 1, r, 1, w-r, 1, w-2, 1, w-2, r, w-2, h-r, w-2, h-2, w-r, h-2,
                r, h-2, 1, h-2, 1, h-r, smooth=True, fill=c["surface_alt"], outline="#BCCDF3",
                dash=(px(6), px(5)), width=px(1), tags="zone",
            )
            if h > px(235):
                canvas.create_image(x, y-px(50), image=art)
                y += px(53)
            canvas.create_text(x, y-px(6), text="拖放文件或文件夹到这里", font=theme.font(19, True), fill=c["text"])
            canvas.create_text(x, y+px(27), text=detail, font=theme.font(14), fill=c["muted"])
            if h > px(295):
                canvas.create_text(x, y+px(68), text="点击选择文件", font=theme.font(14, True), fill=c["accent"])

        canvas.bind("<Configure>", draw)
        canvas.bind("<Button-1>", lambda _: self.app._pick_files(self.kind))
        canvas.bind("<Enter>", lambda _: canvas.itemconfigure("zone", fill=c["tint"], outline=c["accent"]))
        canvas.bind("<Leave>", lambda _: canvas.itemconfigure("zone", fill=c["surface_alt"], outline="#BCCDF3"))
        return canvas

    def _double_click(self, event):
        if self.tree.identify_row(event.y):
            self.app._activate(self.kind)

    def _context_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        app, kind = self.app, self.kind
        menu = tk.Menu(self, tearoff=False)
        if not app.running:
            task = app._selected(kind)
            if not self.media and task and task.source.suffix.lower() == ".pdf":
                menu.add_command(label="预览 PDF", command=app._preview)
            menu.add_command(label="重新加入队列", command=lambda: app._requeue(kind))
            menu.add_command(label="移除选中", command=lambda: app._remove_selected(kind))
            menu.add_separator()
        menu.add_command(label="查看文件信息", command=lambda: app._details(kind, iid))
        menu.add_command(label="打开源文件夹", command=lambda: app._open_directory(app._tasks_for(kind)[iid].source.parent))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.destroy()

    def refresh(self, tasks):
        self.count.configure(text=f"{len(tasks)} 个文件")
        if tasks:
            self.empty.place_forget()
            self.actions.grid(row=2, column=0, sticky="ew", pady=(self.theme.px(12), 0))
            self.hint.configure(text="右键查看详情或重新排队")
        else:
            self.empty.place(x=0, y=0, relwidth=1, relheight=1)
            self.actions.grid_remove()
            self.hint.configure(text="Ctrl + O   添加文件")
        self.refresh_actions()

    def refresh_actions(self):
        tasks = self.app._tasks_for(self.kind)
        selected = self.tree.selection()
        task = tasks.get(selected[0]) if len(selected) == 1 else None
        idle = not self.app.running
        for widget in (self.add, self.folder, self.recursive, self.resume):
            widget.state(["!disabled" if idle else "disabled"])
        self.remove.state(["!disabled" if idle and selected else "disabled"])
        self.clear.state(["!disabled" if idle and any(t.status in ("completed", "skipped") for t in tasks.values()) else "disabled"])
        self.open.state(["!disabled" if task and task.result_path else "disabled"])
        if self.media:
            can_preview = task and task.result_path and (task.result_path / CONTACT_SHEET_NAME).is_file()
        else:
            can_preview = idle and task and task.source.suffix.lower() == ".pdf"
        self.preview.state(["!disabled" if can_preview else "disabled"])
        if idle and any(t.status == "failed" for t in tasks.values()):
            self.retry.pack(side="left")
        else:
            self.retry.pack_forget()
