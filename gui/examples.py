"""Небольшие примеры программ для GUI.

В языке переменная обязана быть объявлена (``int x;``) до первого
использования, а области видимости нет: объявление действует до конца
программы. Поэтому переменные, которые нужны внутри цикла, объявляются
перед циклом.
"""

EXAMPLES = {
    "Факториал": """\
int n = 5;
int result = 1;
int i = 1;
while i <= n {
    result = result * i;
    i = i + 1;
}
print("факториал", n, "равен", result);
""",
    "Фибоначчи": """\
int n = 10;
int a = 0;
int b = 1;
int i = 0;
int t = 0;
while i < n {
    t = a + b;
    a = b;
    b = t;
    i = i + 1;
}
print("a =", a, "b =", b);
""",
    "НОД": """\
int a = 48;
int b = 18;
int t = 0;
while b != 0 {
    t = b;
    b = a % b;
    a = t;
}
print("НОД =", a);
""",
    "Вложенные условия": """\
int x = 7;
int y = 0;
if x > 5 {
    if x > 6 {
        y = 1;
    } else {
        y = 2;
    }
} else {
    y = 3;
}
print("y =", y);
""",
    "Массивы": """\
int squares[5];
int i = 0;
int sum = 0;
while i < 5 {
    squares[i] = i * i;
    i = i + 1;
}
i = 0;
while i < 5 {
    sum = sum + squares[i];
    i = i + 1;
}
print("сумма квадратов =", sum);
""",
    "Вещественные числа": """\
double pi = 3.14159;
float half = 0.5f;
double r = 2.0;
double area = pi * r * r;
print("площадь круга =", area);
print("половина =", half);
print("корень из 2 =", sqrt(2));
""",
    "Строки": """\
string greeting = "привет";
string name = "мир";
string message = greeting + ", " + name + "!";
print(message);
print("длина сравнения:", message == greeting);
""",
    "Ввод и вывод": """\
string name = input("Как вас зовут? ");
int age = int(input("Сколько вам лет? "));
print("Привет,", name + "! Через год вам будет", age + 1);
""",
    "Функции": """\
func int fact(int n) {
    if n <= 1 {
        return 1;
    }
    return n * fact(n - 1);
}

func int twice(int x) {
    return x * 2;
}

int f = fact(5);
print("5! =", f);
print("2 * 21 =", twice(21));
""",
    "Горутины": """\
func int count(int n) {
    int i = 0;
    int s = 0;
    while i < n {
        s = s + i;
        i = i + 1;
    }
    return s;
}

go worker = count(1000);
go other = count(10);
sync();
print("горутины закончились");
""",
    "Графика: дом": """\
linewidth(2);
color("black");
rect(120, 160, 400, 360);
line(120, 160, 260, 60);
line(260, 60, 400, 160);
rect(240, 250, 300, 360);
rect(150, 200, 200, 250);
circle(350, 225, 25);
color("blue");
text(150, 380, "Дом");
""",
    "Графика: парабола": """\
color("blue");
linewidth(2);
int x = -300;
int y = 0;
while x <= 300 {
    y = x * x / 1000;
    point(320 + x, 430 - y);
    x = x + 5;
}
""",
    "Графика: узор": """\
linewidth(2);
int i = 0;
while i < 12 {
    if i % 2 == 0 {
        color("red");
    } else {
        color("blue");
    }
    circle(320, 240, 20 + i * 15);
    i = i + 1;
}
""",
    "Мандельбрум: траектория одной точки": """\
double cx = -0.6;
double cy = 0.3;
double zx = 0.0;
double zy = 0.0;
double x = 0.0;
double y = 0.0;
int i = 0;
int max_iter = 256;
linewidth(3);
line(120.0, 240.0, 520.0, 240.0);
line(320.0, 40.0, 320.0, 440.0);
while i < max_iter {
    x = zx * zx - zy * zy + cx;
    y = 2 * zx * zy + cy;
    if x * x + y * y > 4 {
        i = max_iter - 1;
    }
    line(x * 100.0 + 320, y * 100.0 + 240, zx * 100.0 + 320, zy * 100.0 + 240);
    zx = x;
    zy = y;
    i = i + 1;
}
""",
    "Мандельбрум: несколько траекторий": """\
string col1 = "red";
string col2 = "blue";
string col3 = "green";
string col4 = "purple";
string col5 = "orange";
string col6 = "cyan";

func int draw_trajectory(double cx, double cy, string col) {
    color(col);
    double zx = 0.0;
    double zy = 0.0;
    double x = 0.0;
    double y = 0.0;
    int i = 0;
    while i < 256 {
        x = zx * zx - zy * zy + cx;
        y = 2 * zx * zy + cy;
        if x * x + y * y > 4 {
            i = 255;
        }
        line(x * 100.0 + 320, y * 100.0 + 240, zx * 100.0 + 320, zy * 100.0 + 240);
        zx = x;
        zy = y;
        i = i + 1;
    }
    return 0;
}

linewidth(3);
color("black");
line(120.0, 240.0, 520.0, 240.0);
line(320.0, 40.0, 320.0, 440.0);
go t1 = draw_trajectory(-0.6, 0.3, col1);
go t2 = draw_trajectory(-0.4, -0.8, col2);
go t3 = draw_trajectory(0.5, 0.0, col3);
go t4 = draw_trajectory(0.35, 0.8, col4);
go t5 = draw_trajectory(-1.3, 0.7, col5);
go t6 = draw_trajectory(0.9, -0.7, col6);
sync();
""",
    "Мандельброт: полный экран": """\
screen(640, 480);

string palette[16];
palette[0] = "#000814";
palette[1] = "#001d3d";
palette[2] = "#003566";
palette[3] = "#004b87";
palette[4] = "#0066a8";
palette[5] = "#0081b0";
palette[6] = "#2a9d8f";
palette[7] = "#57cc99";
palette[8] = "#80ed99";
palette[9] = "#c7f9cc";
palette[10] = "#ffd166";
palette[11] = "#f4a261";
palette[12] = "#e76f51";
palette[13] = "#d62828";
palette[14] = "#9d0208";
palette[15] = "#370617";

int w = screen_width();
int h = screen_height();
int step = view_step();
double xmin = view_xmin();
double ymin = view_ymin();
double xmax = view_xmax();
double ymax = view_ymax();
double zoom = view_zoom();
int max_iter = 32;
while zoom > 1.0 {
    max_iter = max_iter + 16;
    zoom = zoom / 2.0;
}
if max_iter > 256 {
    max_iter = 256;
}

int px = 0;
int py = 0;
int i = 0;
int hit = 0;
int escaped = 0;
double cx = 0.0;
double cy = 0.0;
double zx = 0.0;
double zy = 0.0;
double x = 0.0;
double y = 0.0;

while py < h {
    px = 0;
    while px < w {
        cx = xmin + (px + 0.5) * (xmax - xmin) / double(w);
        cy = ymin + (py + 0.5) * (ymax - ymin) / double(h);
        zx = 0.0;
        zy = 0.0;
        i = 0;
        hit = 0;
        escaped = 0;
        while i < max_iter {
            x = zx * zx - zy * zy + cx;
            y = 2.0 * zx * zy + cy;
            if x * x + y * y > 4.0 {
                escaped = 1;
                hit = i;
                i = max_iter;
            }
            zx = x;
            zy = y;
            i = i + 1;
        }
        if escaped == 1 {
            pixel(px, py, palette[hit % 16]);
        } else {
            pixel(px, py, "#000000");
        }
        px = px + step;
    }
    py = py + step;
}
""",
    "Мандельброт: клик — траектория": """\
screen(640, 480);
line(120.0, 240.0, 520.0, 240.0);
line(320.0, 40.0, 320.0, 440.0);

int w = screen_width();
int h = screen_height();
double xmin = view_xmin();
double ymin = view_ymin();
double xmax = view_xmax();
double ymax = view_ymax();

func double to_sx(double re) {
    return (re - xmin) / (xmax - xmin) * double(w);
}

func double to_sy(double im) {
    return (im - ymin) / (ymax - ymin) * double(h);
}

int block = 8;
int bx = 0;
int by = 0;
int px = 0;
int py = 0;
int i = 0;
int escaped = 0;
double c_x = 0.0;
double c_y = 0.0;
double zx = 0.0;
double zy = 0.0;
double x = 0.0;
double y = 0.0;
string blk_color = "black";
int n = 0;
int max_iter = 256;
double cx = 0.0;
double cy = 0.0;
double nx = 0.0;
double ny = 0.0;

if view_step() == 16 {
while by < h {
    bx = 0;
    while bx < w {
        c_x = xmin + (bx + block / 2.0) / double(w) * (xmax - xmin);
        c_y = ymin + (by + block / 2.0) / double(h) * (ymax - ymin);
        i = 0;
        escaped = 0;
        zx = 0.0;
        zy = 0.0;
        x = 0.0;
        y = 0.0;
        while i < 20 {
            x = zx * zx - zy * zy + c_x;
            y = 2.0 * zx * zy + c_y;
            if x * x + y * y > 4.0 {
                escaped = 1;
                i = 20;
            }
            zx = x;
            zy = y;
            i = i + 1;
        }
        if escaped == 1 {
            blk_color = "red";
        } else {
            blk_color = "black";
        }
        px = bx;
        while px < bx + block {
            py = by;
            while py < by + block {
                pixel(px, py, blk_color);
                py = py + 1;
            }
            px = px + 1;
        }
        bx = bx + block;
    }
    by = by + block;
}
}

cx = click_x();
cy = click_y();
n = 0;
max_iter = 256;
zx = cx;
zy = cy;
linewidth(3);
color("#ffd166");
while n < max_iter {
    nx = zx * zx - zy * zy + cx;
    ny = 2.0 * zx * zy + cy;
    if nx * nx + ny * ny > 4.0 {
        n = max_iter;
    } else {
        line(to_sx(zx), to_sy(zy), to_sx(nx), to_sy(ny));
        zx = nx;
        zy = ny;
        n = n + 1;
    }
}
color("#ffffff");
circle(to_sx(cx), to_sy(cy), 5.0);
""",
}
