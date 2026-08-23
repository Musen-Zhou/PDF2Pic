from __future__ import annotations

import tkinter as tk
from tkinter import font, ttk


# The application intentionally defaults to a restrained, native-looking light
# interface.  Keeping the palette here still gives custom Tk widgets and status
# colours one consistent source.
LIGHT = {
    "bg": "#F3F3F3",
    "surface": "#FAFAFA",
    "surface_alt": "#ECECEC",
    "text": "#202020",
    "muted": "#707070",
    "placeholder": "#8A8A8A",
    "border": "#C8C8C8",
    "accent": "#0067C0",
    "accent_active": "#005A9E",
    "danger": "#C42B1C",
    "success": "#107C10",
    "select": "#CCE8FF",
}


def detect_dark_mode() -> bool:
    """Compatibility API: v0.1 uses the original light interface by default."""
    return False


class ThemeManager:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.dark = False
        self.colors = LIGHT
        families = set(font.families(root))
        self.font_family = (
            "Segoe UI Variable"
            if "Segoe UI Variable" in families
            else "Segoe UI"
        )

    def refresh_if_needed(self) -> bool:
        return False

    def apply(self) -> None:
        colors = self.colors
        self.root.configure(background=colors["bg"])
        self.root.option_add("*Font", (self.font_family, 9))

        style = ttk.Style(self.root)
        available = style.theme_names()
        style.theme_use("vista" if "vista" in available else "clam")

        style.configure(
            ".",
            font=(self.font_family, 9),
            background=colors["bg"],
            foreground=colors["text"],
        )
        style.configure("App.TFrame", background=colors["bg"])
        style.configure("Surface.TFrame", background=colors["surface"])
        style.configure(
            "Card.TLabelframe",
            background=colors["surface"],
            bordercolor=colors["border"],
        )
        style.configure(
            "Card.TLabelframe.Label",
            background=colors["surface"],
            foreground=colors["text"],
            font=(self.font_family, 9),
        )
        style.configure("TLabel", background=colors["bg"], foreground=colors["text"])
        style.configure(
            "Surface.TLabel",
            background=colors["surface"],
            foreground=colors["text"],
        )
        style.configure(
            "Muted.TLabel",
            background=colors["bg"],
            foreground=colors["muted"],
        )
        style.configure(
            "SurfaceMuted.TLabel",
            background=colors["surface"],
            foreground=colors["muted"],
        )
        style.configure(
            "Link.TLabel",
            background=colors["bg"],
            foreground=colors["accent"],
        )
        style.configure(
            "Title.TLabel",
            background=colors["bg"],
            foreground=colors["text"],
            font=(self.font_family, 15, "bold"),
        )
        style.configure(
            "Subtitle.TLabel",
            background=colors["bg"],
            foreground=colors["muted"],
        )

        # Buttons deliberately retain the native Windows appearance used by the
        # original prototype.  The main action is distinguished only by weight.
        style.configure("TButton", padding=(10, 5))
        style.configure(
            "Primary.TButton",
            padding=(14, 7),
            font=(self.font_family, 9, "bold"),
        )
        style.configure(
            "TCheckbutton",
            background=colors["surface"],
            foreground=colors["text"],
        )
        style.map("TCheckbutton", background=[("active", colors["surface"])])

        style.configure(
            "TEntry",
            fieldbackground="#FFFFFF",
            foreground=colors["text"],
            padding=4,
        )
        style.configure(
            "Placeholder.TEntry",
            fieldbackground="#FFFFFF",
            foreground=colors["placeholder"],
            padding=4,
        )
        style.configure(
            "TCombobox",
            fieldbackground="#FFFFFF",
            foreground=colors["text"],
            padding=3,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", "#FFFFFF")],
            selectbackground=[("readonly", "#FFFFFF")],
            selectforeground=[("readonly", colors["text"])],
        )

        style.configure(
            "Treeview",
            background="#FFFFFF",
            fieldbackground="#FFFFFF",
            foreground=colors["text"],
            rowheight=25,
        )
        style.map(
            "Treeview",
            background=[("selected", colors["select"])],
            foreground=[("selected", colors["text"])],
        )
        style.configure(
            "Treeview.Heading",
            padding=(6, 5),
            font=(self.font_family, 9),
        )

        # Selected tabs grow in both padding and font weight.  This is the
        # conventional visual hierarchy expected by desktop users.
        style.configure(
            "TNotebook",
            background=colors["bg"],
            borderwidth=1,
        )
        style.configure(
            "TNotebook.Tab",
            padding=(14, 6),
            font=(self.font_family, 9),
        )
        style.map(
            "TNotebook.Tab",
            padding=[
                ("selected", (20, 9)),
                ("!selected", (14, 6)),
            ],
            font=[
                ("selected", (self.font_family, 10, "bold")),
                ("!selected", (self.font_family, 9)),
            ],
            foreground=[
                ("selected", colors["accent"]),
                ("!selected", colors["text"]),
            ],
        )
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=colors["surface_alt"],
            background=colors["accent"],
        )
