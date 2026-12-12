"""Однопроходный компилятор выражений и операторов в код стековой машины.

Грамматика (приоритет операций от низшего к высшему):

    программа  := { оператор }
    оператор   := объявление
                | "if" выр блок { "else" "if" выр блок } [ "else" блок ]
                | "while" выр блок
                | блок
                | имя "=" выр ";"
                | имя "[" выр "]" "=" выр ";"
                | выр ";"
    блок       := "{" { оператор } "}"
    объявление := "int" имя [ "[" выр "]" ] [ "=" инициализатор ] ";"
    инициализатор := "[" { выр { "," выр } } "]" | выр
    выр        := сравнение { ("&&" | "||") сравнение }
    сравнение  := сумма { ("<" | ">" | "==" | "!=" | "<>" | "<=" | ">=") сумма }
    сумма      := слаг { ("+" | "-") слаг }
    слаг       := множ { ("*" | "/" | "%") множ }
    множ       := операнд [ "^" операнд ]
    операнд    := имя | конст | "(" выр ")" | вызов { постфикс }
    постфикс   := "!" | "[" выр "]"
    вызов      := имя "(" [ выр { "," выр } ] ")"

Разбор идёт напрямую по символам исходного текста (лексера нет), дерево
разбора не строится: код стековой машины выпускается по мере разбора,
переходы если/пока дописываются на месте (патчинг адресов).

Типы: в языке их два — ``int`` и ``int[]``. Переменная обязана быть
объявлена (``int x;``) до первого использования; проверка типов выполняется
на этапе компиляции, см. модуль ``stack_types``.
"""

from __future__ import annotations

import math
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from stack_types import (
    TYPE_KEYWORD_NAMES,
    TYPE_KEYWORDS,
    FunctionDef,
    Parameter,
    SymbolTable,
    Type,
    array_of,
    assignable,
    convert_kind,
    promote,
)

LOGICAL_OPS = ("&&", "||")
COMPARISON_OPS = ("<>", "!=", "<=", ">=", "==", "<", ">")
SUM_OPS = ("+", "-")
TERM_OPS = ("*", "/", "%")
POWER_OPS = ("^",)
PREFIX_OPS = ("+", "-", "!")
KEYWORDS = (*TYPE_KEYWORD_NAMES, "if", "else", "while", "go", "return")

#: Слова, которые нельзя использовать как имена переменных и функций.
RESERVED_WORDS = frozenset({"go", "return", "sync", "kill"})

#: Функции-преобразования: имя -> тип результата.
CONVERT_FUNCTIONS = {
    "int": Type.INT,
    "float": Type.FLOAT,
    "double": Type.DOUBLE,
    "string": Type.STRING,
}

#: Значение, которым заполняется новый массив, по типу элемента.
ARRAY_FILL = {
    "int": 0,
    "float": 0.0,
    "double": 0.0,
    "string": "",
}

#: Управляющие последовательности в строковых литералах.
STRING_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    "\\": "\\",
    '"': '"',
    "'": "'",
}

OPCODES = {
    "&&": "AND",
    "||": "OR",
    "<": "LT",
    ">": "GT",
    "==": "EQ",
    "!=": "NE",
    "<>": "NE",
    "<=": "LE",
    ">=": "GE",
}

#: Опкоды сравнений (применимы и к числам, и к строкам).
COMPARISON_OPCODES = ("LT", "GT", "EQ", "NE", "LE", "GE")

BINARY_OPS = {
    "ADD": lambda a, b: a + b,
    "SUB": lambda a, b: a - b,
    "MUL": lambda a, b: a * b,
    "DIV": lambda a, b: _div(a, b),
    "MOD": lambda a, b: a % b,
    "POW": lambda a, b: a**b,
    "AND": lambda a, b: 1 if a and b else 0,
    "OR": lambda a, b: 1 if a or b else 0,
    "LT": lambda a, b: int(a < b),
    "GT": lambda a, b: int(a > b),
    "EQ": lambda a, b: int(a == b),
    "NE": lambda a, b: int(a != b),
    "LE": lambda a, b: int(a <= b),
    "GE": lambda a, b: int(a >= b),
}


class CompileRuntimeError(Exception):
    pass


class Array:
    def __init__(self, items: list | None = None, size: int = 0) -> None:
        self.items = [0] * size if items is None else list(items)

    def __len__(self) -> int:
        return len(self.items)

    def __repr__(self) -> str:
        parts = [
            repr(item) if isinstance(item, str) else str(item)
            for item in self.items
        ]
        return "[" + ", ".join(parts) + "]"


def _resize(array, size):
    if not isinstance(array, Array):
        raise CompileRuntimeError("resize: ожидался массив")
    if size < 0:
        raise CompileRuntimeError("resize: отрицательный размер")
    delta = size - len(array.items)
    if delta > 0:
        array.items.extend([0] * delta)
    else:
        del array.items[size:]
    return 0


def _to_int(value):
    """Явное преобразование в целое число."""
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            raise CompileRuntimeError(
                f"Не удалось преобразовать строку '{value}' в целое число"
            ) from None
    if isinstance(value, float):
        return int(value)
    if isinstance(value, int):
        return value
    raise CompileRuntimeError("Преобразование в целое не поддерживается")


def _to_float(value):
    """Явное преобразование в вещественное число."""
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            raise CompileRuntimeError(
                f"Не удалось преобразовать строку '{value}' в число"
            ) from None
    if isinstance(value, (int, float)):
        return float(value)
    raise CompileRuntimeError("Преобразование в вещественное не поддерживается")


def _to_string(value):
    """Явное преобразование в строку."""
    if isinstance(value, str):
        return value
    if isinstance(value, Array):
        return repr(value)
    return str(value)


#: Преобразования, доступные инструкции CONVERT.
CONVERTERS = {
    "int": _to_int,
    "float": _to_float,
    "double": _to_float,
    "string": _to_string,
}


def default_value(type_: Type):
    """Значение по умолчанию для типа — его возвращает функция без return."""
    if type_.is_array:
        return Array(items=[])
    return ARRAY_FILL[type_.value]


BUILTIN_FUNCTIONS = {
    "abs": abs,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "resize": _resize,
}

#: Логический размер экрана для рисования. Координаты не ограничены этими
#: числами: всё, что выходит за пределы, просто обрезается при отрисовке.
SCREEN_WIDTH = 640
SCREEN_HEIGHT = 480

#: Цвет и толщина линии по умолчанию для функций рисования.
DEFAULT_COLOR = "black"
DEFAULT_LINEWIDTH = 2

#: Пределы, которые защищают GUI от случайного «экран 100000×100000».
MAX_SCREEN_WIDTH = 1920
MAX_SCREEN_HEIGHT = 1080
MAX_SCREEN_PIXELS = MAX_SCREEN_WIDTH * MAX_SCREEN_HEIGHT

#: Начальный вид комплексной плоскости для Мандельброта.
DEFAULT_VIEW = (-2.0, -1.2, 1.0, 1.2)

#: Имена цветов, которые понимает ``pixel``. Полный список Tk-цветов
#: остаётся доступен векторным командам через GUI.
COLOR_NAMES = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "green": (0, 128, 0),
    "lime": (0, 255, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "cyan": (0, 255, 255),
    "magenta": (255, 0, 255),
    "orange": (255, 165, 0),
    "purple": (128, 0, 128),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "darkgray": (169, 169, 169),
    "darkgrey": (169, 169, 169),
    "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211),
    "navy": (0, 0, 128),
    "teal": (0, 128, 128),
    "maroon": (128, 0, 0),
    "olive": (128, 128, 0),
}


def parse_pixel_color(value: str) -> tuple[int, int, int]:
    """Разобрать цвет пикселя: ``#rgb``, ``#rrggbb`` или базовое имя."""
    if not isinstance(value, str):
        raise CompileRuntimeError("pixel: цвет должен быть строкой")
    text = value.strip().lower()
    if text.startswith("#"):
        digits = text[1:]
        if len(digits) == 3:
            try:
                return tuple(int(char * 2, 16) for char in digits)  # type: ignore[return-value]
            except ValueError:
                pass
        elif len(digits) == 6:
            try:
                return (
                    int(digits[0:2], 16),
                    int(digits[2:4], 16),
                    int(digits[4:6], 16),
                )
            except ValueError:
                pass
        raise CompileRuntimeError(
            f"pixel: ожидался цвет вида #rrggbb, получено {value!r}"
        )
    color = COLOR_NAMES.get(text)
    if color is None:
        raise CompileRuntimeError(f"pixel: неизвестный цвет {value!r}")
    return color


class ScreenBuffer:
    """Пиксельный буфер экрана, общий для машины и её горутин.

    ``pixels`` — плоский массив RGB (по три байта на пиксель). Пока в
    программе не было ни ``pixel``, ни ``screen``, буфер не выделяется:
    векторные примеры не должны платить за мегабайты памяти.
    """

    def __init__(
        self, width: int = SCREEN_WIDTH, height: int = SCREEN_HEIGHT
    ) -> None:
        self.width = width
        self.height = height
        self.pixels: bytearray | None = None
        #: Страйд последнего прохода (1 — честный кадр, >1 — превью).
        self.step = 1
        #: Внутренний флаг RenderTask: при уточняющем проходе не стирать
        #: уже готовые пиксели, чтобы картинка не мигала белым.
        self.preserve_on_resize = False
        #: Растёт при изменении буфера; GUI по нему понимает, что пора
        #: перерисовать картинку.
        self.revision = 0

    def _blank(self) -> bytearray:
        return bytearray(b"\xff" * (self.width * self.height * 3))

    def ensure(self) -> bytearray:
        """Выделить буфер (белый) при первом обращении."""
        if self.pixels is None:
            self.pixels = self._blank()
            self.revision += 1
        return self.pixels

    def resize(self, width: int, height: int) -> None:
        if width <= 0 or height <= 0:
            raise CompileRuntimeError(
                "screen: ширина и высота должны быть положительными"
            )
        if width > MAX_SCREEN_WIDTH or height > MAX_SCREEN_HEIGHT:
            raise CompileRuntimeError(
                f"screen: максимум {MAX_SCREEN_WIDTH}×{MAX_SCREEN_HEIGHT}"
            )
        if width * height > MAX_SCREEN_PIXELS:
            raise CompileRuntimeError(
                f"screen: максимум {MAX_SCREEN_PIXELS} пикселей"
            )
        same_size = (self.width, self.height) == (width, height)
        self.width = width
        self.height = height
        if not (self.preserve_on_resize and same_size):
            self.pixels = self._blank()
        # step — это страйд текущего прохода рендера; его задаёт GUI через
        # RenderTask, поэтому screen() в программе его не сбрасывает.
        self.revision += 1

    def clear(self) -> None:
        """Залить экран белым, сохранив разрешение."""
        if self.pixels is not None and not self.preserve_on_resize:
            self.pixels[:] = b"\xff" * len(self.pixels)
        self.revision += 1

    def set_pixel(self, x: int, y: int, rgb: tuple[int, int, int]) -> None:
        if not (0 <= x < self.width and 0 <= y < self.height):
            return  # как и векторные фигуры, пиксель за границей обрезается
        pixels = self.ensure()
        offset = (y * self.width + x) * 3
        pixels[offset] = rgb[0]
        pixels[offset + 1] = rgb[1]
        pixels[offset + 2] = rgb[2]
        self.revision += 1


class Viewport:
    """Окно комплексной плоскости и параметры текущего прохода рендера.

    Живёт в ядре, потому что обращения ``view_xmin()`` и родственные —
    обычные builtins языка. GUI владеет объектом и меняет поля при
    навигации; программа только читает их.
    """

    def __init__(
        self,
        xmin: float = DEFAULT_VIEW[0],
        ymin: float = DEFAULT_VIEW[1],
        xmax: float = DEFAULT_VIEW[2],
        ymax: float = DEFAULT_VIEW[3],
    ) -> None:
        self.xmin = float(xmin)
        self.ymin = float(ymin)
        self.xmax = float(xmax)
        self.ymax = float(ymax)
        self.step = 1
        self.zoom = 1.0

    def reset(self) -> None:
        self.xmin, self.ymin, self.xmax, self.ymax = DEFAULT_VIEW
        self.step = 1
        self.zoom = 1.0

    @property
    def width(self) -> float:
        return self.xmax - self.xmin

    @property
    def height(self) -> float:
        return self.ymax - self.ymin


class Pointer:
    """Последняя точка, по которой кликнули на холсте.

    Хранится в координатах комплексной плоскости, поэтому траектория
    остаётся привязанной к выбранной точке при панорамировании и зуме.
    По умолчанию — центр начального вида.
    """

    def __init__(self) -> None:
        self.x = (DEFAULT_VIEW[0] + DEFAULT_VIEW[2]) / 2.0
        self.y = (DEFAULT_VIEW[1] + DEFAULT_VIEW[3]) / 2.0
        self.ready = False
        self.revision = 0

    def set(self, x: float, y: float) -> None:
        self.x = float(x)
        self.y = float(y)
        self.ready = True
        self.revision += 1

    def reset(self) -> None:
        self.x = (DEFAULT_VIEW[0] + DEFAULT_VIEW[2]) / 2.0
        self.y = (DEFAULT_VIEW[1] + DEFAULT_VIEW[3]) / 2.0
        self.ready = False
        self.revision += 1


#: Функции рисования: имя -> число аргументов.
#:
#: В отличие от ``BUILTIN_FUNCTIONS``, они не вызываются как Python-функции:
#: компилятор выпускает инструкцию ``DRAW``, а машина складывает команды в
#: ``Machine.drawings``. Этот список читает GUI и рисует на холсте.
DRAW_FUNCTIONS = {
    "clear": 0,
    "color": 1,
    "linewidth": 1,
    "point": 2,
    "line": 4,
    "rect": 4,
    "circle": 3,
    "text": 3,
    "screen": 2,
    "pixel": 3,
}

#: Функции чтения состояния экрана и вида. Они не рисуют, а возвращают
#: число, поэтому проверяются как обычные CALL-функции.
VIEW_FUNCTIONS: dict[str, Type] = {
    "screen_width": Type.INT,
    "screen_height": Type.INT,
    "view_xmin": Type.DOUBLE,
    "view_ymin": Type.DOUBLE,
    "view_xmax": Type.DOUBLE,
    "view_ymax": Type.DOUBLE,
    "view_zoom": Type.DOUBLE,
    "view_step": Type.INT,
    "click_x": Type.DOUBLE,
    "click_y": Type.DOUBLE,
    "click_ready": Type.INT,
}

#: Имена встроенных функций — их нельзя перекрыть пользовательскими.
BUILTIN_NAMES = (
    frozenset(BUILTIN_FUNCTIONS)
    | frozenset(CONVERT_FUNCTIONS)
    | frozenset(DRAW_FUNCTIONS)
    | frozenset(VIEW_FUNCTIONS)
    | {"print", "input", "sync", "kill"}
)

DEFAULT_MAX_STEPS = 1_000_000


def _plural_args(count: int) -> str:
    """Согласовать слово «аргумент» с числом."""
    if count % 10 == 1 and count % 100 != 11:
        return "аргумент"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "аргумента"
    return "аргументов"


class CompileError(Exception):
    def __init__(self, message: str, source: str, pos: int) -> None:
        line = source.count("\n", 0, pos) + 1
        col = pos - source.rfind("\n", 0, pos)
        lines = source.split("\n")
        excerpt = lines[line - 1] if 0 <= line - 1 < len(lines) else ""
        super().__init__(
            f"{message}\n"
            f"  позиция: строка {line}, столбец {col}\n"
            f"  {excerpt}\n"
            f"  {' ' * (col - 1)}^"
        )
        self.message = message
        self.line = line
        self.column = col


class CodeBuffer(list):
    """Список инструкций с параллельной картой строк исходника."""

    def __init__(self, source: str, position) -> None:
        super().__init__()
        self._source = source
        self._position = position
        self.lines: list[int] = []
        self.types: dict[str, str] = {}
        self.functions: dict[str, FunctionDef] = {}

    def append(self, instruction: tuple) -> None:
        pos = self._position()
        self.lines.append(self._source.count("\n", 0, pos) + 1)
        super().append(instruction)

    def truncate(self, size: int) -> None:
        del self[size:]
        del self.lines[size:]


class Compiler:
    def __init__(
        self,
        source: str,
        declared: Iterable[str | tuple[str, Type]] = (),
    ) -> None:
        self._source = source
        self._i = 0
        self.code = CodeBuffer(source, lambda: self._i)
        self.symbols = SymbolTable(declared)   # глобальная область
        self._loop_depth = 0
        self.functions: dict[str, FunctionDef] = {}
        self._function_stack: list[FunctionDef] = []
        # Области функций: локальные переменные видны только внутри функции,
        # но глобальные из них тоже видны.
        self._scope_stack: list[SymbolTable] = []
        self._block_depth = 0
        self._late_calls: list[tuple[str, int]] = []

    def _peek(self, offset: int = 0) -> str:
        j = self._i + offset
        return self._source[j] if 0 <= j < len(self._source) else ""

    def _skip(self) -> None:
        while self._peek() and self._peek().isspace():
            self._i += 1

    def _at_end(self) -> bool:
        self._skip()
        return self._i >= len(self._source)

    def _here(self) -> str:
        return "конец строки" if self._at_end() else repr(self._peek())

    def _error(self, message: str) -> CompileError:
        self._skip()
        return CompileError(message, self._source, min(self._i, len(self._source)))

    def _take_char(self, char: str, expected: str) -> None:
        self._skip()
        if self._peek() != char:
            raise self._error(f"Ожидалось {expected}, получено {self._here()}")
        self._i += 1

    def _match_op(self, operators: tuple[str, ...]) -> str:
        self._skip()
        for op in operators:
            if self._source.startswith(op, self._i):
                self._i += len(op)
                return op
        return ""

    def _match_kw(self, word: str) -> bool:
        self._skip()
        if not self._source.startswith(word, self._i):
            return False
        nxt = self._source[self._i + len(word) : self._i + len(word) + 1]
        if nxt and (nxt.isalnum() or nxt == "_"):
            return False
        self._i += len(word)
        return True

    def _match_type_keyword(self) -> str | None:
        """Распознать ключевое слово типа в начале оператора.

        ``int(3)`` — это вызов преобразования, а не объявление, поэтому
        такой случай откатывается.
        """
        for name in TYPE_KEYWORD_NAMES:
            if not self._match_kw(name):
                continue
            self._skip()
            if self._peek() == "(":
                self._i -= len(name)
                return None
            return name
        return None

    def _starts_inequality(self) -> bool:
        return self._source.startswith("!=", self._i) and not (
            self._source.startswith("!==", self._i)
        )

    def _emit_jump(self, op: str) -> int:
        self.code.append((op, -1))
        return len(self.code) - 1

    def _patch(self, index: int, target: int) -> None:
        self.code[index] = (self.code[index][0], target)

    # -- проверки типов ---------------------------------------------------

    def _error_at(self, message: str, pos: int) -> CompileError:
        """Ошибка компиляции с указанием конкретной позиции в исходнике."""
        return CompileError(message, self._source, min(pos, len(self._source)))

    def _fail_type(self, message: str, pos: int | None = None) -> None:
        """Поднять ошибку типа: в позиции ``pos`` либо в текущей."""
        if pos is None:
            raise self._error(message)
        raise self._error_at(message, pos)

    def _lookup_symbol(self, name: str):
        """Найти имя: сначала в локальных областях функции, потом в глобальной."""
        for scope in reversed(self._scope_stack):
            symbol = scope.lookup(name)
            if symbol is not None:
                return symbol
        return self.symbols.lookup(name)

    def _symbol_type(self, name: str, pos: int) -> Type:
        """Тип объявленной переменной; ошибка, если переменной нет."""
        symbol = self._lookup_symbol(name)
        if symbol is None:
            self._fail_type(f"Переменная '{name}' не объявлена", pos)
        return symbol.type

    def _check_assignment(self, name: str, value_type: Type, pos: int) -> None:
        """Проверить, что присваиваемое значение совместимо с типом цели."""
        symbol = self._lookup_symbol(name)
        if symbol is None:
            self._fail_type(f"Переменная '{name}' не объявлена", pos)
        if not assignable(symbol.type, value_type):
            self._fail_type(
                f"Нельзя присвоить значение типа {value_type} "
                f"переменной '{name}' типа {symbol.type}",
                pos,
            )
        self._emit_convert(symbol.type, value_type)

    def _check_call(self, name: str, arg_types: list[Type]) -> Type:
        """Проверить вызов встроенной функции и вернуть тип результата.

        Неизвестные функции разрешены: их могут подставить при запуске
        (``Machine(code, functions=...)``), поэтому аргументы не проверяются,
        а результат считается ``int``.
        """
        if name == "abs":
            self._check_arity(name, arg_types, 1)
            self._require_numeric(name, arg_types[0], 1)
            return arg_types[0]
        if name == "sqrt":
            self._check_arity(name, arg_types, 1)
            self._require_numeric(name, arg_types[0], 1)
            return Type.FLOAT
        if name in ("min", "max"):
            if len(arg_types) < 1:
                self._fail_type(
                    f"Функция '{name}' ожидает не менее 1 аргумента, "
                    f"получено 0"
                )
            for index, arg_type in enumerate(arg_types):
                self._require_numeric(name, arg_type, index + 1)
            result = arg_types[0]
            for arg_type in arg_types[1:]:
                result = promote(result, arg_type)
            return result
        if name == "resize":
            self._check_arity(name, arg_types, 2)
            if not arg_types[0].is_array:
                self._fail_type(
                    f"Аргумент 1 функции '{name}' должен иметь тип массива, "
                    f"получено {arg_types[0]}"
                )
            self._require_numeric(name, arg_types[1], 2)
            return Type.INT
        if name in VIEW_FUNCTIONS:
            self._check_arity(name, arg_types, 0)
            return VIEW_FUNCTIONS[name]
        # Неизвестная функция: подставляется при запуске.
        return Type.INT

    def _check_arity(self, name: str, arg_types: list[Type], arity: int) -> None:
        if len(arg_types) != arity:
            self._fail_type(
                f"Функция '{name}' ожидает {arity} "
                f"{_plural_args(arity)}, получено {len(arg_types)}"
            )

    def _require_numeric(self, name: str, arg_type: Type, index: int) -> None:
        if not arg_type.is_numeric:
            self._fail_type(
                f"Аргумент {index} функции '{name}' должен иметь числовой тип, "
                f"получено {arg_type}"
            )

    def _require_operands(self, left: Type, right: Type, op: str) -> None:
        """Операнды должны быть числами (строки допустимы только для ``+``)."""
        for type_ in (left, right):
            if type_.is_array:
                self._fail_type(f"Операция '{op}' не применима к массиву")
            if type_ is Type.STRING:
                self._fail_type(f"Операция '{op}' не применима к строке")

    def _arith_type(self, left: Type, right: Type, op: str) -> Type:
        """Тип результата арифметической операции."""
        if op == "+" and left is Type.STRING and right is Type.STRING:
            return Type.STRING
        self._require_operands(left, right, op)
        if op == "%":
            if left is not Type.INT or right is not Type.INT:
                self._fail_type("Операция '%' применима только к целым числам")
            return Type.INT
        return promote(left, right)

    def _compare_type(self, left: Type, right: Type, op: str) -> Type:
        """Тип результата сравнения: всегда ``int`` (0 или 1).

        Сравнивать можно числа между собой и строки между собой.
        """
        if left is Type.STRING and right is Type.STRING:
            return Type.INT
        self._require_operands(left, right, op)
        return Type.INT

    def _check_convert(self, name: str, arg_types: list[Type]) -> None:
        """Проверить вызов функции-преобразования."""
        self._check_arity(name, arg_types, 1)
        source = arg_types[0]
        if not source.is_numeric and source is not Type.STRING:
            self._fail_type(
                f"Аргумент 1 функции '{name}' должен иметь числовой или "
                f"строковый тип, получено {source}"
            )

    def _check_print(self, arg_types: list[Type]) -> None:
        """``print`` принимает любые типы и любое число аргументов."""
        return

    def _check_input(self, arg_types: list[Type]) -> None:
        """``input`` принимает необязательную строку-приглашение."""
        if len(arg_types) > 1:
            self._fail_type(
                f"Функция 'input' принимает не более 1 аргумента, "
                f"получено {len(arg_types)}"
            )
        if arg_types and arg_types[0] is not Type.STRING:
            self._fail_type(
                f"Аргумент 1 функции 'input' должен иметь тип string, "
                f"получено {arg_types[0]}"
            )

    def _check_draw(self, name: str, arg_types: list[Type]) -> None:
        """Проверить вызов функции рисования.

        Координаты, радиус и толщина линии — числа; цвет и текст — строки.
        """
        self._check_arity(name, arg_types, DRAW_FUNCTIONS[name])
        if name == "color":
            if arg_types[0] is not Type.STRING:
                self._fail_type(
                    f"Аргумент 1 функции '{name}' должен иметь тип string, "
                    f"получено {arg_types[0]}"
                )
            return
        if name == "text":
            for index in (1, 2):
                self._require_numeric(name, arg_types[index - 1], index)
            if arg_types[2] is not Type.STRING:
                self._fail_type(
                    f"Аргумент 3 функции '{name}' должен иметь тип string, "
                    f"получено {arg_types[2]}"
                )
            return
        if name == "pixel":
            for index in (1, 2):
                self._require_numeric(name, arg_types[index - 1], index)
            if arg_types[2] is not Type.STRING:
                self._fail_type(
                    f"Аргумент 3 функции '{name}' должен иметь тип string, "
                    f"получено {arg_types[2]}"
                )
            return
        if name == "screen":
            # Разрешение — целые числа; double здесь почти наверняка ошибка.
            for index, arg_type in enumerate(arg_types, 1):
                if arg_type is not Type.INT:
                    self._fail_type(
                        f"Аргумент {index} функции '{name}' должен иметь тип "
                        f"int, получено {arg_type}"
                    )
            return
        for index, arg_type in enumerate(arg_types, 1):
            self._require_numeric(name, arg_type, index)

    def program(self) -> list[tuple]:
        while not self._at_end():
            self.statement()
        self._check_late_calls()
        self._publish_types()
        return self.code

    def _publish_types(self) -> None:
        """Передать объявленные типы и функции в буфер кода — их читает GUI
        и машина."""
        self.code.types = {
            name: str(type_) for name, type_ in self.symbols.as_types().items()
        }
        self.code.functions = self.functions

    def _check_late_calls(self) -> None:
        """Функция, объявленная позже первого вызова, — ошибка компиляции.

        Имена, которых нет и в конце разбора, остаются внешними: это могут
        быть Python-функции, подставленные при запуске.
        """
        for name, pos in self._late_calls:
            if name in self.functions:
                raise self._error_at(
                    f"Функция '{name}' используется раньше объявления", pos
                )

    def statement(self) -> None:
        self._skip()
        if self._match_kw("if"):
            self.if_statement()
            return
        if self._match_kw("while"):
            self.while_statement()
            return
        if self._match_kw("go"):
            self.go_statement()
            return
        if self._match_kw("return"):
            self.return_statement()
            return
        if self._match_kw("func"):
            self.function_definition()
            return
        type_keyword = self._match_type_keyword()
        if type_keyword is not None:
            self.declaration(type_keyword)
            return
        if self._peek() == "{":
            self.block()
            return
        if self._peek() == ";":
            self._i += 1
            return
        if self._try_element_assignment():
            self._skip()
            if not self._at_end():
                self._take_char(";", "';'")
            return
        name_pos = self._i
        name = self._try_assignment()
        pending: tuple[str, Type, int] | None = None
        if name is not None:
            value_type = self.expression()
            pending = (name, value_type, name_pos)
        else:
            self.expression()
            self.code.append(("POP",))
        self._skip()
        if not self._at_end():
            self._take_char(";", "';'")
        # Тип присваивания проверяем после того, как оператор разобран целиком:
        # синтаксическая ошибка в «;» важнее ошибки типа. STORE выпускается
        # здесь же: между выражением и ним ничего не эмитится.
        if pending is not None:
            self._check_assignment(*pending)
            self.code.append(("STORE", name))

    def function_definition(self) -> None:
        """Разобрать ``func int f(int a, int b) { ... }``.

        Тело функции эмитится в общий поток кода, а перед ним ставится
        ``JMP``, перепрыгивающий тело: верхний уровень программы никогда в
        него не попадает, а вызов прыгает на ``entry_pc``.
        """
        self._skip()
        type_keyword = self._match_type_keyword()
        if type_keyword is None:
            raise self._error(
                "Ожидался тип возвращаемого значения, "
                f"получено {self._here()}"
            )
        return_type = TYPE_KEYWORDS[type_keyword]
        self._skip()
        name = self._ident()
        name_pos = self._i - len(name)
        self._skip()
        if name in RESERVED_WORDS:
            self._fail_type(f"Имя '{name}' зарезервировано", name_pos)
        if name in BUILTIN_NAMES:
            self._fail_type(
                f"Имя '{name}' совпадает со встроенной функцией", name_pos
            )
        if name in self.functions:
            self._fail_type(f"Функция '{name}' уже объявлена", name_pos)
        if self._block_depth > 0:
            self._fail_type(
                "Объявление функции разрешено только на верхнем уровне "
                "программы",
                name_pos,
            )
        parameters = self._parse_parameters()
        function = FunctionDef(
            name=name,
            parameters=parameters,
            return_type=return_type,
            position=name_pos,
        )
        # Сигнатура известна ДО тела — иначе не работает рекурсия.
        self.functions[name] = function
        skip = self._emit_jump("JMP")
        function.entry_pc = len(self.code)
        scope = SymbolTable()
        for parameter in parameters:
            scope.declare(parameter.name, parameter.type, name_pos)
        self._scope_stack.append(scope)
        self._function_stack.append(function)
        try:
            self.block()
        finally:
            self._scope_stack.pop()
            self._function_stack.pop()
        # Неявный возврат: значение по умолчанию для типа возврата.
        self.code.append(("PUSH", default_value(return_type)))
        self.code.append(("RET",))
        self._patch(skip, len(self.code))

    def _parse_parameters(self) -> tuple[Parameter, ...]:
        """Разобрать список типизированных параметров функции."""
        self._take_char("(", "'('")
        parameters: list[Parameter] = []
        self._skip()
        if self._peek() != ")":
            while True:
                keyword = self._match_type_keyword()
                if keyword is None:
                    raise self._error(
                        f"Ожидался тип параметра, получено {self._here()}"
                    )
                name = self._ident()
                if any(item.name == name for item in parameters):
                    self._fail_type(f"Параметр '{name}' объявлен дважды")
                parameters.append(Parameter(name, TYPE_KEYWORDS[keyword]))
                if not self._match_op((",",)):
                    break
        self._take_char(")", "')'")
        return tuple(parameters)

    def return_statement(self) -> None:
        """Разобрать ``return выражение;``."""
        if not self._function_stack:
            raise self._error(
                "Оператор 'return' можно использовать только внутри функции"
            )
        function = self._function_stack[-1]
        self._skip()
        if self._peek() == ";":
            self._i += 1
            self.code.append(("PUSH", default_value(function.return_type)))
            self.code.append(("RET",))
            return
        value_pos = self._i
        value_type = self.expression()
        self._check_assignable(
            f"Значение функции '{function.name}' должно иметь тип",
            function.return_type,
            value_type,
            value_pos,
        )
        self._emit_convert(function.return_type, value_type)
        self.code.append(("RET",))
        self._skip()
        if not self._at_end():
            self._take_char(";", "';'")

    def go_statement(self) -> None:
        """Разобрать ``go [имя] = функция(аргументы);``.

        Имя горутины необязательно: без него запуск анонимный — его нельзя
        остановить по имени, но ``sync()`` дождётся его наравне с остальными.
        """
        start = self._i
        name: str | None = None
        self._skip()
        if self._peek().isalpha() or self._peek() == "_":
            ident = self._ident()
            self._skip()
            if self._peek() == "=" and not self._source.startswith("==", self._i):
                self._i += 1
                name = ident
            else:
                self._i = start          # откат: это имя функции, а не имя горутины
        self._skip()
        function_name = self._ident()
        function = self.functions.get(function_name)
        if function is None:
            self._fail_type(
                f"Функция '{function_name}' не объявлена "
                f"(для 'go' нужна пользовательская функция)"
            )
        arg_types = self._parse_arguments(function)
        self.code.append(("GO", name, function_name, len(arg_types)))
        self.code.append(("POP",))
        self._skip()
        if not self._at_end():
            self._take_char(";", "';'")

    def declaration(self, type_keyword: str) -> None:
        base_type = TYPE_KEYWORDS[type_keyword]
        self._skip()
        name = self._ident()
        name_pos = self._i - len(name)
        self._skip()
        if self._loop_depth > 0:
            self._fail_type(
                "Объявление переменной внутри тела цикла запрещено", name_pos
            )
        scope = self._scope_stack[-1] if self._scope_stack else self.symbols
        if name in scope:
            self._fail_type(f"Переменная '{name}' уже объявлена", name_pos)
        has_size = False
        type_ = base_type
        if self._peek() == "[":
            if self._size_followed_by_literal():
                raise self._error(
                    "Массив не может иметь одновременно размер и список "
                    "инициализации"
                )
            self._i += 1
            size_pos = self._i
            size_type = self.expression()
            if size_type is not Type.INT:
                self._fail_type(
                    f"Размер массива должен иметь тип int, получено {size_type}",
                    size_pos,
                )
            self._take_char("]", "']'")
            self.code.append(("NEWARR", base_type.value))
            has_size = True
            type_ = array_of(base_type)
            self._skip()
        if self._peek() == "=" and not self._source.startswith("==", self._i):
            self._i += 1
            self._skip()
            if self._peek() == "[":
                self.array_literal(base_type)
                type_ = array_of(base_type)
            else:
                init_pos = self._i
                init_type = self.expression()
                self._check_assignable(
                    f"Инициализатор переменной '{name}' должен иметь тип",
                    base_type,
                    init_type,
                    init_pos,
                )
                self._emit_convert(base_type, init_type)
        elif not has_size:
            self.code.append(("PUSH", ARRAY_FILL[base_type.value]))
        self.code.append(("DECL", name))
        scope.declare(name, type_, name_pos)
        self._take_char(";", "';'")

    def _check_assignable(
        self, prefix: str, target: Type, source: Type, pos: int
    ) -> None:
        """Проверить, что значение типа ``source`` годится для ``target``.

        ``prefix`` — начало сообщения вплоть до слова «тип», например
        «Элемент массива должен иметь тип».
        """
        if not assignable(target, source):
            self._fail_type(
                f"{prefix} {target}, получено {source}", pos
            )

    def _emit_convert(self, target: Type, source: Type) -> None:
        """Выпустить преобразование значения, если типы различаются."""
        if target is source:
            return
        kind = convert_kind(target)
        if kind is not None:
            self.code.append(("CONVERT", kind))

    def array_literal(self, element_type: Type) -> Type:
        """Разобрать список инициализации массива.

        Элементы должны иметь тип ``element_type`` (или сужаться к нему
        неявно нельзя — только расширяться).
        """
        self._take_char("[", "'['")
        count = 0
        self._skip()
        if self._peek() != "]":
            count = self._array_element(element_type)
            while self._match_op((",",)):
                count += self._array_element(element_type)
        self._take_char("]", "']'")
        self.code.append(("MKARR", count))
        return array_of(element_type)

    def _array_element(self, element_type: Type) -> int:
        """Разобрать один элемент списка инициализации."""
        element_pos = self._i
        value_type = self.expression()
        self._check_assignable(
            "Элемент массива должен иметь тип",
            element_type,
            value_type,
            element_pos,
        )
        self._emit_convert(element_type, value_type)
        return 1

    def _size_followed_by_literal(self) -> bool:
        depth = 0
        j = self._i
        while j < len(self._source):
            char = self._source[j]
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= len(self._source):
            return False
        k = j + 1
        while k < len(self._source) and self._source[k].isspace():
            k += 1
        return self._source[k : k + 1] == "=" and self._source[k + 1 :].lstrip()[:1] == "["

    def _try_element_assignment(self) -> bool:
        """Разобрать ``имя[индекс] = значение;``.

        Разбор спекулятивный: если ``=`` не найдено, откатываем и курсор,
        и буфер кода. Поэтому проверки типов, зависящие от того, присваивание
        это или чтение, делаем только после того, как ``=`` подтверждён.
        """
        start = self._i
        mark = len(self.code)
        if not (self._peek().isalpha() or self._peek() == "_"):
            return False
        name = self._ident()
        name_pos = start
        self.code.append(("LOAD", name))
        self._skip()
        if self._peek() != "[":
            self._i = start
            self.code.truncate(mark)
            return False
        bracket_pos = self._i
        self._i += 1
        index_pos = self._i
        index_type = self.expression()
        if index_type is not Type.INT:
            self._fail_type(
                f"Индекс массива должен иметь тип int, получено {index_type}",
                index_pos,
            )
        self._take_char("]", "']'")
        self._skip()
        if self._peek() == "=" and not self._source.startswith("==", self._i):
            self._i += 1
            # Дальше это точно запись в элемент — типы проверять можно.
            symbol = self.symbols.lookup(name)
            if symbol is None:
                self._fail_type(f"Переменная '{name}' не объявлена", name_pos)
            if not symbol.type.is_array:
                self._fail_type(
                    "Индексация возможна только для массива", bracket_pos
                )
            value_pos = self._i
            value_type = self.expression()
            element_type = symbol.type.element
            self._check_assignable(
                "Значение элемента массива должно иметь тип",
                element_type,
                value_type,
                value_pos,
            )
            self._emit_convert(element_type, value_type)
            self.code.append(("SETIDX",))
            return True
        self._i = start
        self.code.truncate(mark)
        return False

    def if_statement(self) -> None:
        jumps: list[int] = []
        while True:
            condition_pos = self._i
            condition_type = self.expression()
            if condition_type is not Type.INT:
                self._fail_type(
                    f"Условие должно иметь тип int, получено {condition_type}",
                    condition_pos,
                )
            jz = self._emit_jump("JZ")
            self.block()
            jumps.append(self._emit_jump("JMP"))
            self._patch(jz, len(self.code))
            if not self._match_kw("else"):
                break
            if self._match_kw("if"):
                continue
            self.block()
            break
        end = len(self.code)
        for index in jumps:
            self._patch(index, end)

    def while_statement(self) -> None:
        start = len(self.code)
        condition_pos = self._i
        condition_type = self.expression()
        if condition_type is not Type.INT:
            self._fail_type(
                f"Условие должно иметь тип int, получено {condition_type}",
                condition_pos,
            )
        jz = self._emit_jump("JZ")
        # Внутри цикла объявлять переменные нельзя: без областей видимости
        # инструкция DECL выполнилась бы на каждой итерации.
        self._loop_depth += 1
        try:
            self.block()
        finally:
            self._loop_depth -= 1
        self.code.append(("JMP", start))
        self._patch(jz, len(self.code))

    def block(self) -> None:
        self._take_char("{", "'{'")
        self._block_depth += 1
        try:
            while True:
                self._skip()
                if self._peek() == "}":
                    self._i += 1
                    return
                if self._at_end():
                    raise self._error(
                        f"Ожидалось '}}', получено {self._here()}"
                    )
                self.statement()
        finally:
            self._block_depth -= 1

    def _try_assignment(self) -> str | None:
        start = self._i
        if not (self._peek().isalpha() or self._peek() == "_"):
            return None
        while self._peek().isalnum() or self._peek() == "_":
            self._i += 1
        name = self._source[start : self._i]
        self._skip()
        if self._peek() == "=" and not self._source.startswith("==", self._i):
            self._i += 1
            return name
        self._i = start
        return None

    def expression(self) -> Type:
        left = self.comparison()
        while True:
            op = self._match_op(LOGICAL_OPS)
            if not op:
                break
            self._check_operand(left, op)
            right = self.comparison()
            self._require_operands(left, right, op)
            self.code.append((OPCODES[op],))
            left = Type.INT
        return left

    def comparison(self) -> Type:
        left = self.sum()
        while True:
            op = self._match_op(COMPARISON_OPS)
            if not op:
                break
            self._check_operand(left, op)
            right = self.sum()
            self._compare_type(left, right, op)
            self.code.append((OPCODES[op],))
            left = Type.INT
        return left

    def sum(self) -> Type:
        left = self.term()
        while True:
            op = self._match_op(SUM_OPS)
            if not op:
                break
            self._check_operand(left, op)
            right = self.term()
            result_type = self._arith_type(left, right, op)
            self.code.append(("ADD" if op == "+" else "SUB",))
            left = result_type
        return left

    def term(self) -> Type:
        left = self.power()
        while True:
            op = self._match_op(TERM_OPS)
            if not op:
                break
            self._check_operand(left, op)
            right = self.power()
            result_type = self._arith_type(left, right, op)
            self.code.append(
                ("MUL" if op == "*" else "DIV" if op == "/" else "MOD",)
            )
            left = result_type
        return left

    def power(self) -> Type:
        left = self.operand()
        if self._match_op(POWER_OPS):
            self._check_operand(left, "^")
            right = self.operand()
            result_type = self._arith_type(left, right, "^")
            self.code.append(("POW",))
            return result_type
        return left

    def operand(self) -> Type:
        prefixes = self._collect_prefix()
        self._skip()
        char = self._peek()
        if char.isalpha() or char == "_":
            name = self._ident()
            name_pos = self._i - len(name)
            self._skip()
            if self._peek() == "(":
                type_ = self.call(name, name_pos)
            else:
                type_ = self._symbol_type(name, name_pos)
                self.code.append(("LOAD", name))
        elif char.isdigit():
            literal_type, value = self._number()
            self.code.append(("PUSH", value))
            type_ = literal_type
        elif char in ("\"", "'"):
            self.code.append(("PUSH", self._string_literal()))
            type_ = Type.STRING
        elif char == "(":
            self._i += 1
            type_ = self.expression()
            self._take_char(")", "')'")
        else:
            raise self._error(
                "Ожидался операнд: имя, конст, строка, '(' выр ')' "
                "или вызов функции. "
                f"Получено {self._here()}"
            )
        type_ = self.postfix(type_)
        for sign in reversed(prefixes):
            if type_.is_array:
                self._fail_type(
                    f"Унарная операция '{sign}' не применима к массиву"
                )
            if type_ is Type.STRING:
                self._fail_type(
                    f"Унарная операция '{sign}' не применима к строке"
                )
            if sign == "-":
                self.code.append(("NEG",))
            elif sign == "!":
                self.code.append(("NOT",))
                type_ = Type.INT
        return type_

    def call(self, name: str, name_pos: int = -1) -> Type:
        """Разобрать вызов функции.

        Пользовательские функции вызываются отдельной инструкцией ``CALLF``,
        встроенные и внешние — обычной ``CALL``.
        """
        function = self.functions.get(name)
        arg_types = self._parse_arguments(function)
        if name == "print":
            self._check_print(arg_types)
            self.code.append(("PRINT", len(arg_types)))
            return Type.INT
        if name == "input":
            self._check_input(arg_types)
            self.code.append(("INPUT", len(arg_types)))
            return Type.STRING
        if name in DRAW_FUNCTIONS:
            self._check_draw(name, arg_types)
            self.code.append(("DRAW", name, len(arg_types)))
            return Type.INT
        if name in CONVERT_FUNCTIONS:
            self._check_convert(name, arg_types)
            self.code.append(("CONVERT", name))
            return CONVERT_FUNCTIONS[name]
        if name in ("sync", "kill"):
            self._check_goroutine_name(name, arg_types)
            self.code.append((name.upper(), 1 if arg_types else 0))
            return Type.INT
        if function is not None:
            self.code.append(("CALLF", name, len(arg_types)))
            return function.return_type
        # Неизвестное имя: возможно, это внешняя функция, подставленная при
        # запуске. Проверим в конце разбора, не объявилась ли она сама.
        self._late_calls.append((name, name_pos))
        result_type = self._check_call(name, arg_types)
        self.code.append(("CALL", name, len(arg_types)))
        return result_type

    def _parse_arguments(
        self, function: FunctionDef | None = None
    ) -> list[Type]:
        """Разобрать аргументы вызова.

        Если сигнатура функции известна, аргументы проверяются и приводятся к
        нужным типам прямо здесь: преобразование должно идти сразу за кодом
        своего аргумента, иначе оно применится не к тому значению.
        """
        self._take_char("(", "'('")
        arg_types: list[Type] = []
        parameters = function.parameters if function is not None else ()
        self._skip()
        if self._peek() != ")":
            while True:
                arg_pos = self._i
                arg_type = self.expression()
                if function is not None:
                    if len(arg_types) >= len(parameters):
                        self._fail_type(
                            f"Функция '{function.name}' ожидает "
                            f"{len(parameters)} "
                            f"{_plural_args(len(parameters))}, получено "
                            f"{len(arg_types) + 1}"
                        )
                    parameter = parameters[len(arg_types)]
                    if not assignable(parameter.type, arg_type):
                        self._fail_type(
                            f"Аргумент {len(arg_types) + 1} функции "
                            f"'{function.name}' должен иметь тип "
                            f"{parameter.type}, получено {arg_type}",
                            arg_pos,
                        )
                    self._emit_convert(parameter.type, arg_type)
                arg_types.append(arg_type)
                if not self._match_op((",",)):
                    break
        self._take_char(")", "')'")
        if function is not None and len(arg_types) != len(parameters):
            self._fail_type(
                f"Функция '{function.name}' ожидает "
                f"{len(parameters)} {_plural_args(len(parameters))}, "
                f"получено {len(arg_types)}"
            )
        return arg_types

    def _check_goroutine_name(self, name: str, arg_types: list[Type]) -> None:
        """Проверить аргумент ``sync()`` / ``kill()`` — имя горутины."""
        if not arg_types:
            return
        if len(arg_types) > 1:
            self._fail_type(
                f"Функция '{name}' принимает не более 1 аргумента, "
                f"получено {len(arg_types)}"
            )
        if arg_types[0] is not Type.STRING:
            self._fail_type(
                f"Имя горутины должно иметь тип string, "
                f"получено {arg_types[0]}"
            )

    def postfix(self, base: Type) -> Type:
        while True:
            self._skip()
            char = self._peek()
            if char == "[":
                if not base.is_array:
                    self._fail_type("Индексация возможна только для массива")
                self._i += 1
                index_pos = self._i
                index_type = self.expression()
                if index_type is not Type.INT:
                    self._fail_type(
                        f"Индекс массива должен иметь тип int, "
                        f"получено {index_type}",
                        index_pos,
                    )
                self._take_char("]", "']'")
                self.code.append(("INDEX",))
                base = base.element
            elif char == "!" and not self._starts_inequality():
                self._i += 1
                if base is not Type.INT:
                    self._fail_type("Факториал применим только к целым числам")
                self.code.append(("FACT",))
                base = Type.INT
            else:
                return base

    def _check_operand(self, type_: Type, op: str) -> None:
        """Операнд должен быть допустим для операции.

        Строки допустимы только в конкатенации и в сравнениях.
        """
        if type_.is_array:
            self._fail_type(f"Операция '{op}' не применима к массиву")
        if type_ is Type.STRING and not (
            op == "+" or op in COMPARISON_OPS
        ):
            self._fail_type(f"Операция '{op}' не применима к строке")

    def _collect_prefix(self) -> list[str]:
        self._skip()
        prefixes = []
        while self._peek() in PREFIX_OPS:
            if self._peek() == "!" and self._starts_inequality():
                break
            prefixes.append(self._peek())
            self._i += 1
            self._skip()
        return prefixes

    def _ident(self) -> str:
        start = self._i
        self._i += 1
        while self._peek().isalnum() or self._peek() == "_":
            self._i += 1
        return self._source[start : self._i]

    def _number(self) -> tuple[Type, int | float]:
        """Разобрать числовой литерал.

        ``42`` -> int, ``1.5`` -> double, ``1.5f`` -> float, ``1.5d`` -> double.
        Дробная часть и экспонента делают литерал вещественным.
        """
        start = self._i
        while self._peek().isdigit():
            self._i += 1
        is_float = False
        if self._peek() == "." and self._peek(1).isdigit():
            is_float = True
            self._i += 1
            while self._peek().isdigit():
                self._i += 1
        if self._peek() in ("e", "E") and (
            self._peek(1).isdigit()
            or (self._peek(1) in ("+", "-") and self._peek(2).isdigit())
        ):
            is_float = True
            self._i += 1
            if self._peek() in ("+", "-"):
                self._i += 1
            while self._peek().isdigit():
                self._i += 1
        text = self._source[start : self._i]
        if not is_float:
            return Type.INT, int(text)
        suffix = self._peek()
        if suffix in ("f", "F"):
            self._i += 1
            return Type.FLOAT, float(text)
        if suffix in ("d", "D"):
            self._i += 1
            return Type.DOUBLE, float(text)
        return Type.DOUBLE, float(text)

    def _string_literal(self) -> str:
        """Разобрать строковый литерал в кавычках."""
        quote = self._peek()
        self._i += 1
        chars: list[str] = []
        while True:
            char = self._peek()
            if char == "":
                raise self._error("Незакрытая строковая константа")
            if char == quote:
                self._i += 1
                return "".join(chars)
            if char == "\\":
                self._i += 1
                escape = self._peek()
                if escape == "":
                    raise self._error("Незакрытая строковая константа")
                if escape not in STRING_ESCAPES:
                    raise self._error(
                        f"Неизвестная управляющая последовательность '\\{escape}'"
                    )
                chars.append(STRING_ESCAPES[escape])
                self._i += 1
                continue
            chars.append(char)
            self._i += 1


def compile_expression(
    source: str, declared: Iterable[str | tuple[str, Type]] = ()
) -> list[tuple]:
    compiler = Compiler(source, declared)
    compiler.expression()
    if not compiler._at_end():
        raise compiler._error(f"Лишний символ {compiler._peek()!r} после выражения")
    compiler._publish_types()
    return compiler.code


def compile_program(
    source: str, declared: Iterable[str | tuple[str, Type]] = ()
) -> list[tuple]:
    return Compiler(source, declared).program()


def disassemble(code: list[tuple]) -> str:
    lines = []
    for pc, instruction in enumerate(code):
        op, *args = instruction
        rendered = " ".join(str(arg) for arg in args)
        lines.append(f"{pc:04d}  {op:<6}{rendered}")
    return "\n".join(lines)


def _div(left: int, right: int) -> int:
    if right == 0:
        raise CompileRuntimeError("Деление на ноль")
    sign = -1 if (left < 0) != (right < 0) else 1
    return sign * (abs(left) // abs(right))


def _mod(left: int, right: int) -> int:
    if right == 0:
        raise CompileRuntimeError("Деление на ноль")
    return left - _div(left, right) * right


def _fact(value: int) -> int:
    if value < 0:
        raise CompileRuntimeError(f"Факториал отрицательного числа: {value}")
    return math.factorial(value)


def _pop(stack: list, pc: int):
    if not stack:
        raise CompileRuntimeError(f"Стек пуст на инструкции {pc}")
    return stack.pop()


def _as_int(value, role: str) -> int:
    if isinstance(value, Array) or not isinstance(value, int):
        raise CompileRuntimeError(f"{role.capitalize()} должен быть целым числом")
    return value


def _as_number(value, role: str) -> int | float:
    """Проверить, что значение — конечное число (int или float)."""
    if isinstance(value, Array) or not isinstance(value, (int, float)):
        raise CompileRuntimeError(f"{role.capitalize()} должен быть числом")
    if isinstance(value, float) and not math.isfinite(value):
        raise CompileRuntimeError(f"{role.capitalize()} должен быть конечным числом")
    return value


def _as_array(value) -> Array:
    if not isinstance(value, Array):
        raise CompileRuntimeError("Ожидался массив")
    return value


def _checked_index(array: Array, index: int) -> int:
    if not 0 <= index < len(array.items):
        raise CompileRuntimeError(
            f"Индекс {index} выходит за границы массива "
            f"(размер {len(array.items)})"
        )
    return index


def _element(array: Array, index: int) -> int:
    return array.items[_checked_index(array, index)]


def _apply(op: str, left, right):
    if isinstance(left, Array) or isinstance(right, Array):
        raise CompileRuntimeError(f"Операция {op} не применима к массиву")
    if isinstance(left, str) or isinstance(right, str):
        both_strings = isinstance(left, str) and isinstance(right, str)
        if op == "ADD" and both_strings:
            return left + right
        if op in COMPARISON_OPCODES and both_strings:
            return BINARY_OPS[op](left, right)
        raise CompileRuntimeError(f"Операция {op} не применима к строке")
    if op == "DIV":
        # Целочисленное деление — только для целых, иначе обычное.
        if isinstance(left, int) and isinstance(right, int):
            return _div(left, right)
        return left / right
    if op == "MOD":
        return _mod(left, right)
    if op == "POW":
        if right < 0:
            raise CompileRuntimeError("Отрицательная степень")
    return BINARY_OPS[op](left, right)


@dataclass
class Frame:
    """Кадр вызова пользовательской функции."""

    locals: dict
    return_pc: int


@dataclass
class Goroutine:
    """Функция, запущенная в фоне через ``go``."""

    name: str | None
    machine: Machine
    thread: threading.Thread | None = None
    killed: bool = False
    done: bool = False
    error: CompileRuntimeError | None = None


class GoroutineRegistry:
    """Реестр горутин.

    Общий для главной машины и всех её потомков: горутина, запущенная из
    горутины, тоже должна ждаться при ``sync()``.
    """

    def __init__(self) -> None:
        self.named: dict[str, Goroutine] = {}
        self.anonymous: list[Goroutine] = []
        self.lock = threading.Lock()

    def add(self, goroutine: Goroutine) -> None:
        with self.lock:
            if goroutine.name is None:
                self.anonymous.append(goroutine)
            else:
                self.named[goroutine.name] = goroutine

    def all(self) -> list[Goroutine]:
        with self.lock:
            return list(self.named.values()) + list(self.anonymous)

    def get(self, name: str) -> Goroutine | None:
        with self.lock:
            return self.named.get(name)


class Machine:
    """Пошаговый исполнитель байт-кода.

    Машина не знает ничего про GUI: она лишь хранит состояние и умеет
    выполнить одну инструкцию (`step`) или всё сразу (`run`).
    """

    def __init__(
        self,
        code: list[tuple],
        variables: dict | None = None,
        functions: dict | None = None,
        max_steps: int = DEFAULT_MAX_STEPS,
        output: list[str] | None = None,
        goroutines: GoroutineRegistry | None = None,
        input_lines: deque[str] | None = None,
        input_provider: Callable[[], str | None] | None = None,
        drawings: list[dict] | None = None,
        screen: ScreenBuffer | None = None,
        view: Viewport | None = None,
        pointer: Pointer | None = None,
    ) -> None:
        self.code = code
        # Глобальная область. Никогда не переприсваивается: локальные
        # переменные функций живут в self.frames. Иначе ошибка внутри функции
        # оставила бы машину с чужим словарём, и вызывающая сторона потеряла
        # бы все изменения, сделанные до вызова.
        self.variables = {} if variables is None else variables
        self._initial_variables = dict(self.variables)
        self.functions = dict(BUILTIN_FUNCTIONS)
        if functions:
            self.functions.update(functions)
        # Чтение состояния экрана/вида — обычные CALL-функции, но им нужен
        # доступ к этой машине, поэтому они привязываются здесь.
        self.functions.update(
            {
                "screen_width": self._screen_width,
                "screen_height": self._screen_height,
                "view_xmin": self._view_xmin,
                "view_ymin": self._view_ymin,
                "view_xmax": self._view_xmax,
                "view_ymax": self._view_ymax,
                "view_zoom": self._view_zoom,
                "view_step": self._view_step,
                "click_x": self._click_x,
                "click_y": self._click_y,
                "click_ready": self._click_ready,
            }
        )
        self.max_steps = max_steps
        self.stack: list = []
        self.pc = 0
        self.steps = 0
        self.status = "ready"
        self.error: CompileRuntimeError | None = None
        self.result: int | float | str | Array | None = None
        self.last_instruction: tuple | None = None
        self.output: list[str] = [] if output is None else output
        # Команды рисования общие с горутинами: как и output, список
        # передаётся дочерним машинам по ссылке.
        self.drawings: list[dict] = [] if drawings is None else drawings
        self.pen_color = DEFAULT_COLOR
        self.pen_width = DEFAULT_LINEWIDTH
        # Пиксельный экран и вид общие с горутинами: передаются по ссылке.
        self.screen = screen if screen is not None else ScreenBuffer()
        self.view = view if view is not None else Viewport()
        self.pointer = pointer if pointer is not None else Pointer()
        self._pixel_color_cache: dict[str, tuple[int, int, int]] = {}
        self.frames: list[Frame] = []
        self.goroutines = (
            goroutines if goroutines is not None else GoroutineRegistry()
        )
        # Очередь ввода общая с горутинами: строки, добавленные через
        # provide_input(), читает та машина, которая первой дошла до INPUT.
        self.input_lines: deque[str] = (
            deque() if input_lines is None else input_lines
        )
        self.input_provider = input_provider
        self.input_prompt: str | None = None
        # Таблица пользовательских функций — из буфера кода (как .lines).
        self.user_functions = dict(getattr(code, "functions", None) or {})
        self._sync_wait: list[Goroutine] | None = None

    def provide_input(self, text: str) -> None:
        """Положить строку в очередь ввода и разбудить ждущую машину."""
        self.input_lines.append(str(text))
        if self.status == "waiting_input":
            self.status = "paused"

    def input_waiter(self) -> Machine | None:
        """Машина, которая ждёт ввода: главная или одна из горутин."""
        if self.status == "waiting_input":
            return self
        for goroutine in self.goroutines.all():
            if goroutine.machine.status == "waiting_input":
                return goroutine.machine
        return None

    def _goroutine_waits_for_input(self) -> bool:
        """Ждёт ли горутина ввода, которого заведомо нет."""
        return any(
            goroutine.machine.status == "waiting_input"
            and not goroutine.machine.input_lines
            and goroutine.machine.input_provider is None
            for goroutine in self.goroutines.all()
        )

    @property
    def locals(self) -> dict:
        """Локальные переменные текущего вызова (пусто — вне функции)."""
        return self.frames[-1].locals if self.frames else {}

    def _scope_for(self, name: str) -> dict:
        """Область, в которой живёт имя.

        Внутри функции сначала ищется локальная переменная, затем глобальная:
        локальное имя перекрывает глобальное.
        """
        if self.frames and name in self.frames[-1].locals:
            return self.frames[-1].locals
        return self.variables

    def _declare_scope(self) -> dict:
        """Область для объявления: локальная внутри функции, иначе глобальная."""
        return self.frames[-1].locals if self.frames else self.variables

    def reset(self) -> None:
        self.kill_goroutines()
        self.variables.clear()
        self.variables.update(self._initial_variables)
        self.stack = []
        self.pc = 0
        self.steps = 0
        self.status = "ready"
        self.error = None
        self.result = None
        self.last_instruction = None
        # clear(), а не присваивание: списки вывода и рисования общие с
        # горутинами.
        self.output.clear()
        self.drawings.clear()
        self.screen.clear()
        self.pen_color = DEFAULT_COLOR
        self.pen_width = DEFAULT_LINEWIDTH
        self.frames.clear()
        self._sync_wait = None
        self.input_lines.clear()
        self.input_prompt = None

    def _fail(self, error: CompileRuntimeError) -> None:
        self.error = error
        self.status = "error"

    def _finish(self) -> None:
        if len(self.stack) > 1:
            self._fail(
                CompileRuntimeError(
                    f"В конце выполнения стек содержит {len(self.stack)} значений"
                )
            )
            return
        self.result = self.stack[0] if self.stack else None
        self.status = "finished"

    def step(self) -> bool:
        """Выполнить одну инструкцию. False — выполнение остановлено."""
        if self.status in ("finished", "error"):
            return False
        if self.pc >= len(self.code):
            self._finish()
            return False
        if self.steps >= self.max_steps:
            self._fail(
                CompileRuntimeError(
                    "Превышен лимит шагов выполнения (возможен бесконечный цикл)"
                )
            )
            return False

        instruction = self.code[self.pc]
        self.last_instruction = instruction
        self.steps += 1
        try:
            self._execute(instruction)
        except CompileRuntimeError as error:
            self._fail(error)
            return False
        except Exception as error:  # защита GUI от неожиданных ошибок
            self._fail(CompileRuntimeError(f"Ошибка выполнения: {error}"))
            return False

        if self.pc >= len(self.code):
            self._finish()
        elif self.status not in ("finished", "error", "waiting", "waiting_input"):
            self.status = "paused"
        return self.status not in ("finished", "error", "waiting_input")

    def run(self) -> int | Array | None:
        if self.error is not None:
            raise self.error
        if self.status == "finished":
            return self.result
        self.status = "running"
        while self.status not in ("finished", "error"):
            if self.status == "waiting_input":
                break
            # Главная машина ждёт sync(), а горутина — ввода, которого нет:
            # без этого цикл ожидания не смог бы завершиться.
            if self.status == "waiting" and self._goroutine_waits_for_input():
                break
            if not self.step():
                break
        # Если программа ждёт ввода, горутины тоже могут ждать его в очереди:
        # join() здесь завис бы навсегда.
        if self.status != "waiting_input":
            self.join_goroutines()
        if self.error is not None:
            raise self.error
        return self.result

    def snapshot(self) -> dict:
        return {
            "pc": self.pc,
            "code_len": len(self.code),
            "stack": list(self.stack),
            "variables": dict(self.variables),
            "steps": self.steps,
            "status": self.status,
            "error": str(self.error) if self.error else None,
            "result": self.result,
            "instruction": self.last_instruction,
            "output": list(self.output),
            "drawings": [dict(command) for command in self.drawings],
            "pen_color": self.pen_color,
            "pen_width": self.pen_width,
            "screen_width": self.screen.width,
            "screen_height": self.screen.height,
            "screen_revision": self.screen.revision,
            "screen_step": self.screen.step,
            "view": {
                "xmin": self.view.xmin,
                "ymin": self.view.ymin,
                "xmax": self.view.xmax,
                "ymax": self.view.ymax,
                "zoom": self.view.zoom,
                "step": self.view.step,
            },
            "click": {
                "x": self.pointer.x,
                "y": self.pointer.y,
                "ready": self.pointer.ready,
            },
            "input_prompt": self.input_prompt,
            "input_pending": len(self.input_lines),
            "locals": dict(self.locals),
            "frames": len(self.frames),
            "goroutines": [
                {
                    "name": goroutine.name,
                    "status": goroutine.machine.status,
                    "pc": goroutine.machine.pc,
                    "steps": goroutine.machine.steps,
                    "killed": goroutine.killed,
                    "done": goroutine.done,
                }
                for goroutine in self.goroutines.all()
            ],
        }

    # -- горутины -------------------------------------------------------

    def _start_goroutine(self, instruction: tuple, stack: list) -> None:
        """Запустить функцию в фоне: отдельная машина в отдельном потоке."""
        name, function_name, argc = instruction[1], instruction[2], instruction[3]
        args = [_pop(stack, self.pc) for _ in range(argc)][::-1]
        function = self.user_functions.get(function_name)
        if function is None:
            raise CompileRuntimeError(f"Функция '{function_name}' не найдена")
        if name is not None and self.goroutines.get(name) is not None:
            raise CompileRuntimeError(f"Горутина '{name}' уже существует")
        locals_ = dict(zip(function.param_names, args))
        child = Machine(
            self.code,
            self.variables,          # общие глобальные переменные
            self.functions,
            self.max_steps,
            output=self.output,
            drawings=self.drawings,
            goroutines=self.goroutines,
            input_lines=self.input_lines,
            input_provider=self.input_provider,
            screen=self.screen,
            view=self.view,
            pointer=self.pointer,
        )
        child.frames.append(Frame(locals=locals_, return_pc=len(self.code)))
        child.pc = function.entry_pc
        goroutine = Goroutine(name=name, machine=child)
        goroutine.thread = threading.Thread(
            target=self._run_goroutine, args=(goroutine,), daemon=True
        )
        self.goroutines.add(goroutine)
        goroutine.thread.start()
        stack.append(0)

    def _run_goroutine(self, goroutine: Goroutine) -> None:
        """Тело потока горутины: выполняет инструкции, пока не killed."""
        machine = goroutine.machine
        try:
            while not goroutine.killed:
                if machine.status in ("finished", "error"):
                    break
                if not machine.step():
                    if machine.status == "waiting_input":
                        time.sleep(0.001)
                        continue
                    break
        except Exception as error:
            goroutine.error = CompileRuntimeError(f"Ошибка в горутине: {error}")
            machine.status = "error"
        finally:
            if machine.error is not None and goroutine.error is None:
                goroutine.error = machine.error
            goroutine.done = True

    def _select_goroutines(self, name: str | None) -> list[Goroutine]:
        """Горутины с указанным именем; ``None`` — все."""
        if name is None:
            return self.goroutines.all()
        goroutine = self.goroutines.get(name)
        if goroutine is None:
            raise CompileRuntimeError(f"Горутина '{name}' не найдена")
        return [goroutine]

    def _sync_goroutines(self, instruction: tuple, stack: list) -> None:
        """Дождаться горутин.

        Неблокирующая: инструкция не двигает ``pc``, пока горутины не
        закончились. Иначе GUI завис бы намертво и нельзя было бы нажать
        «Остановить».
        """
        if self._sync_wait is None:
            name = _pop(stack, self.pc) if instruction[1] else None
            self._sync_wait = self._select_goroutines(name)
            self.status = "waiting"
            return
        if not all(goroutine.done for goroutine in self._sync_wait):
            time.sleep(0.001)
            # Ожидание не должно съедать лимит шагов.
            self.steps -= 1
            return
        for goroutine in self._sync_wait:
            if goroutine.error is not None:
                raise goroutine.error
        self._sync_wait = None
        stack.append(0)
        self.pc += 1
        self.status = "paused"

    def _kill_goroutines(self, instruction: tuple, stack: list) -> None:
        """Остановить горутины: флаг проверяется между инструкциями."""
        name = _pop(stack, self.pc) if instruction[1] else None
        goroutines = self._select_goroutines(name)
        for goroutine in goroutines:
            goroutine.killed = True
        for goroutine in goroutines:
            if goroutine.thread is not None:
                goroutine.thread.join(timeout=1.0)
        stack.append(0)

    def join_goroutines(self) -> None:
        """Дождаться всех горутин; первая ошибка становится ошибкой машины."""
        goroutines = self.goroutines.all()
        for goroutine in goroutines:
            # Горутина без источника ввода не дождётся строки: иначе join()
            # завис бы навсегда. Превращаем это в понятную ошибку.
            if (
                goroutine.machine.status == "waiting_input"
                and not goroutine.machine.input_lines
                and goroutine.machine.input_provider is None
                and not goroutine.killed
            ):
                goroutine.killed = True
                if goroutine.error is None:
                    goroutine.error = CompileRuntimeError(
                        "Горутина ждёт ввода, но программа завершилась"
                    )
        for goroutine in goroutines:
            if goroutine.thread is not None:
                goroutine.thread.join()
        for goroutine in goroutines:
            if goroutine.error is not None and self.error is None:
                self.error = goroutine.error
                self.status = "error"

    def kill_goroutines(self) -> None:
        """Остановить все горутины."""
        for goroutine in self.goroutines.all():
            goroutine.killed = True
        for goroutine in self.goroutines.all():
            if goroutine.thread is not None:
                goroutine.thread.join(timeout=1.0)

    # -- чтение состояния экрана и вида --------------------------------

    def _screen_width(self) -> int:
        return self.screen.width

    def _screen_height(self) -> int:
        return self.screen.height

    def _view_xmin(self) -> float:
        return float(self.view.xmin)

    def _view_ymin(self) -> float:
        return float(self.view.ymin)

    def _view_xmax(self) -> float:
        return float(self.view.xmax)

    def _view_ymax(self) -> float:
        return float(self.view.ymax)

    def _view_zoom(self) -> float:
        return float(self.view.zoom)

    def _view_step(self) -> int:
        return int(self.view.step)

    def _click_x(self) -> float:
        return float(self.pointer.x)

    def _click_y(self) -> float:
        return float(self.pointer.y)

    def _click_ready(self) -> int:
        return 1 if self.pointer.ready else 0

    def _draw(self, name: str, args: list) -> None:
        """Выполнить команду рисования и записать её для GUI."""
        if name == "screen":
            width = _as_int(args[0], "ширина экрана")
            height = _as_int(args[1], "высота экрана")
            self.screen.resize(width, height)
            # Смена разрешения начинает кадр заново: старый векторный
            # оверлей к новым координатам уже не относится.
            self.drawings.clear()
            self.pen_color = DEFAULT_COLOR
            self.pen_width = DEFAULT_LINEWIDTH
            return
        if name == "pixel":
            x = _as_number(args[0], "координата x")
            y = _as_number(args[1], "координата y")
            color = args[2]
            if not isinstance(color, str):
                raise CompileRuntimeError("pixel: цвет должен быть строкой")
            rgb = self._pixel_color_cache.get(color)
            if rgb is None:
                rgb = parse_pixel_color(color)
                self._pixel_color_cache[color] = rgb
            self.screen.set_pixel(int(x), int(y), rgb)
            return
        if name == "clear":
            self.drawings.append({"op": "clear"})
            self.screen.clear()
            self.pen_color = DEFAULT_COLOR
            self.pen_width = DEFAULT_LINEWIDTH
            return
        if name == "color":
            value = args[0]
            if not isinstance(value, str):
                raise CompileRuntimeError("color: ожидалось имя цвета строкой")
            if not value.strip():
                raise CompileRuntimeError("color: пустое имя цвета")
            self.pen_color = value
            return
        if name == "linewidth":
            width = _as_number(args[0], "толщина линии")
            if width <= 0:
                raise CompileRuntimeError(
                    "linewidth: толщина линии должна быть положительной"
                )
            self.pen_width = width
            return

        if name == "point":
            command = {
                "op": "point",
                "x": _as_number(args[0], "координата x"),
                "y": _as_number(args[1], "координата y"),
            }
        elif name in ("line", "rect"):
            command = {
                "op": name,
                "x1": _as_number(args[0], "координата x1"),
                "y1": _as_number(args[1], "координата y1"),
                "x2": _as_number(args[2], "координата x2"),
                "y2": _as_number(args[3], "координата y2"),
            }
        elif name == "circle":
            radius = _as_number(args[2], "радиус")
            if radius < 0:
                raise CompileRuntimeError("circle: радиус не может быть отрицательным")
            command = {
                "op": "circle",
                "x": _as_number(args[0], "координата x"),
                "y": _as_number(args[1], "координата y"),
                "r": radius,
            }
        elif name == "text":
            value = args[2]
            if not isinstance(value, str):
                raise CompileRuntimeError("text: текст должен быть строкой")
            command = {
                "op": "text",
                "x": _as_number(args[0], "координата x"),
                "y": _as_number(args[1], "координата y"),
                "text": value,
            }
        else:
            raise CompileRuntimeError(f"Неизвестная команда рисования {name!r}")

        command["color"] = self.pen_color
        command["width"] = self.pen_width
        self.drawings.append(command)

    def _execute(self, instruction: tuple) -> None:
        op = instruction[0]
        stack = self.stack
        if op == "PUSH":
            stack.append(instruction[1])
            self.pc += 1
        elif op == "LOAD":
            name = instruction[1]
            scope = self._scope_for(name)
            if name not in scope:
                raise CompileRuntimeError(f"Переменная '{name}' не объявлена")
            stack.append(scope[name])
            self.pc += 1
        elif op == "STORE":
            # Имя либо объявлено компилятором, либо (для байт-кода, собранного
            # вручную) STORE создаёт его в глобальной области.
            name = instruction[1]
            self._scope_for(name)[name] = _pop(stack, self.pc)
            self.pc += 1
        elif op == "DECL":
            name = instruction[1]
            scope = self._declare_scope()
            if name in scope:
                raise CompileRuntimeError(f"Переменная '{name}' уже объявлена")
            scope[name] = _pop(stack, self.pc)
            self.pc += 1
        elif op == "NEWARR":
            size = _as_int(_pop(stack, self.pc), "размер массива")
            if size < 0:
                raise CompileRuntimeError(f"Отрицательный размер массива: {size}")
            kind = instruction[1] if len(instruction) > 1 else "int"
            fill = ARRAY_FILL.get(kind, 0)
            stack.append(Array(items=[fill] * size))
            self.pc += 1
        elif op == "MKARR":
            count = instruction[1]
            items = [stack.pop() for _ in range(count)][::-1]
            stack.append(Array(items))
            self.pc += 1
        elif op == "INDEX":
            index = _as_int(_pop(stack, self.pc), "индекс")
            array = _as_array(_pop(stack, self.pc))
            stack.append(_element(array, index))
            self.pc += 1
        elif op == "SETIDX":
            value = _pop(stack, self.pc)
            index = _as_int(_pop(stack, self.pc), "индекс")
            array = _as_array(_pop(stack, self.pc))
            array.items[_checked_index(array, index)] = value
            self.pc += 1
        elif op == "CONVERT":
            kind = instruction[1]
            stack.append(CONVERTERS[kind](_pop(stack, self.pc)))
            self.pc += 1
        elif op == "PRINT":
            count = instruction[1]
            values = [_pop(stack, self.pc) for _ in range(count)][::-1]
            self.output.append(" ".join(_render(value) for value in values))
            stack.append(0)
            self.pc += 1
        elif op == "DRAW":
            name, argc = instruction[1], instruction[2]
            args = [_pop(stack, self.pc) for _ in range(argc)][::-1]
            self._draw(name, args)
            stack.append(0)
            self.pc += 1
        elif op == "INPUT":
            count = instruction[1] if len(instruction) > 1 else 0
            # Без источника ввода машина не блокируется, а встаёт в
            # состояние waiting_input: GUI успевает спросить строку.
            if not self.input_lines and self.input_provider is None:
                if count and stack:
                    prompt_text = _render(stack[-1])
                    # Повторный step() на той же инструкции не должен
                    # печатать приглашение ещё раз.
                    if self.input_prompt is None:
                        self.output.append(prompt_text)
                    self.input_prompt = prompt_text
                else:
                    self.input_prompt = None
                self.status = "waiting_input"
                self.steps -= 1       # ожидание не съедает лимит шагов
                return
            prompt = _pop(stack, self.pc) if count else None
            if prompt is not None:
                prompt_text = _render(prompt)
                # При ожидании приглашение уже показано, не дублируем его.
                if self.input_prompt is None:
                    self.output.append(prompt_text)
                self.input_prompt = prompt_text
            if self.input_lines:
                value = self.input_lines.popleft()
            else:
                value = self.input_provider()
            if value is None:
                raise CompileRuntimeError("Нет данных для ввода (EOF)")
            self.input_prompt = None
            stack.append(str(value))
            self.pc += 1
            # После успешного ввода машина больше не ждёт: это важно для
            # горутины, которая опрашивает свой status в цикле.
            self.status = "paused"
        elif op == "POP":
            _pop(stack, self.pc)
            self.pc += 1
        elif op == "NEG":
            value = _pop(stack, self.pc)
            if isinstance(value, Array) or not isinstance(value, (int, float)):
                raise CompileRuntimeError(
                    "Унарный минус применим только к числам"
                )
            stack.append(-value)
            self.pc += 1
        elif op == "NOT":
            stack.append(0 if _pop(stack, self.pc) else 1)
            self.pc += 1
        elif op == "JZ":
            if not _pop(stack, self.pc):
                self.pc = instruction[1]
            else:
                self.pc += 1
        elif op == "JMP":
            self.pc = instruction[1]
        elif op == "CALLF":
            # Вызов пользовательской функции: новый кадр, переход на тело.
            name, argc = instruction[1], instruction[2]
            function = self.user_functions.get(name)
            if function is None:
                raise CompileRuntimeError(f"Функция '{name}' не найдена")
            args = [_pop(stack, self.pc) for _ in range(argc)][::-1]
            locals_ = dict(zip(function.param_names, args))
            self.frames.append(Frame(locals=locals_, return_pc=self.pc + 1))
            self.pc = function.entry_pc
            return
        elif op == "RET":
            if not self.frames:
                raise CompileRuntimeError("Оператор RET вне функции")
            frame = self.frames.pop()
            self.pc = frame.return_pc      # значение возврата остаётся на стеке
            return
        elif op == "GO":
            self._start_goroutine(instruction, stack)
            self.pc += 1
        elif op == "SYNC":
            self._sync_goroutines(instruction, stack)
            return
        elif op == "KILL":
            self._kill_goroutines(instruction, stack)
            self.pc += 1
        elif op == "CALL":
            name, argc = instruction[1], instruction[2]
            if name not in self.functions:
                raise CompileRuntimeError(f"Функция '{name}' не найдена")
            args = [_pop(stack, self.pc) for _ in range(argc)][::-1]
            try:
                value = self.functions[name](*args)
            except CompileRuntimeError:
                raise
            except Exception as error:
                raise CompileRuntimeError(
                    f"Ошибка в функции '{name}': {error}"
                ) from error
            stack.append(value)
            self.pc += 1
        elif op == "FACT":
            value = _pop(stack, self.pc)
            if isinstance(value, Array):
                raise CompileRuntimeError("Факториал не применим к массиву")
            stack.append(_fact(value))
            self.pc += 1
        elif op in BINARY_OPS:
            right, left = _pop(stack, self.pc), _pop(stack, self.pc)
            stack.append(_apply(op, left, right))
            self.pc += 1
        else:
            raise CompileRuntimeError(f"Неизвестная инструкция {op!r} (PC {self.pc})")


def execute(
    code: list[tuple],
    variables: dict | None = None,
    functions: dict | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
    input_provider: Callable[[], str | None] | None = None,
) -> int | float | str | Array | None:
    """Выполнить код целиком и вывести накопленный вывод ``print``.

    Вывод печатается даже если выполнение прервалось ошибкой: то, что
    программа напечатала до ошибки, не должно потеряться.

    ``input()`` в CLI читает строку из stdin. В тестах и во встраиваемых
    сценариях источник ввода можно заменить через ``input_provider``.
    """
    machine: Machine | None = None
    printed = 0

    def flush_output() -> None:
        """Напечатать ещё не показанные строки, не теряя их при ошибке."""
        nonlocal printed
        if machine is None:
            return
        while printed < len(machine.output):
            print(machine.output[printed])
            printed += 1

    def provider() -> str:
        # Сначала показываем приглашение и всё, что программа напечатала
        # до ввода, — иначе пользователь не увидит, чего от него ждут.
        flush_output()
        if input_provider is not None:
            value = input_provider()
        else:
            try:
                value = input()
            except EOFError as error:
                raise CompileRuntimeError(
                    "Нет данных для ввода (EOF)"
                ) from error
        if value is None:
            raise CompileRuntimeError("Нет данных для ввода (EOF)")
        return value

    machine = Machine(
        code,
        variables,
        functions,
        max_steps,
        input_provider=provider,
    )
    try:
        return machine.run()
    finally:
        flush_output()


def _looks_like_program(source: str) -> bool:
    stripped = source.lstrip()
    if stripped.startswith("{") or ";" in stripped:
        return True
    for word in KEYWORDS:
        if stripped.startswith(word):
            nxt = stripped[len(word) : len(word) + 1]
            if nxt == "" or not (nxt.isalnum() or nxt == "_"):
                return True
    return bool(re.match(r"[A-Za-z_]\w*\s*=(?!=)", stripped))


def _render(value) -> str:
    return repr(value) if isinstance(value, Array) else str(value)


def main(argv: list[str]) -> int:
    run = "--run" in argv[1:]
    args = [a for a in argv[1:] if a != "--run"]
    if not args:
        print(
            "Использование: stack_compiler.py [--run имя=значение ...] "
            "<выражение | программа>"
        )
        return 2
    source = args[-1]
    variables: dict = {}
    for arg in args[:-1]:
        name, _, value = arg.partition("=")
        variables[name] = int(value)
    program = _looks_like_program(source)
    try:
        code = (
            compile_program(source, declared=variables.keys())
            if program
            else compile_expression(source, declared=variables.keys())
        )
    except CompileError as error:
        print(f"Ошибка компиляции: {error.message}")
        print(error)
        return 1
    print(disassemble(code))
    if run:
        try:
            result = execute(code, variables)
        except CompileRuntimeError as error:
            print(f"Ошибка выполнения: {error}")
            return 1
        if result is not None:
            print(f"Результат: {result}")
        if program:
            rendered = ", ".join(
                f"{k}={_render(v)}" for k, v in sorted(variables.items())
            )
            print(f"Переменные: {rendered if rendered else 'нет'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))