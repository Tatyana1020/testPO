from __future__ import annotations

import ctypes
import os
import sys
import tempfile
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .controller import (
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    DebugSession,
    RenderTask,
    format_instruction,
)
from .examples import EXAMPLES
from .theme import (
    PALETTE,
    SCREEN_BG,
    TAG_COLORS,
    TREE_TAG_COLORS,
    apply_dark_theme,
)

MODE_LABELS = {"Программа": "program", "Выражение": "expression"}
STATUS_LABELS = {
    "ready": "готова",
    "paused": "пауза",
    "running": "выполняется",
    "waiting": "ожидание горутин",
    "waiting_input": "ждёт ввода",
    "finished": "завершено",
    "error": "ошибка",
}

SPEED_OPTIONS = ("Медленно", "Обычно", "Быстро", "Максимум")
# «Максимум» — пачка шагов за один тик; задержка между тиками 0 (без задержки).
MAX_BULK_STEPS = 200
STEPS_PER_TICK = {
    "Медленно": 1,
    "Обычно": 2,
    "Быстро": 15,
    "Максимум": MAX_BULK_STEPS,
}
TICK_DELAY_MS = {"Медленно": 250, "Обычно": 80, "Быстро": 15, "Максимум": 0}

#: Проходы рендера: сначала грубый превью, затем всё мельче.
RENDER_PASSES = (16, 8, 4, 2, 1)
RENDER_DEBOUNCE_MS = 120

PANEL_LABELS: tuple[tuple[str, str], ...] = (
    ("source", "Исходник"),
    ("code", "Байт-код"),
    ("screen", "Экран"),
    ("stack", "Стек"),
    ("goroutines", "Горутины"),
    ("variables", "Переменные"),
    ("output", "Вывод"),
)


def enable_dpi_awareness() -> None:
    """Включить нативное масштабирование Windows до создания Tk-окна.

    Без этого Windows считает приложение DPI-независимым только формально
    и растягивает готовую картинку окна, из-за чего шрифт выглядит мыльным.
    """
    if sys.platform != "win32":
        return
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(1) == 0:
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def apply_tk_scaling(root: tk.Tk) -> None:
    """Согласовать pt-размеры Tk с реальным DPI монитора."""
    if sys.platform != "win32":
        return
    try:
        root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    except tk.TclError:
        pass


def framebuffer_ppm(screen) -> tuple[bytes, int, int, int] | None:
    """Упаковать буфер в PPM (P6), прореживая по страйду прохода.

    Возвращает ``(данные, ширина_выборки, высота_выборки, шаг)`` или
    ``None``, если программа ещё ничего не рисовала пикселями.
    """
    pixels = screen.pixels
    if pixels is None:
        return None
    width, height = screen.width, screen.height
    step = max(1, int(screen.step or 1))
    sample_w = (width + step - 1) // step
    sample_h = (height + step - 1) // step
    if step == 1:
        data = bytes(pixels)
    else:
        # Берём каждый step-й пиксель: для превью это тысячи байт,
        # а не мегабайты полного кадра.
        data = bytearray(sample_w * sample_h * 3)
        for sy in range(sample_h):
            src_row = (sy * step) * width * 3
            dst_row = sy * sample_w * 3
            for sx in range(sample_w):
                src = src_row + (sx * step) * 3
                dst = dst_row + sx * 3
                data[dst : dst + 3] = pixels[src : src + 3]
        data = bytes(data)
    header = f"P6\n{sample_w} {sample_h}\n255\n".encode("ascii")
    return header + data, sample_w, sample_h, step


class App:
    """Tkinter-представление. Вся логика — в DebugSession."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Stack Lang — визуализатор")
        self.root.geometry("1280x820")
        self.root.minsize(900, 600)

        self.session = DebugSession()
        self._after_id: str | None = None
        # Фоновый исполнитель программы: поток, в котором реально идёт
        # выполнение байт-кода (горутины внутри уже живут в своих потоках).
        self._run_thread: threading.Thread | None = None
        self._pause_event = threading.Event()
        # Долгий пиксельный рендер живёт отдельно от пошагового исполнителя.
        self._render_task: RenderTask | None = None
        self._render_after_id: str | None = None
        self._render_passes: list[int] = []
        self._render_index = 0
        self._loading = False
        self._path: Path | None = None
        self._last_status = ""
        self._shown_output = 0
        self._screen_generation = -1
        self._screen_count = 0
        self._screen_auto_show = True
        self._screen_revision = -1
        self._screen_photo: tk.PhotoImage | None = None
        self._screen_scale = 1.0
        self._screen_offset = (0.0, 0.0)
        self._screen_size = (SCREEN_WIDTH, SCREEN_HEIGHT)
        self._screen_last_present = 0.0
        self._resize_after_id: str | None = None
        self._drag_origin: tuple[float, float, float, float, float, float] | None = None
        self._drag_last: tuple[float, float] | None = None
        self._drag_moved = False
        self._drag_cancelled = False
        self._fullscreen = False
        self._saved_panels: dict[str, bool] | None = None
        self._color_cache: dict[str, str] = {}
        self._panels_visible: dict[str, bool] = {}
        self._panel_vars: dict[str, tk.BooleanVar] = {}
        self.view_menu: tk.Menu | None = None

        self.mode_var = tk.StringVar(value="Программа")
        self.speed_var = tk.StringVar(value="Обычно")
        self.example_var = tk.StringVar(value=next(iter(EXAMPLES)))
        self.status_var = tk.StringVar(value="Готово")

        self._setup_style()
        self._build_toolbar()
        self._build_menus()
        self._build_main()
        self._build_output()
        self._build_statusbar()
        self._bind_shortcuts()

        self._load_example(next(iter(EXAMPLES)))
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    # ------------------------------------------------------------------
    # построение интерфейса
    # ------------------------------------------------------------------

    def _setup_style(self) -> None:
        # Тема настраивает и ttk-стили, и базу опций Tk, поэтому её нужно
        # вызвать до создания виджетов.
        apply_dark_theme(self.root)
        style = ttk.Style(self.root)
        line_height = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        style.configure("Treeview", rowheight=line_height + 6)
        style.configure("Status.TLabel", padding=(6, 3))

    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(fill="x")
        self.toolbar = bar

        ttk.Label(bar, text="Режим:").pack(side="left")
        mode = ttk.Combobox(
            bar,
            textvariable=self.mode_var,
            values=("Программа", "Выражение"),
            state="readonly",
            width=12,
        )
        mode.pack(side="left", padx=(4, 12))
        mode.bind("<<ComboboxSelected>>", self._on_mode_changed)

        ttk.Button(bar, text="Компилировать", command=self.compile).pack(
            side="left", padx=2
        )
        ttk.Button(bar, text="Запуск", command=self.run).pack(side="left", padx=2)
        ttk.Button(bar, text="Пауза", command=self.pause).pack(side="left", padx=2)
        ttk.Button(bar, text="Шаг", command=self.step).pack(side="left", padx=2)
        ttk.Button(bar, text="Сброс", command=self.reset).pack(side="left", padx=2)

        ttk.Separator(bar, orient="vertical").pack(
            side="left", fill="y", padx=8, pady=2
        )
        ttk.Label(bar, text="Скорость:").pack(side="left")
        speed = ttk.Combobox(
            bar,
            textvariable=self.speed_var,
            values=SPEED_OPTIONS,
            state="readonly",
            width=12,
        )
        speed.pack(side="left", padx=(4, 12))

        ttk.Label(bar, text="Пример:").pack(side="left")
        example = ttk.Combobox(
            bar,
            textvariable=self.example_var,
            values=tuple(EXAMPLES),
            state="readonly",
            width=18,
        )
        example.pack(side="left", padx=4)
        example.bind("<<ComboboxSelected>>", self._on_example_changed)

        ttk.Button(bar, text="Открыть", command=self.open_file).pack(
            side="right", padx=2
        )
        ttk.Button(bar, text="Сохранить", command=self.save_file).pack(
            side="right", padx=2
        )

    def _build_menus(self) -> None:
        """Меню «Вид»: показывать/скрывать панели визуализатора."""
        menu = tk.Menu(self.root, tearoff=0)
        for key, label in PANEL_LABELS:
            var = tk.BooleanVar(value=True)
            self._panel_vars[key] = var
            self._panels_visible[key] = True
            menu.add_checkbutton(
                label=label,
                variable=var,
                command=lambda panel=key, *args: self._toggle_panel(panel),
            )
        self.view_menu = menu
        self.root.config(menu=self.view_menu)

    def _toggle_panel(self, key: str) -> None:
        visible = self._panel_vars[key].get()
        self._set_panel_visible(key, visible)

    def _set_panel_visible(self, key: str, visible: bool) -> None:
        """Показать или скрыть панель визуализатора."""
        self._panels_visible[key] = visible
        var = self._panel_vars.get(key)
        if var is not None:
            var.set(visible)
        if key == "source":
            self._pack_into_parent(
                self.editor_frame, visible, fill="both", expand=True
            )
        elif key == "output":
            self._pack_into_parent(
                self.output_frame, visible, fill="both", padx=8, pady=(0, 4)
            )
        elif key in ("stack", "goroutines", "variables"):
            self._pack_into_parent(
                self._panels_frames[key],
                visible,
                fill="y",
                expand=True,
                side="left",
            )
        elif key == "code":
            self._set_tab_visible(self.code_frame, "Байт-код", visible)
        elif key == "screen":
            self._set_tab_visible(self.screen_tab, "Экран", visible)

    def _pack_into_parent(self, widget, visible: bool, **options) -> None:
        if visible:
            widget.pack(**options)
        else:
            widget.pack_forget()

    def _set_tab_visible(self, frame, text: str, visible: bool) -> None:
        """Показать или скрыть вкладку ноутбука «Экран»/«Байт-код»."""
        if visible:
            self.view_tabs.add(frame, text=text)
        else:
            self.view_tabs.forget(frame)

    def _build_main(self) -> None:
        main = ttk.Panedwindow(self.root, orient="horizontal")
        main.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self.main_panes = main

        left = ttk.Frame(main)
        main.add(left, weight=3)
        self.left_pane = left

        ttk.Label(left, text="Исходник").pack(anchor="w")
        editor_frame = ttk.Frame(left)
        editor_frame.pack(fill="both", expand=True)
        self.editor_frame = editor_frame
        self.editor = tk.Text(
            editor_frame,
            wrap="none",
            undo=True,
            font=("Consolas", 11),
            padx=8,
            pady=6,
        )
        editor_scroll = ttk.Scrollbar(
            editor_frame, orient="vertical", command=self.editor.yview
        )
        self.editor.configure(yscrollcommand=editor_scroll.set)
        self.editor.pack(side="left", fill="both", expand=True)
        editor_scroll.pack(side="right", fill="y")
        for tag, options in TAG_COLORS.items():
            self.editor.tag_configure(tag, **options)
        self.editor.bind("<<Modified>>", self._on_source_modified)

        right = ttk.Panedwindow(main, orient="vertical")
        main.add(right, weight=4)
        self.right_panes = right

        self.view_tabs = ttk.Notebook(right)
        right.add(self.view_tabs, weight=3)
        self.screen_tab_index = 1

        code_frame = ttk.Frame(self.view_tabs)
        self.view_tabs.add(code_frame, text="Байт-код")
        self.code_frame = code_frame
        self.code_tree = ttk.Treeview(
            code_frame,
            columns=("pc", "op", "arg", "line"),
            show="headings",
            selectmode="browse",
        )
        for column, title, width, anchor in (
            ("pc", "PC", 60, "e"),
            ("op", "Операция", 110, "w"),
            ("arg", "Аргумент", 180, "w"),
            ("line", "Строка", 70, "e"),
        ):
            self.code_tree.heading(column, text=title)
            self.code_tree.column(column, width=width, anchor=anchor, stretch=False)
        code_scroll = ttk.Scrollbar(
            code_frame, orient="vertical", command=self.code_tree.yview
        )
        self.code_tree.configure(yscrollcommand=code_scroll.set)
        self.code_tree.pack(side="left", fill="both", expand=True)
        code_scroll.pack(side="right", fill="y")
        self.code_tree.tag_configure("current", **TREE_TAG_COLORS["current"])
        self.code_tree.tag_configure(
            "breakpoint", **TREE_TAG_COLORS["breakpoint"]
        )
        self.code_tree.bind("<Double-1>", self._toggle_breakpoint)
        self.code_tree.bind("<<TreeviewSelect>>", self._on_code_select)

        self.screen_tab = ttk.Frame(self.view_tabs)
        self.view_tabs.add(self.screen_tab, text="Экран")
        self._build_screen(self.screen_tab)

        bottom = ttk.Frame(right)
        right.add(bottom, weight=2)
        self.bottom_pane = bottom

        stack_frame = ttk.LabelFrame(bottom, text="Стек (вершина сверху)")
        stack_frame.pack(fill="y", expand=True, side="left")
        self.stack_frame = stack_frame
        self.stack_tree = ttk.Treeview(
            stack_frame,
            columns=("index", "value"),
            show="headings",
        )
        self.stack_tree.heading("index", text="Индекс")
        self.stack_tree.heading("value", text="Значение")
        self.stack_tree.column("index", width=70, anchor="e", stretch=False)
        self.stack_tree.column("value", width=150, anchor="w")
        stack_scroll = ttk.Scrollbar(
            stack_frame, orient="vertical", command=self.stack_tree.yview
        )
        self.stack_tree.configure(yscrollcommand=stack_scroll.set)
        self.stack_tree.pack(side="left", fill="both", expand=True)
        stack_scroll.pack(side="right", fill="y")
        self.stack_tree.tag_configure("top", **TREE_TAG_COLORS["top"])

        goroutines_frame = ttk.LabelFrame(bottom, text="Горутины")
        goroutines_frame.pack(fill="y", expand=True, side="left")
        self.goroutines_frame = goroutines_frame
        self.goroutines_tree = ttk.Treeview(
            goroutines_frame,
            columns=("name", "status", "steps"),
            show="headings",
        )
        self.goroutines_tree.heading("name", text="Имя")
        self.goroutines_tree.heading("status", text="Состояние")
        self.goroutines_tree.heading("steps", text="Шагов")
        self.goroutines_tree.column("name", width=110, anchor="w")
        self.goroutines_tree.column("status", width=110, anchor="w")
        self.goroutines_tree.column("steps", width=60, anchor="e", stretch=False)
        goroutines_scroll = ttk.Scrollbar(
            goroutines_frame, orient="vertical", command=self.goroutines_tree.yview
        )
        self.goroutines_tree.configure(yscrollcommand=goroutines_scroll.set)
        self.goroutines_tree.pack(side="left", fill="both", expand=True)
        goroutines_scroll.pack(side="right", fill="y")

        variables_frame = ttk.LabelFrame(bottom, text="Переменные")
        variables_frame.pack(fill="y", expand=True, side="left")
        self.variables_frame = variables_frame
        self.variables_tree = ttk.Treeview(
            variables_frame,
            columns=("name", "type", "value"),
            show="headings",
        )
        self.variables_tree.heading("name", text="Имя")
        self.variables_tree.heading("type", text="Тип")
        self.variables_tree.heading("value", text="Значение")
        self.variables_tree.column("name", width=120, anchor="w")
        self.variables_tree.column("type", width=70, anchor="w")
        self.variables_tree.column("value", width=150, anchor="w")
        variables_scroll = ttk.Scrollbar(
            variables_frame, orient="vertical", command=self.variables_tree.yview
        )
        self.variables_tree.configure(yscrollcommand=variables_scroll.set)
        self.variables_tree.pack(side="left", fill="both", expand=True)
        variables_scroll.pack(side="right", fill="y")

        self._panels_frames = {
            "stack": stack_frame,
            "goroutines": goroutines_frame,
            "variables": variables_frame,
        }

    def _build_screen(self, parent: ttk.Frame) -> None:
        hint = ttk.Label(
            parent,
            text=(
                f"{SCREEN_WIDTH}×{SCREEN_HEIGHT}, (0,0) — левый верхний угол\n"
                "Колесо — зум у курсора, ЛКМ — панорама, клик — точка, "
                "сдвиг, +/- — зум, R/Home — сброс, F11 — полный экран"
            ),
            anchor="w",
            justify="left",
            font=("TkDefaultFont", 8),
            wraplength=620,
        )
        hint.pack(side="bottom", fill="x", pady=(2, 0))
        self.screen_hint = hint
        self.screen_canvas = tk.Canvas(
            parent,
            background=SCREEN_BG,
            highlightthickness=1,
            highlightbackground=PALETTE["border_light"],
            takefocus=True,
        )
        self.screen_canvas.pack(fill="both", expand=True, pady=(2, 4))
        self.screen_canvas.bind("<Configure>", self._on_screen_resize)
        # Навигация живёт только на канвасе: иначе WASD в редакторе двигал
        # бы картинку вместо ввода текста.
        self.screen_canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.screen_canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.screen_canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.screen_canvas.bind("<Button-4>", self._on_mouse_wheel)
        self.screen_canvas.bind("<Button-5>", self._on_mouse_wheel)
        self.screen_canvas.bind("<MouseWheel>", self._on_mouse_wheel)
        self.screen_canvas.bind("<KeyPress>", self._on_canvas_key)

    def _build_output(self) -> None:
        frame = ttk.LabelFrame(self.root, text="Вывод")
        frame.pack(fill="both", padx=8, pady=(0, 4))
        self.output_frame = frame
        self.output = tk.Text(
            frame,
            height=7,
            wrap="word",
            state="disabled",
            font=("Consolas", 10),
            padx=6,
            pady=4,
        )
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.output.yview)
        self.output.configure(yscrollcommand=scroll.set)
        self.output.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.output.tag_configure("info", **TAG_COLORS["info"])
        self.output.tag_configure("success", **TAG_COLORS["success"])
        self.output.tag_configure("warn", **TAG_COLORS["warn"])
        self.output.tag_configure("error", **TAG_COLORS["error"])

    def _build_statusbar(self) -> None:
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", side="bottom")
        self.statusbar = bar
        ttk.Label(
            bar, textvariable=self.status_var, style="Status.TLabel", anchor="w"
        ).pack(fill="x")

    def _bind_shortcuts(self) -> None:
        self.root.bind("<F5>", lambda _event: self.run())
        self.root.bind("<F6>", lambda _event: self.pause())
        self.root.bind("<F10>", lambda _event: self.step())
        self.root.bind("<Control-Return>", lambda _event: self.compile())
        self.root.bind("<Control-r>", lambda _event: self.reset())
        self.root.bind("<F11>", lambda _event: self._toggle_fullscreen())
        self.root.bind("<Escape>", lambda _event: self._on_escape())

    # ------------------------------------------------------------------
    # навигация по Мандельброту
    # ------------------------------------------------------------------

    def _is_pixel_program(self) -> bool:
        code = self.session.code
        if not code:
            return False
        return any(
            instruction[0] == "DRAW" and instruction[1] in ("screen", "pixel")
            for instruction in code
        )

    def _canvas_geometry(self) -> tuple[int, int, float, float, float]:
        """Размер логического экрана, масштаб и смещение картинки."""
        width, height = self._screen_size
        if self._screen_photo is not None:
            return (
                width,
                height,
                self._screen_scale,
                self._screen_offset[0],
                self._screen_offset[1],
            )
        canvas_w = max(1, self.screen_canvas.winfo_width())
        canvas_h = max(1, self.screen_canvas.winfo_height())
        scale = min(canvas_w / width, canvas_h / height)
        if scale <= 0:
            scale = 1.0
        return (
            width,
            height,
            scale,
            (canvas_w - width * scale) / 2,
            (canvas_h - height * scale) / 2,
        )

    def _screen_to_complex(self, x: float, y: float) -> tuple[float, float]:
        width, height, scale, offset_x, offset_y = self._canvas_geometry()
        sx = (x - offset_x) / scale
        sy = (y - offset_y) / scale
        sx = min(max(sx, 0.0), float(width))
        sy = min(max(sy, 0.0), float(height))
        view = self.session.view
        return (
            view.xmin + sx / width * view.width,
            view.ymin + sy / height * view.height,
        )

    def _zoom_at(self, x: float, y: float, factor: float) -> None:
        if not self._is_pixel_program():
            return
        width, height, scale, offset_x, offset_y = self._canvas_geometry()
        sx = min(max((x - offset_x) / scale, 0.0), float(width))
        sy = min(max((y - offset_y) / scale, 0.0), float(height))
        view = self.session.view
        cx = view.xmin + sx / width * view.width
        cy = view.ymin + sy / height * view.height
        new_width = view.width / factor
        new_height = view.height / factor
        if new_width < 1e-12 or new_height < 1e-12:
            return
        # Не даём бесконечно отдаляться: огромное окно бессмысленно.
        if new_width * new_height > 1e6:
            return
        view.xmin = cx - sx / width * new_width
        view.xmax = view.xmin + new_width
        view.ymin = cy - sy / height * new_height
        view.ymax = view.ymin + new_height
        view.zoom = max(1e-9, min(view.zoom * factor, 1e12))
        self._log(
            f"Зум ×{factor:.3g}: ширина вида {new_width:.3g}", "info"
        )
        self._schedule_render()

    def _pan_view(self, fx: float, fy: float) -> None:
        """Сдвинуть вид на долю его ширины/высоты."""
        if not self._is_pixel_program():
            return
        view = self.session.view
        dx = view.width * fx
        dy = view.height * fy
        view.xmin += dx
        view.xmax += dx
        view.ymin += dy
        view.ymax += dy
        self._schedule_render()

    def _reset_view(self) -> None:
        if self._session_view_is_default():
            return
        self.session.reset_view()
        self._log("Вид сброшен", "info")
        self._schedule_render()

    def _session_view_is_default(self) -> bool:
        view = self.session.view
        return (
            abs(view.xmin + 2.0) < 1e-12
            and abs(view.ymin + 1.2) < 1e-12
            and abs(view.xmax - 1.0) < 1e-12
            and abs(view.ymax - 1.2) < 1e-12
            and abs(view.zoom - 1.0) < 1e-12
            and not self.session.pointer.ready
        )

    def _program_uses_clicks(self) -> bool:
        code = self.session.code
        if not code:
            return False
        return any(
            instruction[0] == "CALL"
            and instruction[1] in ("click_x", "click_y", "click_ready")
            for instruction in code
        )

    def _handle_pick(self, x: float, y: float) -> None:
        """Воспринимаем клик как выбор точки на комплексной плоскости."""
        if not self._is_pixel_program() or not self._program_uses_clicks():
            return
        width, height, scale, offset_x, offset_y = self._canvas_geometry()
        # Клик только из области самого изображения, а не из межпиксельных
        # полей вокруг него.
        if not (
            offset_x <= x < offset_x + width * scale
            and offset_y <= y < offset_y + height * scale
        ):
            return
        cx, cy = self._screen_to_complex(x, y)
        self.session.pointer.set(cx, cy)
        self._log(
            f"Точка клика: ({cx:.4g}, {cy:+.4g})", "info"
        )
        self._schedule_render()

    def _on_canvas_press(self, event) -> str:
        self.screen_canvas.focus_set()
        if not self._is_pixel_program():
            return "break"
        view = self.session.view
        self._drag_origin = (
            event.x,
            event.y,
            view.xmin,
            view.ymin,
            view.xmax,
            view.ymax,
        )
        self._drag_last = (event.x, event.y)
        self._drag_moved = False
        self._drag_cancelled = False
        self.screen_canvas.configure(cursor="fleur")
        return "break"

    def _on_canvas_drag(self, event) -> str:
        if self._drag_origin is None or self._drag_last is None:
            return "break"
        last_x, last_y = self._drag_last
        dx = event.x - last_x
        dy = event.y - last_y
        if abs(dx) + abs(dy) >= 2:
            self._drag_moved = True
            # Перетаскивание меняет вид: останавливаем идущий проход.
            if not self._drag_cancelled:
                self._cancel_render()
                self._drag_cancelled = True
        if dx or dy:
            self.screen_canvas.move("framebuffer", dx, dy)
            self.screen_canvas.move("drawing", dx, dy)
        self._drag_last = (event.x, event.y)
        return "break"

    def _on_canvas_release(self, event) -> str:
        self.screen_canvas.configure(cursor="")
        origin = self._drag_origin
        self._drag_origin = None
        self._drag_last = None
        if origin is None:
            return "break"
        start_x, start_y, xmin, ymin, xmax, ymax = origin
        dx = event.x - start_x
        dy = event.y - start_y
        if abs(dx) < 2 and abs(dy) < 2:
            # Клик без перетаскивания — выбор точки.
            self._handle_pick(event.x, event.y)
            return "break"
        width, height, scale, _offset_x, _offset_y = self._canvas_geometry()
        units_x = (xmax - xmin) / width
        units_y = (ymax - ymin) / height
        view = self.session.view
        view.xmin = xmin - dx / scale * units_x
        view.xmax = xmax - dx / scale * units_x
        view.ymin = ymin - dy / scale * units_y
        view.ymax = ymax - dy / scale * units_y
        self._schedule_render()
        return "break"

    def _on_mouse_wheel(self, event) -> str:
        if not self._is_pixel_program():
            return "break"
        number = getattr(event, "num", None)
        if number == 4:
            factor = 1.25
        elif number == 5:
            factor = 1 / 1.25
        else:
            factor = 1.25 if getattr(event, "delta", 0) > 0 else 1 / 1.25
        self._zoom_at(event.x, event.y, factor)
        return "break"

    def _on_canvas_key(self, event) -> str | None:
        if not self._is_pixel_program():
            return None
        key = event.keysym.lower()
        if key in ("w", "up"):
            self._pan_view(0.0, -0.1)
        elif key in ("s", "down"):
            self._pan_view(0.0, 0.1)
        elif key in ("a", "left"):
            self._pan_view(-0.1, 0.0)
        elif key in ("d", "right"):
            self._pan_view(0.1, 0.0)
        elif key in ("plus", "equal", "kp_add"):
            cw = self.screen_canvas.winfo_width() / 2
            ch = self.screen_canvas.winfo_height() / 2
            self._zoom_at(cw, ch, 1.25)
        elif key in ("minus", "underscore", "kp_subtract"):
            cw = self.screen_canvas.winfo_width() / 2
            ch = self.screen_canvas.winfo_height() / 2
            self._zoom_at(cw, ch, 1 / 1.25)
        elif key in ("r", "home"):
            self._reset_view()
        else:
            return None
        return "break"

    # ------------------------------------------------------------------
    # полноэкранный канвас
    # ------------------------------------------------------------------

    def _toggle_fullscreen(self) -> str:
        if self._fullscreen:
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()
        return "break"

    def _enter_fullscreen(self) -> None:
        if self._fullscreen:
            return
        self._saved_panels = dict(self._panels_visible)
        self._fullscreen = True
        self.toolbar.pack_forget()
        self.statusbar.pack_forget()
        try:
            self.main_panes.forget(self.left_pane)
        except tk.TclError:
            pass
        try:
            self.right_panes.forget(self.bottom_pane)
        except tk.TclError:
            pass
        for key, _label in PANEL_LABELS:
            self._set_panel_visible(key, key == "screen")
        self.view_tabs.select(self.screen_tab)
        try:
            self.root.attributes("-fullscreen", True)
        except tk.TclError:
            pass
        self.root.after(60, self._refresh_after_geometry)
        self.screen_canvas.focus_set()

    def _exit_fullscreen(self) -> None:
        if not self._fullscreen:
            return
        self._fullscreen = False
        try:
            self.root.attributes("-fullscreen", False)
        except tk.TclError:
            pass
        self.main_panes.forget(self.right_panes)
        self.main_panes.add(self.left_pane, weight=3)
        self.main_panes.add(self.right_panes, weight=4)
        self.right_panes.add(self.bottom_pane, weight=2)
        self.toolbar.pack(fill="x", before=self.main_panes)
        self.statusbar.pack(fill="x", side="bottom")
        saved = self._saved_panels or {}
        for key, _label in PANEL_LABELS:
            self._set_panel_visible(key, saved.get(key, True))
        self._saved_panels = None
        self.root.after(60, self._refresh_after_geometry)

    def _refresh_after_geometry(self) -> None:
        self._screen_generation = -1
        self._screen_revision = -1
        self._screen_last_present = 0.0
        self._refresh_screen()

    def _on_escape(self) -> str:
        if self._fullscreen:
            self._exit_fullscreen()
        return "break"

    # ------------------------------------------------------------------
    # конвейер рендера
    # ------------------------------------------------------------------

    def _schedule_render(self, delay_ms: int = RENDER_DEBOUNCE_MS) -> None:
        """Перезапустить рендер после навигации, погасив старый проход."""
        if not self._is_pixel_program():
            return
        self._cancel_render()
        self._render_after_id = self.root.after(delay_ms, self._start_render_preview)

    def _cancel_render(self) -> None:
        if self._render_after_id is not None:
            self.root.after_cancel(self._render_after_id)
            self._render_after_id = None
        task = self._render_task
        self._render_task = None
        if task is not None:
            task.cancel()

    def _start_render_preview(self) -> None:
        self._render_after_id = None
        if not self._ensure_compiled() or self.session.machine is None:
            return
        if not self._is_pixel_program():
            return
        self._cancel_render()
        self._screen_auto_show = True
        self._render_passes = list(RENDER_PASSES)
        self._render_index = 0
        self._log(
            f"Рендер {self.session.screen.width}×{self.session.screen.height}: "
            f"шаги {', '.join(str(step) for step in self._render_passes)}",
            "info",
        )
        self._start_render_pass()

    def _start_render_pass(self) -> None:
        if self._render_index >= len(self._render_passes):
            return
        step = self._render_passes[self._render_index]
        task = RenderTask(
            self.session,
            step=step,
            preserve=self._render_index > 0,
        )
        self._render_task = task
        task.start()
        self._log(f"Проход: шаг {step}", "info")
        self.root.after(100, lambda: self._poll_render(task))

    def _poll_render(self, task: RenderTask | None = None) -> None:
        if task is None:
            task = self._render_task
        if task is None or task is not self._render_task:
            return
        self._refresh_screen()
        self._update_status()
        if not task.done:
            self.root.after(100, lambda: self._poll_render(task))
            return
        self._render_task = None
        if task.cancelled:
            return
        if task.error:
            self._log(f"Рендер: {task.error}", "error")
            return
        self._screen_revision = -1
        self._screen_last_present = 0.0
        self._refresh_screen()
        if self._render_index + 1 < len(self._render_passes):
            self._render_index += 1
            self._start_render_pass()
        else:
            self._log(
                f"Рендер завершён: {self.session.screen.width}×"
                f"{self.session.screen.height}, шагов {task.steps}",
                "success",
            )

    # ------------------------------------------------------------------
    # действия
    # ------------------------------------------------------------------

    def compile(self) -> None:
        self._stop_timer()
        self._pause_event.set()
        self._cancel_render()
        self._sync_source()
        self._clear_output()
        self._clear_highlights()
        self._last_status = ""
        self._screen_auto_show = True
        if self.session.compile():
            count = len(self.session.code or [])
            self._log(f"Скомпилировано инструкций: {count}", "success")
        else:
            self._show_error()
        self._refresh()

    def run(self) -> None:
        if self._after_id is not None:
            self.pause()
            return
        if not self._ensure_compiled():
            return
        if self._is_pixel_program():
            self._clear_output()
            self._log("Запуск рендера", "info")
            self._start_render_preview()
            return
        if self.session.machine is None:
            return
        if self.session.machine.status in ("finished", "error"):
            self.session.reset()
        elif self.session.machine.status == "ready":
            # Запуск после остановки на начальной точке — это новый запуск.
            self._screen_auto_show = True
        self._clear_output()
        self._log("Запуск", "info")
        self.session.resume()
        self._last_status = ""
        self._stop_timer()
        self._after_id = self.root.after(self._tick_delay(), self._tick)

    def run_thread(self) -> threading.Thread:
        """Запустить выполнение программы в фоновом потоке."""
        self._pause_event.clear()
        thread = threading.Thread(target=self._run_worker, daemon=True)
        self._run_thread = thread
        thread.start()
        return thread

    def pause(self) -> None:
        if self._after_id is not None:
            self._stop_timer()
        # Останавливаем и фоновый исполнитель, и долгий рендер.
        self._cancel_render()
        # Останавливаем фоновый исполнитель: он выйдет из цикла на
        # следующей проверке и переведёт машину в паузу.
        self._pause_event.set()
        machine = self.session.machine
        if machine is not None and machine.status in ("running", "ready"):
            machine.status = "paused"
        self._log("Пауза", "warn")
        self._refresh()

    def step(self) -> None:
        self._stop_timer()
        # Ручной шаг — тоже управление исполнителем: фоновый цикл должен
        # остановиться, иначе он может продолжить выполнение параллельно.
        self._pause_event.set()
        if not self._ensure_compiled() or self.session.machine is None:
            return
        if self.session.machine.status in ("finished", "error"):
            self.session.reset()
            self._last_status = ""
        self.session.step()
        self._refresh()
        if self.session.status == "error":
            self._show_error()
            return
        if self.session.waiting_for_input:
            if self._request_input():
                self.session.step()
                self._refresh()
            if self.session.status == "error":
                self._show_error()
                return
            self._announce_if_finished()
            return
        self._announce_if_finished()

    def _request_input(self) -> bool:
        """Спросить строку для ``input()``; False — пользователь отменил."""
        if not self.session.waiting_for_input:
            return True
        prompt = self.session.input_prompt or "Введите строку:"
        value = simpledialog.askstring("Ввод", prompt, parent=self.root)
        if value is None:
            self._log("Ввод отменён", "warn")
            return False
        self._log(f"> {value}", "info")
        return self.session.provide_input(value)

    def reset(self) -> None:
        self._stop_timer()
        self._pause_event.set()
        self._cancel_render()
        self._screen_auto_show = True
        if self.session.machine is None:
            self.compile()
            return
        self.session.reset()
        self.session.reset_view()
        self._clear_output()
        self._log("Сброс", "info")
        self._last_status = ""
        self._refresh()
        if self._is_pixel_program():
            self._start_render_preview()

    def _tick(self) -> None:
        self._after_id = None
        thread = self._run_thread
        if thread is not None and thread.is_alive():
            # Программа выполняется в фоне — но всё равно обновляем UI,
            # чтобы видеть изменения в реальном времени.
            self._refresh()
            self._after_id = self.root.after(self._tick_delay(), self._tick)
            return
        self._run_thread = None
        self._on_run_thread_done()

    def _on_run_thread_done(self) -> None:
        """Фоновый поток завершил работу (или остановился): обновляем UI."""
        machine = self.session.machine
        if machine is not None and self.session.at_breakpoint():
            self._log(
                f"Остановка: точка останова PC {machine.pc}", "warn"
            )
        self._refresh()
        if self.session.status == "error":
            self._show_error()
            return
        if self.session.waiting_for_input:
            if self._request_input():
                self.run_thread()
                self._after_id = self.root.after(self._tick_delay(), self._tick)
            return
        # Для нормального выполнения: запускаем поток, он выполнит программу
        # до конца/паузы, затемGUI обновится.
        self.run_thread()
        self._after_id = self.root.after(self._tick_delay(), self._tick)

    def _run_worker(self) -> None:
        """Фоновый исполнитель программы: шагает машину в своём потоке.

        Цикл читает состояние ``DebugSession`` и выполняет инструкции,
        пока не завершится программа, не остановится на паузе/брейкпоинте
        или не дождётся ввода. UI при этом не блокируется: Tk-движок
        обслуживает ``after``-тики, а этот поток — тяжёлую работу.
        """
        session = self.session
        try:
            while True:
                machine = session.machine
                if machine is None or machine.status in ("finished", "error"):
                    return
                if self._pause_event.is_set():
                    machine.status = "paused"
                    return
                if session.at_breakpoint():
                    machine.status = "paused"
                    return
                waiter = machine.input_waiter()
                if (
                    waiter is not None
                    and not waiter.input_lines
                    and waiter.input_provider is None
                ):
                    machine.status = "waiting_input"
                    return
                machine.status = "running"
                if not session.step():
                    return
                time.sleep(self._current_step_delay())
        except Exception:
            # Исключения фиксирует сама машина через ``_fail``; здесь —
            # защита фонового потока от неожиданного падения.
            return

    def _current_step_delay(self) -> float:
        """Задержка между шагами в зависимости от выбранной скорости."""
        return TICK_DELAY_MS.get(self.speed_var.get(), 80) / 1000.0

    def _ensure_compiled(self) -> bool:
        self._sync_source()
        if not self.session.ensure_compiled():
            self._clear_output()
            self._show_error()
            self._refresh()
            return False
        return True

    def _steps_per_tick(self) -> int:
        return STEPS_PER_TICK.get(self.speed_var.get(), 2)

    def _tick_delay(self) -> int:
        return TICK_DELAY_MS.get(self.speed_var.get(), 80)

    def _announce_if_finished(self) -> None:
        if self.session.machine is None:
            return
        if self.session.machine.status != "finished":
            return
        if self._last_status == "finished":
            return
        self._last_status = "finished"
        if self.session.mode == "expression":
            self._log(f"Результат: {self.session.machine.result}", "success")
        else:
            variables = self.session.snapshot()["variables"]
            rendered = ", ".join(f"{k}={v}" for k, v in sorted(variables.items()))
            self._log(f"Переменные: {rendered or 'нет'}", "success")

    def _show_error(self) -> None:
        message = self.session.error
        if message:
            self._log(message, "error")
            self._highlight_error(self.session.error_line)

    # ------------------------------------------------------------------
    # обновление представления
    # ------------------------------------------------------------------

    def _refresh(self) -> None:
        self._flush_output()
        self._refresh_code()
        self._refresh_screen()
        self._refresh_stack()
        self._refresh_variables()
        self._refresh_goroutines()
        self._update_status()
        line = self.session.current_line()
        if self.session.status != "error":
            self._highlight_source_line(line)

    def _refresh_code(self) -> None:
        self.code_tree.delete(*self.code_tree.get_children())
        code = self.session.code or []
        lines = self.session.lines
        current = self.session.machine.pc if self.session.machine else None
        for pc, instruction in enumerate(code):
            op, *args = instruction
            rendered = " ".join(str(arg) for arg in args)
            tags = []
            if pc in self.session.breakpoints:
                tags.append("breakpoint")
            if current is not None and pc == current:
                tags.append("current")
            line = lines[pc] if pc < len(lines) else ""
            self.code_tree.insert(
                "",
                "end",
                iid=str(pc),
                values=(pc, op, rendered, line),
                tags=tuple(tags),
            )
        if current is not None and 0 <= current < len(code):
            self.code_tree.see(str(current))

    def _refresh_screen(self) -> None:
        """Обновить пиксельный буфер и векторные команды на холсте."""
        screen_changed = self._refresh_framebuffer()
        generation, count = self.session.drawings_revision
        if (
            generation != self._screen_generation
            or count < self._screen_count
        ):
            # Полная перерисовка: новый запуск, сброс машины или resize.
            self._screen_generation = generation
            self._screen_count = count
            self._render_drawings(self.session.drawings, reset=True)
            if screen_changed and self._screen_auto_show:
                self._show_screen_tab()
            return
        if count != self._screen_count:
            drawings = self.session.drawings
            pending = drawings[self._screen_count :]
            self._screen_count = count
            self._render_drawings(pending, reset=False)
            if self._screen_auto_show:
                self._show_screen_tab()
        if screen_changed:
            # Геометрия картинки могла измениться — выравниваем оверлей.
            self._render_drawings(self.session.drawings, reset=True)
            if self._screen_auto_show and self.session.screen.pixels is not None:
                self._show_screen_tab()

    def _refresh_framebuffer(self) -> bool:
        """Показать буфер, если он изменился. Во время прохода — не чаще 3 Гц."""
        screen = self.session.screen
        revision = screen.revision
        if revision == self._screen_revision:
            return False
        now = time.monotonic()
        if (
            self._render_task is not None
            and now - self._screen_last_present < 0.3
        ):
            return False
        self._screen_revision = revision
        self._screen_last_present = now
        self._present_framebuffer()
        return True

    def _present_framebuffer(self) -> None:
        """Собрать PPM из буфера и показать его одной картинкой Canvas."""
        screen = self.session.screen
        packed = framebuffer_ppm(screen)
        if packed is None:
            self._screen_photo = None
            self.screen_canvas.delete("framebuffer")
            return
        ppm, _sample_w, _sample_h, step = packed
        width, height = screen.width, screen.height
        # PPM в data= через tkinter теряет бинарные байты, поэтому файл:
        # PhotoImage(file=...) надёжнее для PPM.
        image = None
        temp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".ppm", delete=False) as f:
                f.write(ppm)
                temp_path = f.name
            image = tk.PhotoImage(file=temp_path)
            if step > 1:
                image = image.zoom(step)
        except (tk.TclError, OSError):
            return
        finally:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

        canvas_w = max(1, self.screen_canvas.winfo_width())
        canvas_h = max(1, self.screen_canvas.winfo_height())
        fit = min(canvas_w / image.width(), canvas_h / image.height())
        if fit >= 1.0:
            factor = max(1, int(fit))
            if factor > 1:
                image = image.zoom(factor)
            scale = float(factor)
        else:
            # Подбираем простую дробь p/q, близкую к нужному уменьшению:
            # subsample(q) + zoom(p) даёт почти точное попадание в холст
            # без медленного попиксельного пересчёта.
            best_p, best_q, best_error = 1, 1, abs(1.0 - fit)
            for q in range(2, 17):
                p = max(1, int(round(fit * q)))
                if p >= q:
                    continue
                error = abs(p / q - fit)
                if error < best_error:
                    best_p, best_q, best_error = p, q, error
            if best_q > 1:
                image = image.subsample(best_q)
            if best_p > 1:
                image = image.zoom(best_p)
            scale = best_p / best_q
        offset_x = (canvas_w - image.width()) / 2
        offset_y = (canvas_h - image.height()) / 2

        self._screen_size = (width, height)
        self._screen_scale = scale
        self._screen_offset = (offset_x, offset_y)
        self.screen_canvas.delete("framebuffer")
        self.screen_canvas.create_image(
            offset_x,
            offset_y,
            image=image,
            anchor="nw",
            tags="framebuffer",
        )
        self.screen_canvas.tag_lower("framebuffer")
        self._screen_photo = image
        self.screen_hint.configure(
            text=(
                f"{width}×{height}, (0,0) — левый верхний угол\n"
                "Колесо — зум у курсора, ЛКМ — панорама, клик — точка, "
                "сдвиг, +/- — зум, R/Home — сброс, F11 — полный экран"
            )
        )

    def _show_screen_tab(self) -> None:
        """Показать холст при первом рисунке нового запуска."""
        if not self._panels_visible.get("screen", True):
            # Вкладка скрыта через меню «Вид» — не переключаем её обратно.
            return
        self._screen_auto_show = False
        if self.view_tabs.select() != str(self.screen_tab):
            self.view_tabs.select(self.screen_tab)

    def _on_screen_resize(self, _event=None) -> None:
        # Configure приходит на каждый пиксель при перетаскивании саша;
        # пересобирать мегабайтную картинку каждый раз незачем.
        if self._resize_after_id is not None:
            self.root.after_cancel(self._resize_after_id)
        self._resize_after_id = self.root.after(80, self._apply_screen_resize)

    def _apply_screen_resize(self) -> None:
        self._resize_after_id = None
        self._screen_generation = -1
        self._screen_revision = -1
        self._screen_last_present = 0.0
        self._refresh_screen()

    def _resolve_color(self, color: str) -> str:
        """Проверить цвет средствами Tk и заменить неизвестный на чёрный.

        На тёмном холсте чёрный цвет пера почти не виден, поэтому для
        векторных команд он показывается светлым. Состояние языка при этом
        не меняется: ``pen_color`` остаётся прежним.
        """
        if color == "black":
            return PALETTE["fg"]
        cached = self._color_cache.get(color)
        if cached is not None:
            return cached
        try:
            self.screen_canvas.winfo_rgb(color)
            resolved = color
        except tk.TclError:
            resolved = PALETTE["fg"]
        self._color_cache[color] = resolved
        return resolved

    def _render_drawings(self, drawings: list[dict], reset: bool) -> None:
        canvas = self.screen_canvas
        if reset:
            canvas.delete("drawing")
        width = self.session.screen.width
        height = self.session.screen.height
        if self._screen_photo is not None:
            scale = self._screen_scale
            offset_x, offset_y = self._screen_offset
        else:
            canvas_w = canvas.winfo_width()
            canvas_h = canvas.winfo_height()
            if canvas_w <= 1 or canvas_h <= 1:
                canvas_w, canvas_h = width, height
            scale = min(canvas_w / width, canvas_h / height)
            if scale <= 0:
                return
            offset_x = (canvas_w - width * scale) / 2
            offset_y = (canvas_h - height * scale) / 2

        def screen_x(x: float) -> float:
            return offset_x + x * scale

        def screen_y(y: float) -> float:
            return offset_y + y * scale

        for command in drawings:
            op = command["op"]
            if op == "clear":
                canvas.delete("drawing")
                continue
            color = self._resolve_color(str(command.get("color", "black")))
            line_width = max(1, round(command.get("width", 2) * scale))
            try:
                if op == "point":
                    x = screen_x(command["x"])
                    y = screen_y(command["y"])
                    radius = max(2.0, line_width / 2.0)
                    canvas.create_oval(
                        x - radius,
                        y - radius,
                        x + radius,
                        y + radius,
                        fill=color,
                        outline=color,
                        tags="drawing",
                    )
                elif op == "line":
                    canvas.create_line(
                        screen_x(command["x1"]),
                        screen_y(command["y1"]),
                        screen_x(command["x2"]),
                        screen_y(command["y2"]),
                        fill=color,
                        width=line_width,
                        tags="drawing",
                    )
                elif op == "rect":
                    canvas.create_rectangle(
                        screen_x(command["x1"]),
                        screen_y(command["y1"]),
                        screen_x(command["x2"]),
                        screen_y(command["y2"]),
                        outline=color,
                        width=line_width,
                        tags="drawing",
                    )
                elif op == "circle":
                    x = screen_x(command["x"])
                    y = screen_y(command["y"])
                    radius = command["r"] * scale
                    canvas.create_oval(
                        x - radius,
                        y - radius,
                        x + radius,
                        y + radius,
                        outline=color,
                        width=line_width,
                        tags="drawing",
                    )
                elif op == "text":
                    canvas.create_text(
                        screen_x(command["x"]),
                        screen_y(command["y"]),
                        text=command["text"],
                        fill=color,
                        anchor="nw",
                        font=("TkDefaultFont", max(7, round(12 * scale))),
                        tags="drawing",
                    )
            except tk.TclError:
                # Некорректная координата или цвет не должны ронять GUI.
                continue

    def _refresh_stack(self) -> None:
        self.stack_tree.delete(*self.stack_tree.get_children())
        if self.session.machine is None:
            return
        stack = self.session.machine.stack
        for index, value in reversed(list(enumerate(stack))):
            tags = ("top",) if index == len(stack) - 1 else ()
            self.stack_tree.insert(
                "", "end", iid=f"s{index}", values=(index, value), tags=tags
            )

    def _refresh_goroutines(self) -> None:
        self.goroutines_tree.delete(*self.goroutines_tree.get_children())
        if self.session.machine is None:
            return
        for item in self.session.machine.snapshot()["goroutines"]:
            name = item["name"] or "(анонимная)"
            status = "остановлена" if item["killed"] else item["status"]
            self.goroutines_tree.insert(
                "",
                "end",
                values=(name, STATUS_LABELS.get(status, status), item["steps"]),
            )

    def _refresh_variables(self) -> None:
        self.variables_tree.delete(*self.variables_tree.get_children())
        if self.session.machine is None:
            return
        types = self.session.types
        for name, value in sorted(self.session.machine.variables.items()):
            self.variables_tree.insert(
                "", "end", iid=name, values=(name, types.get(name, ""), value)
            )

    def _update_status(self) -> None:
        task = self._render_task
        if task is not None and not task.done:
            machine = self.session.machine
            steps = machine.steps if machine is not None else 0
            self.status_var.set(
                f"рендер: шаг {task.step} | шагов {steps}"
            )
            return
        machine = self.session.machine
        if machine is None:
            if self.session.compile_error:
                self.status_var.set("Ошибка компиляции")
            elif self.session.source:
                self.status_var.set("Не скомпилировано")
            else:
                self.status_var.set("Готово")
            return
        state = STATUS_LABELS.get(machine.status, machine.status)
        parts = [
            state,
            f"PC {machine.pc}/{len(machine.code)}",
            f"шагов {machine.steps}",
        ]
        if machine.last_instruction is not None:
            parts.append(format_instruction(machine.last_instruction))
        self.status_var.set("  |  ".join(parts))

    def _highlight_source_line(self, line: int | None) -> None:
        self.editor.tag_remove("current_line", "1.0", "end")
        if line is None or line < 1:
            return
        start = f"{line}.0"
        end = f"{line}.end"
        if self.editor.compare(start, "<", "end"):
            self.editor.tag_add("current_line", start, end)
            self.editor.see(start)

    def _highlight_error(self, line: int | None) -> None:
        self.editor.tag_remove("error_line", "1.0", "end")
        if line is None or line < 1:
            return
        start = f"{line}.0"
        end = f"{line}.end"
        if self.editor.compare(start, "<", "end"):
            self.editor.tag_add("error_line", start, end)

    def _clear_highlights(self) -> None:
        self.editor.tag_remove("current_line", "1.0", "end")
        self.editor.tag_remove("error_line", "1.0", "end")

    def _log(self, text: str, tag: str = "info") -> None:
        self.output.configure(state="normal")
        self.output.insert("end", text.rstrip() + "\n", tag)
        self.output.see("end")
        self.output.configure(state="disabled")

    def _flush_output(self) -> None:
        """Показать строки, напечатанные программой через print."""
        lines = self.session.output
        if len(lines) < self._shown_output:
            # машину перезапустили — вывод начинается заново
            self._shown_output = 0
        for line in lines[self._shown_output :]:
            self._log(line, "info")
        self._shown_output = len(lines)

    def _clear_output(self) -> None:
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.configure(state="disabled")
        self._shown_output = 0

    # ------------------------------------------------------------------
    # файлы и примеры
    # ------------------------------------------------------------------

    def _sync_source(self) -> None:
        text = self.editor.get("1.0", "end-1c")
        mode = self._mode()
        if text != self.session.source or mode != self.session.mode:
            self._cancel_render()
            self.session.set_source(text, mode)

    def _mode(self) -> str:
        return MODE_LABELS.get(self.mode_var.get(), "program")

    def _on_mode_changed(self, _event=None) -> None:
        self._sync_source()
        self._log("Режим изменён, нужна повторная компиляция", "warn")
        self._refresh()

    def _on_source_modified(self, _event=None) -> None:
        if self._loading:
            return
        if not self.editor.edit_modified():
            return
        self._sync_source()
        self.editor.edit_modified(False)
        self._refresh()

    def _on_example_changed(self, _event=None) -> None:
        name = self.example_var.get()
        if name in EXAMPLES:
            self._load_example(name)

    def _load_example(self, name: str) -> None:
        self._stop_timer()
        self._pause_event.set()
        self._cancel_render()
        self.mode_var.set("Программа")
        text = EXAMPLES[name]
        self._set_editor(text)
        self.example_var.set(name)
        self._path = None
        self._clear_output()
        self._log(f"Пример: {name}", "info")
        # Пиксельные примеры всегда начинают с начального вида.
        if "view_xmin()" in text or "screen(" in text:
            self.session.reset_view()
        self._screen_revision = -1
        self._screen_last_present = 0.0
        self._loading = False
        self._refresh()

    def _set_editor(self, text: str) -> None:
        self._loading = True
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self.editor.edit_reset()
        self.editor.edit_modified(False)
        self._loading = False
        self.session.set_source(text, self._mode())
        self._last_status = ""

    def open_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Открыть программу",
            filetypes=[("Stack Lang", "*.lang *.txt"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as error:
            messagebox.showerror("Ошибка", str(error))
            return
        self._path = Path(path)
        self._set_editor(text)
        self._clear_output()
        self._log(f"Открыт файл: {path}", "info")
        self._refresh()

    def save_file(self) -> None:
        path = self._path
        if path is None:
            chosen = filedialog.asksaveasfilename(
                title="Сохранить программу",
                defaultextension=".lang",
                filetypes=[("Stack Lang", "*.lang"), ("Все файлы", "*.*")],
            )
            if not chosen:
                return
            path = Path(chosen)
        try:
            path.write_text(self.editor.get("1.0", "end-1c"), encoding="utf-8")
        except OSError as error:
            messagebox.showerror("Ошибка", str(error))
            return
        self._path = path
        self._log(f"Сохранено: {path}", "success")

    def _toggle_breakpoint(self, event) -> str | None:
        iid = self.code_tree.identify_row(event.y)
        if not iid:
            return None
        self.session.toggle_breakpoint(int(iid))
        self._refresh_code()
        return "break"

    def _on_code_select(self, _event=None) -> None:
        selection = self.code_tree.selection()
        if not selection:
            return
        pc = int(selection[0])
        lines = self.session.lines
        if 0 <= pc < len(lines):
            self._highlight_source_line(lines[pc])

    def _stop_timer(self) -> None:
        if self._after_id is not None:
            self.root.after_cancel(self._after_id)
            self._after_id = None

    def close(self) -> None:
        self._stop_timer()
        self._cancel_render()
        self.root.destroy()


def main() -> None:
    enable_dpi_awareness()
    root = tk.Tk()
    apply_tk_scaling(root)
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
