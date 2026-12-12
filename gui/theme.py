"""Тёмная тема оформления GUI.

Модуль самодостаточен: здесь только цвета и настройка ttk/tk-стилей.
Импорт не создаёт Tk-объектов и ничего не меняет в глобальном состоянии.

Использование в ``App._setup_style()``::

    from .theme import TREE_TAG_COLORS, TAG_COLORS, apply_dark_theme

    apply_dark_theme(self.root)

Вызывать тему нужно **до** создания виджетов: классические Tk-виджеты
(``Text``, ``Canvas``, ``Menu``) получают цвета через базу опций
``option_add``, а она действует только на виджеты, созданные после вызова.
Ttk-стили, наоборот, применяются к уже существующим виджетам.

Холст экрана получает ``SCREEN_BG`` — тёмно-серый, но не чёрный фон.
Векторные команды языка (``point``, ``line`` и т. п.) рисуют своими
цветами, по умолчанию чёрным, поэтому чисто чёрный фон сделал бы
рисунок невидимым. Пиксельный буфер рисуется поверх фона как есть.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

__all__ = [
    "PALETTE",
    "SCREEN_BG",
    "EDITOR_TAG_COLORS",
    "OUTPUT_TAG_COLORS",
    "TAG_COLORS",
    "TREE_TAG_COLORS",
    "apply_dark_theme",
]

#: Именованные цвета темы. Все значения — строки ``#rrggbb``.
PALETTE: dict[str, str] = {
    # Фоны
    "bg": "#1e1f22",                    # главный фон окна
    "bg_panel": "#25272b",              # панели, меню, углублённые области
    "bg_toolbar": "#2b2d31",            # тулбар, заголовки, невыбранные вкладки
    "bg_input": "#1b1c1f",              # редактор, списки, поля ввода
    "bg_hover": "#34373c",              # наведение
    "bg_active": "#3c4047",             # нажатие
    # Текст
    "fg": "#d7d9dd",                    # основной текст
    "fg_muted": "#9b9ea4",              # подписи, невыбранные вкладки
    "fg_disabled": "#6b6e74",           # недоступные элементы
    # Границы и акценты
    "border": "#141518",                # тёмная граница
    "border_light": "#3e4147",          # светлая граница
    "accent": "#4c8dd6",                # акцент, фокус
    "accent_hover": "#5d9ee8",          # акцент при наведении
    "accent_fg": "#ffffff",             # текст на акценте
    "selection_bg": "#2b5d8c",          # выделение текста/строк
    "selection_fg": "#ffffff",          # текст выделения
    # Кнопки
    "button_bg": "#35383d",
    "button_hover": "#3f434a",
    "button_active": "#2b5d8c",
    # Списки и деревья
    "tree_bg": "#1b1c1f",
    "heading_bg": "#2b2d31",
    "heading_fg": "#c9ccd1",
    # Курсор и прокрутка
    "insert": "#d7d9dd",                # каретка ввода
    "scrollbar_bg": "#202226",          # жёлоб прокрутки
    "scrollbar_thumb": "#4a4e55",       # ползунок
    "scrollbar_thumb_hover": "#5a5f67",
    # Меню
    "menu_bg": "#25272b",
    "menu_fg": "#d7d9dd",
    "menu_active_bg": "#2b5d8c",
    "menu_active_fg": "#ffffff",
    "menu_select": "#3d7ab8",           # фон индикатора пункта-галочки
    # Экран
    "screen_bg": "#3b4252",
    # Подсветка строк
    "current_line_bg": "#3a371f",
    "error_line_bg": "#4c2023",
    # Вывод
    "info": "#c8cbd0",
    "success": "#7ec699",
    "warn": "#e5c07b",
    "error": "#e06c75",
    # Байт-код и стек
    "breakpoint": "#e06c75",
    "tree_current_bg": "#453c18",
    "tree_current_fg": "#ffe08a",
    "tree_top_bg": "#24382a",
    "tree_top_fg": "#a9e6b3",
}

#: Рекомендуемый фон холста экрана (тёмный, но не чёрный).
SCREEN_BG: str = PALETTE["screen_bg"]

#: Теги редактора исходника: ``tk.Text.tag_configure``.
EDITOR_TAG_COLORS: dict[str, dict[str, str]] = {
    "current_line": {"background": PALETTE["current_line_bg"]},
    "error_line": {"background": PALETTE["error_line_bg"]},
}

#: Теги панели вывода: ``tk.Text.tag_configure``.
OUTPUT_TAG_COLORS: dict[str, dict[str, str]] = {
    "info": {"foreground": PALETTE["info"]},
    "success": {"foreground": PALETTE["success"]},
    "warn": {"foreground": PALETTE["warn"]},
    "error": {"foreground": PALETTE["error"]},
}

#: Все текстовые теги сразу (редактор + вывод).
TAG_COLORS: dict[str, dict[str, str]] = {**EDITOR_TAG_COLORS, **OUTPUT_TAG_COLORS}

#: Теги таблиц ``ttk.Treeview``.
TREE_TAG_COLORS: dict[str, dict[str, str]] = {
    "current": {
        "background": PALETTE["tree_current_bg"],
        "foreground": PALETTE["tree_current_fg"],
    },
    "breakpoint": {"foreground": PALETTE["breakpoint"]},
    "top": {
        "background": PALETTE["tree_top_bg"],
        "foreground": PALETTE["tree_top_fg"],
    },
}


def apply_dark_theme(root: tk.Tk, style: ttk.Style | None = None) -> None:
    """Применить тёмную тему ко всем виджетам приложения.

    Настраивает ttk-стили (рамки, подписи, кнопки, списки, вкладки,
    панели, прокрутку и т. д.), классические Tk-виджеты через базу
    опций (``Text``, ``Canvas``, ``Menu``) и цвета корневого окна.

    ``style`` можно передать, если ``ttk.Style(root)`` уже создан.
    Повторный вызов безопасен: значения просто задаются заново.

    Цвета тегов не применяются к виджетам автоматически — их нужно
    взять из :data:`TAG_COLORS`, :data:`TREE_TAG_COLORS` и
    :data:`OUTPUT_TAG_COLORS` при создании соответствующего виджета.
    """
    palette = PALETTE
    style = style if style is not None else ttk.Style(root)

    try:
        style.theme_use("clam")
    except tk.TclError:
        # В редкой сборке Tk темы clam может не быть — работаем с текущей.
        pass

    # ------------------------------------------------------------------
    # классические Tk-виджеты: значения по умолчанию для новых виджетов
    # ------------------------------------------------------------------
    root.option_add("*Background", palette["bg"])
    root.option_add("*Foreground", palette["fg"])
    root.option_add("*selectBackground", palette["selection_bg"])
    root.option_add("*selectForeground", palette["selection_fg"])
    root.option_add("*insertBackground", palette["insert"])
    root.option_add("*highlightBackground", palette["bg"])
    root.option_add("*highlightColor", palette["accent"])
    root.option_add("*disabledForeground", palette["fg_disabled"])
    root.option_add("*activeBackground", palette["bg_hover"])
    root.option_add("*activeForeground", palette["fg"])
    root.option_add("*troughColor", palette["scrollbar_bg"])

    # Редактор и вывод.
    for option, value in (
        ("Background", palette["bg_input"]),
        ("Foreground", palette["fg"]),
        ("InsertBackground", palette["insert"]),
        ("SelectBackground", palette["selection_bg"]),
        ("SelectForeground", palette["selection_fg"]),
        ("HighlightBackground", palette["border_light"]),
        ("HighlightColor", palette["accent"]),
        ("InactiveSelectBackground", palette["bg_hover"]),
    ):
        root.option_add(f"*Text*{option}", value)

    # Холст экрана.
    root.option_add("*Canvas*Background", SCREEN_BG)
    root.option_add("*Canvas*HighlightBackground", palette["border_light"])
    root.option_add("*Canvas*HighlightColor", palette["accent"])
    root.option_add("*Canvas*SelectBackground", palette["selection_bg"])
    root.option_add("*Canvas*SelectForeground", palette["selection_fg"])

    # Меню (в том числе строка меню окна).
    root.option_add("*Menu*Background", palette["menu_bg"])
    root.option_add("*Menu*Foreground", palette["menu_fg"])
    root.option_add("*Menu*ActiveBackground", palette["menu_active_bg"])
    root.option_add("*Menu*ActiveForeground", palette["menu_active_fg"])
    root.option_add("*Menu*SelectColor", palette["menu_select"])
    root.option_add("*Menu*BorderWidth", 0)
    root.option_add("*Menu*ActiveBorderWidth", 0)
    root.option_add("*Menu*Relief", "flat")

    # Выпадающий список Combobox (внутри — классический Listbox).
    root.option_add("*Listbox*Background", palette["bg_input"])
    root.option_add("*Listbox*Foreground", palette["fg"])
    root.option_add("*Listbox*SelectBackground", palette["selection_bg"])
    root.option_add("*Listbox*SelectForeground", palette["selection_fg"])
    root.option_add("*Listbox*HighlightBackground", palette["border_light"])
    root.option_add("*Listbox*BorderWidth", 0)

    # Само окно создано раньше темы — красим его явно.
    root.configure(background=palette["bg"])

    # ------------------------------------------------------------------
    # ttk: общая основа
    # ------------------------------------------------------------------
    style.configure(
        ".",
        background=palette["bg"],
        foreground=palette["fg"],
        fieldbackground=palette["bg_input"],
        bordercolor=palette["border_light"],
        lightcolor=palette["bg_toolbar"],
        darkcolor=palette["border"],
        troughcolor=palette["scrollbar_bg"],
        focuscolor=palette["accent"],
        selectbackground=palette["selection_bg"],
        selectforeground=palette["selection_fg"],
        insertcolor=palette["insert"],
        arrowcolor=palette["fg"],
    )

    style.configure("TFrame", background=palette["bg"])
    style.configure("TLabel", background=palette["bg"], foreground=palette["fg"])
    style.configure(
        "Status.TLabel",
        background=palette["bg_toolbar"],
        foreground=palette["fg_muted"],
        padding=(6, 3),
    )

    # ------------------------------------------------------------------
    # кнопки и поля
    # ------------------------------------------------------------------
    style.configure(
        "TButton",
        background=palette["button_bg"],
        foreground=palette["fg"],
        bordercolor=palette["border_light"],
        lightcolor=palette["bg_toolbar"],
        darkcolor=palette["border"],
        focuscolor=palette["accent"],
        relief="flat",
        padding=(10, 4),
    )
    style.map(
        "TButton",
        background=[
            ("disabled", palette["bg_panel"]),
            ("pressed", palette["button_active"]),
            ("active", palette["button_hover"]),
        ],
        foreground=[
            ("disabled", palette["fg_disabled"]),
            ("pressed", palette["accent_fg"]),
        ],
        bordercolor=[("focus", palette["accent"])],
        lightcolor=[
            ("pressed", palette["button_active"]),
            ("active", palette["button_hover"]),
        ],
        darkcolor=[
            ("pressed", palette["button_active"]),
            ("active", palette["button_hover"]),
        ],
    )

    style.configure(
        "TCombobox",
        fieldbackground=palette["bg_input"],
        background=palette["button_bg"],
        foreground=palette["fg"],
        arrowcolor=palette["fg"],
        bordercolor=palette["border_light"],
        lightcolor=palette["bg_input"],
        darkcolor=palette["border"],
        selectbackground=palette["selection_bg"],
        selectforeground=palette["selection_fg"],
        insertcolor=palette["insert"],
        padding=(6, 3),
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("disabled", palette["bg_panel"]),
            ("readonly", palette["bg_input"]),
        ],
        foreground=[
            ("disabled", palette["fg_disabled"]),
            ("readonly", palette["fg"]),
        ],
        background=[
            ("disabled", palette["bg_panel"]),
            ("pressed", palette["button_active"]),
            ("active", palette["button_hover"]),
        ],
        arrowcolor=[
            ("disabled", palette["fg_disabled"]),
            ("active", palette["accent"]),
        ],
        bordercolor=[
            ("focus", palette["accent"]),
            ("readonly", palette["border_light"]),
        ],
    )

    style.configure(
        "TEntry",
        fieldbackground=palette["bg_input"],
        foreground=palette["fg"],
        insertcolor=palette["insert"],
        bordercolor=palette["border_light"],
        lightcolor=palette["bg_input"],
        darkcolor=palette["border"],
        selectbackground=palette["selection_bg"],
        selectforeground=palette["selection_fg"],
        padding=(4, 2),
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", palette["bg_panel"])],
        foreground=[("disabled", palette["fg_disabled"])],
        bordercolor=[("focus", palette["accent"])],
    )

    style.configure(
        "TSpinbox",
        fieldbackground=palette["bg_input"],
        background=palette["button_bg"],
        foreground=palette["fg"],
        arrowcolor=palette["fg"],
        bordercolor=palette["border_light"],
        lightcolor=palette["bg_input"],
        darkcolor=palette["border"],
        insertcolor=palette["insert"],
        padding=(4, 2),
    )
    style.map(
        "TSpinbox",
        fieldbackground=[("disabled", palette["bg_panel"])],
        foreground=[("disabled", palette["fg_disabled"])],
        arrowcolor=[("disabled", palette["fg_disabled"])],
        bordercolor=[("focus", palette["accent"])],
    )

    for name in ("TCheckbutton", "TRadiobutton"):
        style.configure(
            name,
            background=palette["bg"],
            foreground=palette["fg"],
            focuscolor=palette["accent"],
            indicatorbackground=palette["bg_input"],
            indicatorforeground=palette["accent"],
            bordercolor=palette["border_light"],
            lightcolor=palette["bg"],
            darkcolor=palette["border"],
            padding=(2, 2),
        )
        style.map(
            name,
            background=[("active", palette["bg"])],
            foreground=[
                ("disabled", palette["fg_disabled"]),
                ("active", palette["fg"]),
            ],
            indicatorbackground=[
                ("selected", palette["accent"]),
                ("disabled", palette["bg_panel"]),
            ],
            indicatorforeground=[
                ("selected", palette["accent_fg"]),
                ("disabled", palette["fg_disabled"]),
            ],
        )

    # ------------------------------------------------------------------
    # вкладки и панели
    # ------------------------------------------------------------------
    style.configure(
        "TNotebook",
        background=palette["bg"],
        bordercolor=palette["border"],
        lightcolor=palette["bg"],
        darkcolor=palette["border"],
        tabmargins=(2, 4, 2, 0),
    )
    style.configure(
        "TNotebook.Tab",
        background=palette["bg_toolbar"],
        foreground=palette["fg_muted"],
        bordercolor=palette["border"],
        lightcolor=palette["bg_toolbar"],
        darkcolor=palette["border"],
        padding=(12, 5),
    )
    style.map(
        "TNotebook.Tab",
        background=[
            ("selected", palette["bg"]),
            ("active", palette["bg_hover"]),
        ],
        foreground=[
            ("selected", palette["fg"]),
            ("active", palette["fg"]),
        ],
        lightcolor=[("selected", palette["bg"])],
        darkcolor=[("selected", palette["border"])],
    )

    style.configure("TPanedwindow", background=palette["bg"])
    style.configure(
        "Sash",
        background=palette["bg_toolbar"],
        bordercolor=palette["border"],
        lightcolor=palette["bg_toolbar"],
        darkcolor=palette["border"],
        sashthickness=6,
        gripsize=8,
        gripcount=0,
    )

    style.configure(
        "TLabelframe",
        background=palette["bg"],
        foreground=palette["fg_muted"],
        bordercolor=palette["border_light"],
        lightcolor=palette["bg"],
        darkcolor=palette["border"],
    )
    style.configure(
        "TLabelframe.Label",
        background=palette["bg"],
        foreground=palette["fg_muted"],
    )

    # ------------------------------------------------------------------
    # таблицы
    # ------------------------------------------------------------------
    style.configure(
        "Treeview",
        background=palette["tree_bg"],
        fieldbackground=palette["tree_bg"],
        foreground=palette["fg"],
        bordercolor=palette["border"],
        lightcolor=palette["tree_bg"],
        darkcolor=palette["border"],
        insertcolor=palette["insert"],
    )
    style.map(
        "Treeview",
        background=[("selected", palette["selection_bg"])],
        foreground=[("selected", palette["selection_fg"])],
        bordercolor=[("focus", palette["accent"])],
    )
    for heading in ("Heading", "Treeview.Heading"):
        style.configure(
            heading,
            background=palette["heading_bg"],
            foreground=palette["heading_fg"],
            bordercolor=palette["border"],
            lightcolor=palette["heading_bg"],
            darkcolor=palette["border"],
            relief="flat",
            padding=(6, 4),
        )
        style.map(
            heading,
            background=[("active", palette["bg_hover"])],
            foreground=[("active", palette["fg"])],
            relief=[("active", "flat")],
        )

    # ------------------------------------------------------------------
    # прокрутка и разделители
    # ------------------------------------------------------------------
    style.configure(
        "TScrollbar",
        background=palette["scrollbar_thumb"],
        troughcolor=palette["scrollbar_bg"],
        bordercolor=palette["scrollbar_bg"],
        arrowcolor=palette["fg_muted"],
        lightcolor=palette["scrollbar_thumb"],
        darkcolor=palette["scrollbar_bg"],
        gripcount=0,
    )
    style.map(
        "TScrollbar",
        background=[
            ("pressed", palette["accent"]),
            ("active", palette["scrollbar_thumb_hover"]),
        ],
        arrowcolor=[("active", palette["fg"])],
    )

    style.configure(
        "TSeparator",
        background=palette["border_light"],
        bordercolor=palette["border_light"],
    )
