"""Дешёвые тесты тёмной темы GUI.

Не запускают приложение и не трогают ``gui.app``: проверяют только
публичный API ``gui.theme``. Тест с Tk пропускается, если нет дисплея.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import pytest

from gui import theme

#: Ключи, на которые опирается остальной код и тесты.
REQUIRED_PALETTE_KEYS = (
    "bg",
    "bg_panel",
    "bg_toolbar",
    "bg_input",
    "fg",
    "fg_muted",
    "fg_disabled",
    "border",
    "border_light",
    "accent",
    "selection_bg",
    "selection_fg",
    "heading_bg",
    "heading_fg",
    "tree_bg",
    "button_bg",
    "button_hover",
    "button_active",
    "insert",
    "scrollbar_bg",
    "scrollbar_thumb",
    "menu_bg",
    "menu_fg",
    "menu_active_bg",
    "menu_active_fg",
    "screen_bg",
    "current_line_bg",
    "error_line_bg",
    "info",
    "success",
    "warn",
    "error",
    "breakpoint",
)


def test_palette_has_required_keys() -> None:
    for key in REQUIRED_PALETTE_KEYS:
        assert key in theme.PALETTE, f"в палитре нет цвета {key!r}"
        value = theme.PALETTE[key]
        assert isinstance(value, str)
        assert value.startswith("#") and len(value) == 7
        int(value[1:], 16)  # цвет должен быть корректным hex


def test_public_api() -> None:
    assert callable(theme.apply_dark_theme)
    assert theme.SCREEN_BG == theme.PALETTE["screen_bg"]
    # Экран не должен быть ни чёрным, ни белым.
    assert theme.SCREEN_BG.lower() not in ("#000000", "#ffffff")


def test_tag_color_maps() -> None:
    assert set(theme.TREE_TAG_COLORS) == {"current", "breakpoint", "top"}
    assert set(theme.OUTPUT_TAG_COLORS) == {"info", "success", "warn", "error"}
    assert {"current_line", "error_line"} <= set(theme.TAG_COLORS)
    assert set(theme.OUTPUT_TAG_COLORS) <= set(theme.TAG_COLORS)
    for name, options in theme.TAG_COLORS.items():
        assert options, f"у тега {name!r} нет настроек"
        assert set(options) <= {"background", "foreground", "font"}


def test_apply_dark_theme_configures_tk_and_ttk() -> None:
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tkinter недоступен без дисплея")
    root.withdraw()
    try:
        theme.apply_dark_theme(root)
        style = ttk.Style(root)

        assert style.lookup("Treeview", "background") == theme.PALETTE["tree_bg"]
        assert (
            style.lookup("Treeview", "fieldbackground")
            == theme.PALETTE["tree_bg"]
        )
        assert (
            style.lookup("Treeview.Heading", "background")
            == theme.PALETTE["heading_bg"]
        )
        assert (
            style.lookup("TCombobox", "fieldbackground")
            == theme.PALETTE["bg_input"]
        )
        assert style.lookup("TButton", "background") == theme.PALETTE["button_bg"]

        # Классические виджеты получают цвета из option_add.
        text = tk.Text(root)
        canvas = tk.Canvas(root)
        menu = tk.Menu(root, tearoff=0)
        assert text.cget("background") == theme.PALETTE["bg_input"]
        assert text.cget("foreground") == theme.PALETTE["fg"]
        assert text.cget("insertbackground") == theme.PALETTE["insert"]
        assert canvas.cget("background") == theme.SCREEN_BG
        assert menu.cget("background") == theme.PALETTE["menu_bg"]
        assert (
            menu.cget("activebackground") == theme.PALETTE["menu_active_bg"]
        )

        # Повторный вызов идемпотентен.
        theme.apply_dark_theme(root, style)
        assert style.lookup("Treeview", "background") == theme.PALETTE["tree_bg"]
    finally:
        root.destroy()
