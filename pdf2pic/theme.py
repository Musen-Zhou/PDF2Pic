"""Shared light theme for Tk, using resizable image elements for rounded controls."""

from __future__ import annotations

import tkinter as tk
from tkinter import font, ttk

from PIL import Image, ImageDraw, ImageFont, ImageTk

from .artwork import logo, rounded


LIGHT = {
    "bg": "#F3F5FA", "surface": "#FFFFFF", "surface_alt": "#F5F8FE",
    "text": "#18243A", "muted": "#61718A", "placeholder": "#8190A6",
    "border": "#D9E1EF", "line": "#E7ECF4", "accent": "#315EF3",
    "accent_active": "#2049D1", "danger": "#BC3748", "success": "#087C60",
    "select": "#E5EDFF", "tint": "#EDF2FF", "disabled": "#91A0B5",
}

# The native Windows icon font is available offline on Windows 10 and 11.
SYMBOLS = {
    "add": "E710", "photo": "EB9F",
    "tune": "E9E9", "about": "E946", "shield": "E72E", "log": "E9D5",
    "reset": "E777", "play": "E768", "clear": "E894", "remove": "E74D",
    "retry": "E72C",
    "down": "E70D", "up": "E70E", "check": "E73E", "cancel": "E711",
}


class ThemeManager:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.dark = False
        self.colors = LIGHT
        self.scale = min(max(1.0, root.winfo_fpixels("1i") / 96),
                         root.winfo_screenwidth() / 856, (root.winfo_screenheight() - 80) / 500)
        self.font_family = "Microsoft YaHei UI" if "Microsoft YaHei UI" in font.families(root) else "Segoe UI"
        self.images = {}
        self.style = ttk.Style(root)

    def px(self, value: int) -> int:
        return round(value * self.scale)

    def font(self, size=14, bold=False):
        return self.font_family, -self.px(size), "bold" if bold else "normal"

    def photo(self, key, image):
        self.images[key] = ImageTk.PhotoImage(image, master=self.root)
        return self.images[key]

    def icon(self, name, color="muted", size=16):
        key = (name, color, size)
        if key not in self.images:
            pixels = self.px(size)
            image = Image.new("RGBA", (pixels * 3, pixels * 3))
            draw = ImageDraw.Draw(image)
            ink = self.colors[color]
            if name in {"folder", "open", "doc", "preview"}:
                image = Image.new("RGBA", (64, 64))
                draw = ImageDraw.Draw(image)
                if name in {"folder", "open"}:
                    draw.line([(5, 51), (5, 11), (24, 11), (30, 18), (58, 18), (58, 52),
                               (5, 52), (5, 50)], ink, 5, joint="curve")
                    draw.line([(6, 27), (57, 27)], ink, 4)
                elif name == "doc":
                    draw.line([(11, 57), (11, 6), (40, 6), (53, 19), (53, 58), (11, 58)],
                              ink, 5, joint="curve")
                    draw.line([(21, 28), (43, 28)], ink, 4)
                    draw.line([(21, 39), (38, 39)], ink, 4)
                else:
                    draw.ellipse((5, 5, 45, 45), outline=ink, width=5)
                    draw.line([(39, 39), (58, 58)], ink, 6)
                    draw.line([(16, 25), (34, 25)], ink, 4)
                    draw.line([(25, 16), (25, 34)], ink, 4)
            else:
                try:
                    face = ImageFont.truetype("segmdl2.ttf", pixels * 3)
                    draw.text((pixels * 1.5, pixels * 1.5), chr(int(SYMBOLS[name], 16)),
                              fill=ink, font=face, anchor="mm")
                except OSError:
                    pass
            self.photo(key, image.resize((pixels, pixels), Image.Resampling.LANCZOS))
        return self.images[key]

    def _box(self, name, radius, normal, **states):
        edge = self.px(radius) + 2

        def skin(state, colors):
            return self.photo((name, state), rounded(2 * edge + (96 if name == "Panel" else 24), self.px(radius), *colors))

        self.style.element_create(name, "image", skin("normal", normal),
                                  *((state, skin(state, pair)) for state, pair in states.items()),
                                  border=edge, padding=0, width=1, height=1, sticky="nswe")

    def apply(self) -> None:
        c, style, px = self.colors, self.style, self.px
        self.root.configure(background=c["bg"])
        for field in ("TCombobox", "TSpinbox", "TEntry"):
            self.root.option_add(f"*{field}.font", self.font())
        self.root.option_add("*TCombobox*Listbox.font", self.font())
        self.root.iconphoto(True, self.photo("logo", logo(px(34))))
        style.theme_use("clam")
        style.configure(".", font=self.font(), background=c["bg"], foreground=c["text"],
                        bordercolor=c["line"], lightcolor=c["surface"], darkcolor=c["line"])
        for name, color in (("App", "bg"), ("Surface", "surface"), ("Rule", "line"), ("Tint", "tint")):
            style.configure(f"{name}.TFrame", background=c[color])
        self._box("Panel", 15, ("white", c["line"]))
        style.layout("Card.TFrame", [("Panel", {"sticky": "nswe", "children": [
            ("Frame.padding", {"sticky": "nswe"})]})])
        style.configure("Card.TFrame", background=c["bg"])
        for name, bg, fg, size, bold in (
            ("", "bg", "text", 14, False), ("Surface.", "surface", "text", 14, False),
            ("Muted.", "bg", "muted", 13, False), ("SurfaceMuted.", "surface", "muted", 13, False),
            ("Title.", "bg", "text", 20, True), ("Heading.", "surface", "text", 17, True),
            ("Link.", "bg", "accent", 13, False), ("Field.", "surface", "muted", 14, False),
            ("Brand.", "surface", "text", 21, True), ("Small.", "surface", "muted", 12, False),
            ("Accent.", "surface", "accent", 14, True),
        ):
            style.configure(name + "TLabel", background=c[bg], foreground=c[fg], font=self.font(size, bold))
        style.configure("Brand.TLabel", font=("Segoe UI", -px(22), "bold"))
        self._buttons()
        self._inputs()
        self._navigation()

    def _buttons(self):
        s, c, px = self.style, self.colors, self.px
        white = c["surface"]
        for name, bg, border, text, hover, pad, size in (
            ("", white, c["border"], "text", "surface_alt", (13, 8), 14),
            ("Primary.", c["accent"], None, "surface", "accent_active", (17, 12), 16),
            ("Soft.", c["tint"], None, "accent", "select", (14, 8), 14),
            ("Plain.", white, None, "muted", "surface_alt", (6, 6), 13),
            ("Bar.", c["bg"], None, "muted", "line", (7, 5), 13),
            ("Stop.", "#FFF1F0", None, "danger", "surface", (13, 6), 13),
        ):
            primary = name == "Primary."
            element = name + "Face"
            self._box(element, 9, (bg, border),
                      disabled=("#9FB7F8", None) if primary else (bg, border),
                      pressed=(c["accent_active"] if primary else c["select"], border),
                      focus=(bg, c["text"] if primary else c["accent"]),
                      active=(c[hover], border))
            key = name + "TButton"
            s.layout(key, [(element, {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": "nswe"})]})]})])
            s.configure(key, background=c["bg"] if name == "Bar." else white, foreground=c[text], font=self.font(size, primary), width=0,
                        anchor="center", padding=tuple(map(px, pad)))
            s.map(key, background=[("active", white), ("disabled", white)], foreground=[("disabled", white if primary else c["disabled"]),
                                   ("active", white if primary else c["accent"])])
        self._box("Option", 7, (c["surface_alt"], c["line"]),
                  selected=(c["tint"], c["accent"]), focus=(white, c["accent"]), active=(c["tint"], None))
        s.layout("Option.TRadiobutton", [("Option", {"sticky": "nswe", "children": [
            ("Radiobutton.padding", {"sticky": "nswe", "children": [
                ("Radiobutton.label", {"sticky": "nswe"})]})]})])
        s.configure("Option.TRadiobutton", background=white, anchor="center", font=self.font(14, True), padding=px(8))
        s.map("Option.TRadiobutton", background=[("active", white)], foreground=[("selected", c["accent"]), ("!selected", c["muted"])])

    def _inputs(self):
        s, c, px = self.style, self.colors, self.px
        self._box("Input", 7, ("white", c["border"]), focus=("white", c["accent"]),
                  active=("white", "#94ACEA"), disabled=(c["surface_alt"], c["line"]))
        s.element_create("Arrow", "image", self.icon("down", size=12), width=px(30), sticky="")
        for name in ("TEntry", "TCombobox", "TSpinbox"):
            parts = s.layout(name)[-1][1]["children"]
            if name == "TCombobox":
                parts.insert(0, ("Arrow", {"side": "right", "sticky": ""}))
            s.layout(name, [("Input", {"sticky": "nswe", "children": parts})])
            s.configure(name, padding=(px(10), px(7)), foreground=c["text"], arrowsize=px(15),
                        fieldbackground="white", arrowcolor=c["muted"], background="white")
        s.map("TCombobox", fieldbackground=[("readonly", "white")],
              selectbackground=[("readonly", "white")], selectforeground=[("readonly", c["text"])])
        s.configure("Placeholder.TEntry", foreground=c["placeholder"])
        size = px(17)
        tick = rounded(size, px(4), c["accent"])
        check = self.icon("check", "surface", 11)
        pad = (size - check.width()) // 2
        tick.alpha_composite(ImageTk.getimage(check), (pad, pad))
        s.element_create("Tick", "image", self.photo("empty", rounded(size, px(4), "white", "#ABBAD1")),
                         ("selected", self.photo("tick", tick)), width=px(25), sticky="w")
        s.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Tick", {"side": "left", "sticky": "w"}), ("Checkbutton.focus", {"side": "left", "children": [
                ("Checkbutton.label", {"sticky": "nswe"})]})]})])
        s.configure("TCheckbutton", background="white", padding=(0, px(3)), font=self.font(14))
        s.map("TCheckbutton", background=[("active", "white")])

    def _navigation(self):
        s, c, px = self.style, self.colors, self.px
        s.configure("TNotebook", background="white", borderwidth=0, tabmargins=(px(194), 0, 0, 0))
        s.layout("TNotebook", [("Notebook.padding", {"sticky": "nswe"})])
        mark = Image.new("RGB", (8, 12), "white")
        ImageDraw.Draw(mark).rectangle((0, 12-px(3), 8, 12), fill=c["accent"])
        s.element_create("TabFace", "image", self.photo("blank", Image.new("RGB", (8, 12), "white")),
                         ("selected", self.photo("underline", mark)), border=(1, 1, 1, px(3)), sticky="nswe")
        s.layout("TNotebook.Tab", [("TabFace", {"sticky": "nswe", "children": [
            ("Notebook.padding", {"sticky": "nswe", "children": [
                ("Notebook.focus", {"children": [("Notebook.label", {"sticky": ""})]})]})]})])
        s.configure("TNotebook.Tab", font=self.font(15, True), background="white", expand=(0, 0, 0, 0))
        s.map("TNotebook.Tab", padding=[("selected", (px(22), px(20))), ("!selected", (px(21), px(19)))],
              foreground=[("selected", c["accent"]), ("active", c["accent_active"]), ("!selected", c["muted"])])
        s.configure("Treeview", background="white", fieldbackground="white", borderwidth=0,
                    rowheight=px(42), font=self.font(13))
        s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.map("Treeview", background=[("selected", c["select"])], foreground=[("selected", c["text"])])
        s.configure("Treeview.Heading", foreground=c["muted"], background=c["surface_alt"],
                    font=self.font(13), padding=(px(6), px(8)), borderwidth=0, relief="flat")
        s.configure("Horizontal.TProgressbar", borderwidth=0, troughcolor=c["line"],
                    background=c["accent"], lightcolor=c["accent"], darkcolor=c["accent"], thickness=px(5))
        s.configure("Vertical.TScrollbar", arrowsize=px(12), background=c["border"],
                    troughcolor="white", borderwidth=0, arrowcolor=c["muted"])
