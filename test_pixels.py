"""Тесты пиксельного экрана и вида (``screen``/``pixel``/``view_*``)."""

import time

import pytest

from gui.controller import DebugSession, RenderTask
from stack_compiler import (
    DEFAULT_VIEW,
    MAX_SCREEN_HEIGHT,
    MAX_SCREEN_WIDTH,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    CompileError,
    CompileRuntimeError,
    Machine,
    ScreenBuffer,
    Viewport,
    compile_program,
    parse_pixel_color,
)


def run_program(source, **kwargs):
    machine = Machine(compile_program(source), **kwargs)
    machine.run()
    return machine


def test_screen_sets_resolution_and_clears_buffer():
    machine = run_program('screen(8, 6); pixel(1, 2, "#ff0000");')
    assert machine.status == "finished"
    assert (machine.screen.width, machine.screen.height) == (8, 6)
    pixels = machine.screen.pixels
    assert pixels is not None
    assert len(pixels) == 8 * 6 * 3
    offset = (2 * 8 + 1) * 3
    assert bytes(pixels[offset : offset + 3]) == b"\xff\x00\x00"
    # Остальные пиксели остаются белыми.
    assert bytes(pixels[0:3]) == b"\xff\xff\xff"


def test_pixel_clips_out_of_bounds_and_accepts_names():
    machine = run_program(
        """
        screen(4, 4);
        pixel(-1, 0, "red");
        pixel(0, -1, "red");
        pixel(4, 0, "red");
        pixel(0, 4, "red");
        pixel(3, 3, "blue");
        """
    )
    assert machine.status == "finished"
    assert bytes(machine.screen.pixels[0:3]) == b"\xff\xff\xff"
    offset = (3 * 4 + 3) * 3
    assert bytes(machine.screen.pixels[offset : offset + 3]) == b"\x00\x00\xff"


def test_screen_and_pixel_validate_arguments():
    with pytest.raises(CompileError):
        compile_program("screen(1.5, 10);")
    with pytest.raises(CompileError):
        compile_program('pixel(1, 2, 3);')

    with pytest.raises(CompileRuntimeError):
        run_program('pixel(0, 0, "нет-такого-цвета");')
    with pytest.raises(CompileRuntimeError):
        run_program("screen(0, 10);")
    with pytest.raises(CompileRuntimeError):
        run_program(f"screen({MAX_SCREEN_WIDTH + 1}, 10);")
    with pytest.raises(CompileRuntimeError):
        run_program(f"screen(10, {MAX_SCREEN_HEIGHT + 1});")


def test_parse_pixel_color_variants():
    assert parse_pixel_color("#f00") == (255, 0, 0)
    assert parse_pixel_color("#00ff7f") == (0, 255, 127)
    assert parse_pixel_color("Black") == (0, 0, 0)
    assert parse_pixel_color(" orange ") == (255, 165, 0)
    with pytest.raises(CompileRuntimeError):
        parse_pixel_color("#12")
    with pytest.raises(CompileRuntimeError):
        parse_pixel_color("не цвет")


def test_screen_width_height_are_readable():
    machine = run_program(
        """
        screen(123, 45);
        int w = screen_width();
        int h = screen_height();
        """
    )
    assert machine.variables["w"] == 123
    assert machine.variables["h"] == 45


def test_clear_fills_white_and_keeps_resolution():
    machine = run_program(
        """
        screen(3, 2);
        pixel(0, 0, "red");
        clear();
        """
    )
    assert (machine.screen.width, machine.screen.height) == (3, 2)
    assert bytes(machine.screen.pixels) == b"\xff" * (3 * 2 * 3)


def test_repeated_screen_call_resets_buffer():
    machine = run_program(
        """
        screen(4, 4);
        pixel(0, 0, "red");
        screen(2, 2);
        """
    )
    assert (machine.screen.width, machine.screen.height) == (2, 2)
    assert bytes(machine.screen.pixels) == b"\xff" * (2 * 2 * 3)


def test_screen_step_survives_screen_call():
    screen = ScreenBuffer()
    screen.step = 16
    machine = run_program("screen(8, 8);", screen=screen)
    assert machine.screen.step == 16


def test_default_screen_dimensions():
    machine = run_program('pixel(0, 0, "black");')
    assert (machine.screen.width, machine.screen.height) == (
        SCREEN_WIDTH,
        SCREEN_HEIGHT,
    )


def test_view_functions_expose_default_view():
    machine = run_program(
        """
        double xmin = view_xmin();
        double ymin = view_ymin();
        double xmax = view_xmax();
        double ymax = view_ymax();
        double zoom = view_zoom();
        int step = view_step();
        """
    )
    assert machine.variables == {
        "xmin": DEFAULT_VIEW[0],
        "ymin": DEFAULT_VIEW[1],
        "xmax": DEFAULT_VIEW[2],
        "ymax": DEFAULT_VIEW[3],
        "zoom": 1.0,
        "step": 1,
    }


def test_view_functions_follow_gui_viewport():
    view = Viewport(-1.0, -0.5, 0.5, 0.75)
    view.zoom = 4.0
    view.step = 4
    machine = run_program(
        """
        double xmin = view_xmin();
        double ymax = view_ymax();
        double zoom = view_zoom();
        int step = view_step();
        """,
        view=view,
    )
    assert machine.variables == {
        "xmin": -1.0,
        "ymax": 0.75,
        "zoom": 4.0,
        "step": 4,
    }


def test_viewport_reset_restores_defaults():
    view = Viewport(-1.0, -0.5, 0.5, 0.75)
    view.zoom = 4.0
    view.step = 8
    view.reset()
    assert (view.xmin, view.ymin, view.xmax, view.ymax) == DEFAULT_VIEW
    assert view.zoom == 1.0
    assert view.step == 1


def test_mandelbrot_example_compiles():
    from gui.examples import EXAMPLES

    source = EXAMPLES["Мандельброт: полный экран"]
    code = compile_program(source)
    assert any(
        instruction[:2] == ("DRAW", "screen") for instruction in code
    )
    assert any(instruction[:2] == ("DRAW", "pixel") for instruction in code)


def test_click_builtins_default_and_set():
    machine = run_program(
        """
        double cx = click_x();
        double cy = click_y();
        int ready = click_ready();
        """
    )
    center = ((DEFAULT_VIEW[0] + DEFAULT_VIEW[2]) / 2.0,
              (DEFAULT_VIEW[1] + DEFAULT_VIEW[3]) / 2.0)
    assert machine.variables["cx"] == center[0]
    assert machine.variables["cy"] == center[1]
    assert machine.variables["ready"] == 0

    machine.pointer.set(-0.5, 0.25)
    machine = run_program(
        """
        double cx = click_x();
        double cy = click_y();
        int ready = click_ready();
        """,
        pointer=machine.pointer,
    )
    assert machine.variables["cx"] == -0.5
    assert machine.variables["cy"] == 0.25
    assert machine.variables["ready"] == 1


def test_click_snapshot_contains_position():
    machine = run_program("double cx = click_x();", pointer=None)
    view = machine.snapshot()
    assert view["click"]["ready"] is False
    assert view["click"]["x"] == (DEFAULT_VIEW[0] + DEFAULT_VIEW[2]) / 2.0


def test_framebuffer_ppm_produces_valid_header_and_stride():
    from gui.app import framebuffer_ppm

    screen = ScreenBuffer(4, 2)
    screen.set_pixel(0, 0, (255, 0, 0))
    screen.set_pixel(2, 0, (0, 0, 255))
    screen.step = 2
    packed = framebuffer_ppm(screen)
    assert packed is not None
    data, sample_w, sample_h, step = packed
    assert (sample_w, sample_h, step) == (2, 1, 2)
    assert data.startswith(b"P6\n2 1\n255\n")
    body = data.split(b"\n", 3)[3]
    assert body == bytes((255, 0, 0)) + bytes((0, 0, 255))

    screen.step = 1
    full = framebuffer_ppm(screen)
    assert full is not None
    assert full[1:3] == (4, 2)
    assert full[0].startswith(b"P6\n4 2\n255\n")


def test_snapshot_contains_screen_and_view():
    machine = run_program(
        'screen(5, 4); pixel(0, 0, "red");',
        view=Viewport(-1.0, -1.0, 1.0, 1.0),
    )
    view = machine.snapshot()
    assert view["screen_width"] == 5
    assert view["screen_height"] == 4
    assert view["view"]["xmin"] == -1.0
    assert view["view"]["step"] == 1


def test_render_task_fills_buffer_with_stride():
    session = DebugSession()
    session.set_source(
        """
        screen(8, 8);
        int step = view_step();
        int x = 0;
        while x < 8 {
            pixel(x, x, "red");
            x = x + step;
        }
        """
    )
    assert session.compile()

    task = RenderTask(session, step=4, max_steps=1_000_000, max_seconds=10.0)
    task.start()
    deadline = time.monotonic() + 10.0
    while not task.done and time.monotonic() < deadline:
        time.sleep(0.01)
    assert task.done
    assert task.error is None
    assert session.screen.step == 4
    # Записанные пиксели с шагом 4: (0,0) и (4,4), (8,8) за границей.
    assert bytes(session.screen.pixels[0:3]) == b"\xff\x00\x00"
    offset = (4 * 8 + 4) * 3
    assert bytes(session.screen.pixels[offset : offset + 3]) == b"\xff\x00\x00"


def test_render_task_can_be_cancelled():
    session = DebugSession()
    session.set_source(
        """
        screen(16, 16);
        int i = 0;
        while i < 100000000 {
            pixel(0, 0, "red");
            i = i + 1;
        }
        """
    )
    assert session.compile()
    task = RenderTask(session, step=1, max_steps=10_000_000, max_seconds=60.0)
    task.start()
    time.sleep(0.05)
    task.cancel()
    assert task.cancelled
    assert task.done


def wait_task(task: RenderTask, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not task.done and time.monotonic() < deadline:
        time.sleep(0.01)
    assert task.done


def test_render_task_preserve_keeps_previous_pass():
    session = DebugSession()
    session.set_source(
        """
        screen(4, 4);
        int s = view_step();
        if s > 1 {
            pixel(0, 0, "red");
        }
        if s == 1 {
            pixel(1, 1, "blue");
        }
        """
    )
    assert session.compile()

    first = RenderTask(session, step=2, max_steps=1_000_000)
    first.start()
    wait_task(first)
    assert bytes(session.screen.pixels[0:3]) == b"\xff\x00\x00"

    second = RenderTask(
        session, step=1, max_steps=1_000_000, preserve=True
    )
    second.start()
    wait_task(second)
    assert bytes(session.screen.pixels[0:3]) == b"\xff\x00\x00"
    offset = (1 * 4 + 1) * 3
    assert bytes(session.screen.pixels[offset : offset + 3]) == b"\x00\x00\xff"

    third = RenderTask(session, step=1, max_steps=1_000_000)
    third.start()
    wait_task(third)
    assert bytes(session.screen.pixels[0:3]) == b"\xff\xff\xff"


class _FakeImage:
    def __init__(self, file=None, **kwargs):
        self.file = file
        with open(file, "rb") as handle:
            data = handle.read()
        # P6\nW H\n255\n...
        parts = data.split(b"\n", 3)
        self._w = int(parts[1].split()[0])
        self._h = int(parts[1].split()[1])

    def width(self):
        return self._w

    def height(self):
        return self._h

    def zoom(self, n):
        self._w *= n
        self._h *= n
        return self

    def subsample(self, n):
        self._w //= n
        self._h //= n
        return self


class _FakeCanvas:
    def __init__(self, w=800, h=600):
        self.w = w
        self.h = h
        self.items = []

    def winfo_width(self):
        return self.w

    def winfo_height(self):
        return self.h

    def delete(self, tag):
        pass

    def create_image(self, x, y, image=None, anchor=None, tags=None):
        self.items.append((x, y, image))

    def tag_lower(self, tag):
        pass


class _FakeHint:
    def configure(self, **kwargs):
        pass


def test_present_framebuffer_creates_image_from_ppm_file(monkeypatch):
    import gui.app as appmod

    session = DebugSession()
    session.set_source("screen(4, 2); pixel(0, 0, \"red\");")
    assert session.compile()
    session.machine.run()

    app = object.__new__(appmod.App)
    app.session = session
    app.screen_canvas = _FakeCanvas()
    app._screen_photo = None
    app._screen_size = (session.screen.width, session.screen.height)
    app._screen_scale = 1.0
    app._screen_offset = (0.0, 0.0)
    app.screen_hint = _FakeHint()

    monkeypatch.setattr(appmod.tk, "PhotoImage", _FakeImage)

    app._present_framebuffer()
    assert app.screen_canvas.items, "Изображение не было добавлено на холст"
    item = app.screen_canvas.items[-1]
    assert item[2] is not None
    image = item[2]
    # fit = min(800/4, 600/2) = 200, поэтому изображение зумнуто до 800×400.
    assert (image.width(), image.height()) == (800, 400)
