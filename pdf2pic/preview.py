"""Modal PDF preview. The main window must be idle while PDFium is in use."""

from __future__ import annotations

import tkinter as tk
from contextlib import closing
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import ImageTk

from .core import RenderOptions, _desired_size, _open_pdf


def _render_preview(document, page_index: int, options: RenderOptions, bounds: tuple[int, int]):
    with closing(document[page_index]) as page:
        width, height = page.get_size()
        target_w, target_h, _ = _desired_size(width, height, options)
        # Render directly to a display-sized bitmap, even for print presets.
        scale = min(bounds[0] / width, bounds[1] / height, 1600 / max(width, height))
        with closing(page.render(scale=scale, fill_color=(255, 255, 255, 255))) as bitmap:
            with closing(bitmap.to_pil()) as image:
                return image.copy(), (target_w, target_h)


def show_preview(parent, source: Path, options: RenderOptions) -> None:
    try:
        with closing(_open_pdf(source)) as document:
            pages = options.page_selection.resolve(len(document))
            window = tk.Toplevel(parent)
            try:
                window.withdraw()
                window.title(f"PDF 预览 · {source.name}")
                window.transient(parent)
                window.resizable(False, False)
                _build_preview(window, parent.theme, document, pages, options)
                window.update_idletasks()
                x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_reqwidth()) // 2
                y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_reqheight()) // 2
                window.geometry(f"+{max(x, 0)}+{max(y, 0)}")
                window.deiconify()
                window.grab_set()
                window.focus_set()
                window.wait_window()
            finally:
                if window.winfo_exists():
                    window.destroy()
    except Exception as exc:
        messagebox.showerror("无法预览 PDF", f"{source.name}\n{exc}", parent=parent)


def _build_preview(window, theme, document, pages: list[int], options: RenderOptions) -> None:
    px = theme.px
    width = min(px(760), int(window.winfo_screenwidth() * 0.86))
    height = max(px(100), min(px(535), int(window.winfo_screenheight() * 0.84) - px(145)))
    header = ttk.Frame(window, style="App.TFrame", padding=px(16))
    header.pack(fill="x")
    title = ttk.Label(header, style="Title.TLabel")
    title.pack(side="left")
    dimensions = ttk.Label(header, style="Muted.TLabel")
    dimensions.pack(side="right")

    stage = tk.Frame(window, width=width, height=height, background=theme.colors["bg"])
    stage.pack(fill="x")
    preview = tk.Label(
        stage, background=theme.colors["bg"], foreground=theme.colors["text"],
        borderwidth=0, wraplength=width - px(48),
    )
    preview.place(relx=0.5, rely=0.5, anchor="center")

    footer = ttk.Frame(window, style="App.TFrame", padding=px(16))
    footer.pack(fill="x")
    index = 0
    previous = ttk.Button(footer, text="上一页", command=lambda: display(index - 1))
    previous.pack(side="left")
    position = ttk.Label(footer, style="Muted.TLabel")
    position.pack(side="left", padx=px(12))
    following = ttk.Button(footer, text="下一页", command=lambda: display(index + 1))
    following.pack(side="left")
    ttk.Button(footer, text="关闭", command=window.destroy).pack(side="right")
    ttk.Label(footer, text=f"将导出 {len(pages)} 页", style="Muted.TLabel").pack(side="right", padx=px(12))

    def display(new_index: int) -> None:
        nonlocal index
        if not 0 <= new_index < len(pages):
            return
        index = new_index
        page = pages[index]
        title.configure(text=f"原文第 {page + 1} 页")
        position.configure(text=f"{index + 1} / {len(pages)}")
        previous.configure(state="normal" if index else "disabled")
        following.configure(state="normal" if index + 1 < len(pages) else "disabled")
        try:
            image, (w, h) = _render_preview(document, page, options, (width - px(32), height - px(8)))
            with closing(image):
                preview.photo = ImageTk.PhotoImage(image, master=window)
            preview.configure(image=preview.photo, text="")
            dimensions.configure(text=f"{w} × {h} 像素  ·  {options.output_format.upper()}")
        except Exception as exc:
            preview.photo = None
            preview.configure(image="", text=f"无法预览此页\n{exc}")
            dimensions.configure(text="")

    window.bind("<Left>", lambda _event: display(index - 1))
    window.bind("<Right>", lambda _event: display(index + 1))
    window.bind("<Escape>", lambda _event: window.destroy())
    display(0)
