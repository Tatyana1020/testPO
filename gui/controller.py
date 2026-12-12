from __future__ import annotations

import threading
import time
from collections.abc import Callable

from stack_compiler import (
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    CompileError,
    Machine,
    Pointer,
    ScreenBuffer,
    Viewport,
    compile_expression,
    compile_program,
)

#: Проход рендера может быть длинным: обычный лимит в 1 млн шагов здесь
#: только мешает. Отмена и предельное время защищают от зависания.
RENDER_MAX_STEPS = 500_000_000
RENDER_MAX_SECONDS = 300.0


def format_instruction(instruction: tuple) -> str:
    op, *args = instruction
    return " ".join(str(part) for part in (op, *args))


class DebugSession:
    """Состояние одного запуска: исходник, байт-код, машина и брейкпоинты.

    Здесь нет Tkinter и вообще никакого UI. GUI только читает снимки
    состояния и вызывает методы ``compile``, ``step``, ``reset``.
    """

    def __init__(self) -> None:
        self.source = ""
        self.mode = "program"
        self.code = None
        self.machine: Machine | None = None
        self.breakpoints: set[int] = set()
        self.compile_error: CompileError | None = None
        self.trace: list[str] = []
        self.dirty = True
        self.drawings_generation = 0
        self._skip_breakpoint: int | None = None
        # Экран и вид переживают перекомпиляцию: GUI читает буфер даже
        # между запусками, а рендер-задача меняет viewport.
        self.screen = ScreenBuffer(SCREEN_WIDTH, SCREEN_HEIGHT)
        self.view = Viewport()
        self.pointer = Pointer()

    def reset_view(self) -> None:
        """Вернуть начальный вид Мандельброта, страйд 1 и точку клика."""
        self.view.reset()
        self.pointer.reset()

    @property
    def screen_revision(self) -> int:
        return self.screen.revision

    @property
    def screen_ready(self) -> bool:
        return self.screen.pixels is not None

    @property
    def lines(self) -> list[int]:
        if self.code is None:
            return []
        return list(getattr(self.code, "lines", [1] * len(self.code)))

    @property
    def output(self) -> list[str]:
        """Строки, напечатанные программой через ``print``."""
        if self.machine is None:
            return []
        return list(self.machine.output)

    @property
    def drawings(self) -> list[dict]:
        """Команды рисования, накопленные программой."""
        if self.machine is None:
            return []
        return [dict(command) for command in self.machine.drawings]

    @property
    def drawings_revision(self) -> tuple[int, int]:
        """Версия холста: (поколение запуска, число команд).

        GUI сравнивает её, чтобы не копировать весь список команд на каждом
        шаге. Поколение меняется при компиляции и сбросе, число команд — при
        каждом новом рисунке.
        """
        count = 0 if self.machine is None else len(self.machine.drawings)
        return self.drawings_generation, count

    @property
    def input_prompt(self) -> str | None:
        """Приглашение текущего ``input()``, если машина ждёт ввода."""
        if self.machine is None:
            return None
        waiter = self.machine.input_waiter()
        return waiter.input_prompt if waiter is not None else None

    @property
    def waiting_for_input(self) -> bool:
        """Ждёт ли программа (или её горутина) строку от пользователя."""
        if self.machine is None:
            return False
        waiter = self.machine.input_waiter()
        return (
            waiter is not None
            and not waiter.input_lines
            and waiter.input_provider is None
        )

    def provide_input(self, text: str) -> bool:
        """Передать строку в ``input()`` и снять ожидание."""
        if self.machine is None:
            return False
        self.machine.provide_input(text)
        return True

    @property
    def types(self) -> dict[str, str]:
        """Объявленные типы переменных: имя -> «int» или «int[]»."""
        if self.code is None:
            return {}
        return dict(getattr(self.code, "types", {}))

    @property
    def status(self) -> str:
        if self.compile_error is not None:
            return "error"
        if self.machine is None:
            return "empty"
        return self.machine.status

    @property
    def error(self) -> str | None:
        if self.compile_error is not None:
            return str(self.compile_error)
        if self.machine is not None and self.machine.error is not None:
            return str(self.machine.error)
        return None

    @property
    def error_line(self) -> int | None:
        if self.compile_error is not None:
            return self.compile_error.line
        if self.machine is not None and self.machine.error is not None:
            pc = self.machine.pc
            if 0 <= pc < len(self.lines):
                return self.lines[pc]
        return None

    def set_source(self, source: str, mode: str | None = None) -> None:
        self.source = source
        if mode is not None:
            self.mode = mode
        self.code = None
        self.machine = None
        self.breakpoints.clear()
        self.trace.clear()
        self.dirty = True
        self.compile_error = None
        self.drawings_generation += 1
        self.screen.clear()
        self.screen.step = 1

    def compile(self, source: str | None = None, mode: str | None = None) -> bool:
        if source is not None:
            self.source = source
        if mode is not None:
            self.mode = mode
        self.drawings_generation += 1
        self.compile_error = None
        self.trace.clear()
        self._skip_breakpoint = None
        self.screen.clear()
        self.screen.step = 1
        try:
            if self.mode == "expression":
                code = compile_expression(self.source)
            else:
                code = compile_program(self.source)
        except CompileError as error:
            self.code = None
            self.machine = None
            self.compile_error = error
            self.dirty = False
            return False

        self.code = code
        self.machine = Machine(
            code,
            screen=self.screen,
            view=self.view,
            pointer=self.pointer,
        )
        self.dirty = False
        return True

    def ensure_compiled(self) -> bool:
        if self.dirty or self.machine is None:
            return self.compile()
        return self.compile_error is None and self.machine is not None

    def step(self) -> bool:
        if not self.ensure_compiled() or self.machine is None:
            return False
        pc = self.machine.pc
        instruction = (
            self.code[pc] if self.code is not None and 0 <= pc < len(self.code) else None
        )
        ok = self.machine.step()
        if instruction is not None:
            self.trace.append(f"{pc:04d}  {format_instruction(instruction)}")
            del self.trace[:-200]
        self._skip_breakpoint = None
        return ok

    def reset(self) -> None:
        self.trace.clear()
        self._skip_breakpoint = None
        self.drawings_generation += 1
        if self.machine is not None:
            self.machine.reset()

    def toggle_breakpoint(self, pc: int) -> bool:
        if pc in self.breakpoints:
            self.breakpoints.remove(pc)
            return False
        self.breakpoints.add(pc)
        return True

    def at_breakpoint(self) -> bool:
        return (
            self.machine is not None
            and self.machine.status in ("ready", "paused")
            and self.machine.pc in self.breakpoints
            and self.machine.pc != self._skip_breakpoint
        )

    def resume(self) -> None:
        """Не останавливаться сразу на текущей точке останова."""
        if self.machine is not None and self.machine.pc in self.breakpoints:
            self._skip_breakpoint = self.machine.pc
        else:
            self._skip_breakpoint = None

    def current_line(self) -> int | None:
        if self.machine is None:
            return None
        pc = self.machine.pc
        if 0 <= pc < len(self.lines):
            return self.lines[pc]
        return None

    def snapshot(self) -> dict:
        if self.machine is None:
            return {
                "pc": 0,
                "code_len": len(self.code) if self.code is not None else 0,
                "stack": [],
                "variables": {},
                "steps": 0,
                "status": self.status,
                "error": self.error,
                "result": None,
                "line": self.error_line,
                "lines": self.lines,
                "types": self.types,
                "code": self.code or [],
                "drawings": [],
            }
        view = self.machine.snapshot()
        view["line"] = self.current_line()
        view["lines"] = self.lines
        view["types"] = self.types
        view["code"] = self.code or []
        return view

    def run_all(self) -> int | None:
        """Выполнить всё до конца (удобно для тестов и CLI-подобных сценариев)."""
        if not self.ensure_compiled() or self.machine is None:
            return None
        while True:
            waiter = self.machine.input_waiter()
            if (
                waiter is not None
                and not waiter.input_lines
                and waiter.input_provider is None
            ):
                break
            if not self.step():
                break
        return self.machine.result


class RenderTask:
    """Один проход отрисовки в фоне.

    В отличие от ``App``-раннера, задача живёт вне Tk: она просто шагает
    машину, пока проход не закончится, не истечёт время или её не отменят.
    GUI запускает проходы 16 → 8 → 4 → 2 → 1 и показывает буфер между ними.
    """

    def __init__(
        self,
        session: DebugSession,
        step: int = 1,
        on_done: Callable[["RenderTask"], None] | None = None,
        max_steps: int = RENDER_MAX_STEPS,
        max_seconds: float = RENDER_MAX_SECONDS,
        preserve: bool = False,
    ) -> None:
        self.session = session
        self.step = max(1, int(step))
        self.on_done = on_done
        self.max_steps = max_steps
        self.max_seconds = max_seconds
        #: Уточняющий проход поверх уже нарисованного превью.
        self.preserve = preserve
        self.done = False
        self.cancelled = False
        self.error: str | None = None
        self.steps = 0
        self._cancel_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def cancel(self, wait: bool = True) -> None:
        self._cancel_event.set()
        self.cancelled = True
        thread = self._thread
        if (
            wait
            and thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=5.0)

    def _run(self) -> None:
        session = self.session
        machine = session.machine
        try:
            if machine is None:
                self.error = "Нет скомпилированной программы"
                return
            # Каждый проход — с чистого листа: программа заново вызовет
            # screen() и заполнит буфер с новым страйдом. Уточняющий проход
            # (preserve) оставляет пиксели предыдущего, чтобы не мигать.
            session.view.step = self.step
            session.screen.step = self.step
            session.screen.preserve_on_resize = self.preserve
            machine.reset()
            machine.max_steps = max(machine.max_steps, self.max_steps)
            deadline = time.monotonic() + self.max_seconds
            # Проверяем отмену и время не на каждой инструкции: у машины
            # их сотни миллионов, и лишний вызов time.monotonic заметен.
            check_interval = 4096
            remaining = check_interval
            while True:
                if remaining <= 0:
                    remaining = check_interval
                    if self._cancel_event.is_set():
                        break
                    if time.monotonic() > deadline:
                        self.error = "Рендер: превышено время прохода"
                        break
                remaining -= 1
                if not machine.step():
                    break
            if machine.status == "finished" and not self._cancel_event.is_set():
                machine.join_goroutines()
                if machine.error is not None:
                    self.error = str(machine.error)
        except Exception as error:  # защита фонового потока
            self.error = str(error)
        finally:
            self.steps = machine.steps if machine is not None else 0
            if machine is not None and machine.error is not None:
                self.error = self.error or str(machine.error)
            session.screen.preserve_on_resize = False
            session.screen.step = self.step
            session.screen.revision += 1
            self.done = True
            if self.on_done is not None:
                self.on_done(self)
