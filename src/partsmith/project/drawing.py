"""Pintar el esquema: en SVG para la página y para imprimir, y en PNG para quien solo ve imágenes.

Los nombres los escribe otro. En el SVG todo texto se escapa, y ningún color sale del documento: el
nombre del color elige uno de la tabla de aquí, o ninguno.
"""

from __future__ import annotations

import io
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from xml.sax.saxutils import escape, quoteattr

from PIL import Image, ImageDraw

from partsmith.project.models import Wire
from partsmith.project.schematic import (
    BADGE,
    MARGIN,
    NAME,
    NOTE_SIZE,
    PIN_SIZE,
    TITLE_LINE,
    TITLE_SIZE,
    PinRow,
    Schematic,
    Spot,
    Trace,
    UnitBox,
    fitted,
    font,
    text_width,
)

PAPER, SUNK, INK, QUIET, LINE = "#ffffff", "#f4f4f2", "#141414", "#666663", "#cfcfcb"
UNSAID = "#9a9a96"
COLOURS = {
    "black": "#1c1c1c",
    "brown": "#8a5a33",
    "red": "#d92d20",
    "orange": "#f0801a",
    "yellow": "#f2c71a",
    "green": "#2e9e4f",
    "blue": "#2867d9",
    "purple": "#8347c4",
    "violet": "#8347c4",
    "grey": "#8c8c88",
    "gray": "#8c8c88",
    "white": "#f7f7f4",
    "pink": "#ee8fb5",
}
CORNER = 6.0
#: Lo más que mide de lado una imagen: por encima, quien la mira la encoge igual.
MAX_PIXELS = 3000
PNG_SCALE = 1.6
TABLE_ROW, TABLE_SIZE = 22.0, 12.0


def paint(wire: Wire) -> str:
    """El color con el que se dibuja. El primero que se entienda: «white/blue» es blanco."""
    words = re.findall(r"[a-z]+", wire.colour.lower())
    return next((COLOURS[word] for word in words if word in COLOURS), UNSAID)


def thickness(wire: Wire) -> float:
    """Más grueso el que más cobre lleva, sin llegar a la escala real."""
    millimetres: float = 0.127 * 92 ** ((36 - wire.awg) / 39)
    return round(1.2 + 1.3 * millimetres, 2)


# --- SVG -----------------------------------------------------------------------------------------


def to_svg(drawing: Schematic, *, table: bool = True) -> str:
    """Con `table`, una hoja entera que se puede imprimir. Sin ella, solo el dibujo.

    Los colores van como atributos: la página los cambia con sus estilos, y fuera de ella se ve bien
    sin ninguno.
    """
    rows = _table(drawing) if table else None
    width, height = _sheet(drawing, rows)
    label = quoteattr(_printable(f"Wiring of {drawing.title}"))
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_n(width)} {_n(height)}" '
        f'width="{_n(width)}" height="{_n(height)}" '
        f'font-family="Open Runde, system-ui, sans-serif" role="img" aria-label={label}>'
    ]
    if rows is not None:
        parts.append(f'<rect width="100%" height="100%" fill="{PAPER}"/>')
    parts += [_svg_trace(trace) for trace in drawing.traces]
    parts += [_svg_box(box) for box in drawing.boxes]
    parts += [_svg_badges(trace) for trace in drawing.traces]
    if rows is not None:
        parts += [_svg_text(line) for line in rows.lines]
    parts.append("</svg>")
    return "\n".join(parts)


def _n(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def _svg_trace(trace: Trace) -> str:
    wide = thickness(trace.wire)
    line = " ".join(_rounded(route) for route in trace.paths)
    return (
        f'<g class="wire" data-wire="{escape(trace.wire.id)}" fill="none" stroke-linecap="round">'
        f'<path class="halo" d="{line}" stroke="{PAPER}" stroke-width="{_n(wide + 5)}"/>'
        f'<path class="edge" d="{line}" stroke="{QUIET}" stroke-width="{wide + 1.2:.2f}"/>'
        f'<path class="core" d="{line}" stroke="{paint(trace.wire)}" stroke-width="{wide:.2f}"/>'
        f'<path class="touch" d="{line}" stroke="transparent" stroke-width="16"/></g>'
    )


def _svg_badges(trace: Trace) -> str:
    marks = "".join(
        f'<circle class="mark-back" cx="{_n(x)}" cy="{_n(y)}" r="{_n(BADGE)}" fill="{PAPER}" '
        f'stroke="{INK}"/><text class="ink" x="{_n(x)}" y="{_n(y + 3.4)}" text-anchor="middle" '
        f'font-size="{9.5 if trace.number < 100 else 7.5}" font-weight="600" fill="{INK}">'
        f"{trace.number}</text>"
        for x, y in trace.badges
    )
    return f'<g class="number" data-wire="{escape(trace.wire.id)}">{marks}</g>'


def _svg_box(box: UnitBox) -> str:
    lines = [
        f'<g class="unit" data-unit="{escape(box.unit)}">'
        f"<title>{_clean(f'{box.unit}: {box.title}')}</title>"
        f'<rect class="case" x="{_n(box.x)}" y="{_n(box.y)}" width="{_n(box.width)}" '
        f'height="{_n(box.height)}" rx="10" fill="{SUNK}" stroke="{LINE}"/>'
    ]
    lines += [_svg_text(line) for line in _writing(box)]
    lines += [
        f'<circle class="pin-dot" cx="{_n(x)}" cy="{_n(y)}" r="3" fill="{INK}"/>'
        for x, y in _dots(box)
    ]
    return "".join(lines) + "</g>"


def _svg_text(line: _Text) -> str:
    kind = "quiet-ink" if line.colour == QUIET else "ink"
    weight = ' font-weight="600"' if line.bold else ""
    return (
        f'<text class="{kind}" x="{_n(line.x)}" y="{_n(line.y)}" text-anchor="{line.anchor}" '
        f'font-size="{_n(line.size)}"{weight} fill="{line.colour}">{_clean(line.text)}</text>'
    )


def _clean(text: str) -> str:
    return escape(_printable(text))


def _printable(text: str) -> str:
    """Sin los caracteres de control, que un XML no admite ni escapados."""
    return "".join(letter if letter.isprintable() else " " for letter in text)


def _rounded(route: Sequence[Spot]) -> str:
    """El trazo con las esquinas suaves, sin pasarse en los tramos cortos."""
    path = [f"M{_n(route[0][0])} {_n(route[0][1])}"]
    for before, corner, after in zip(route, route[1:], route[2:], strict=False):
        radius = min(CORNER, _length(before, corner) / 2, _length(corner, after) / 2)
        enter, leave = _towards(corner, before, radius), _towards(corner, after, radius)
        path.append(f"L{_n(enter[0])} {_n(enter[1])}")
        path.append(f"Q{_n(corner[0])} {_n(corner[1])} {_n(leave[0])} {_n(leave[1])}")
    path.append(f"L{_n(route[-1][0])} {_n(route[-1][1])}")
    return "".join(path)


def _length(a: Spot, b: Spot) -> float:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _towards(origin: Spot, target: Spot, far: float) -> Spot:
    part = far / (_length(origin, target) or 1.0)
    return (
        origin[0] + (target[0] - origin[0]) * part,
        origin[1] + (target[1] - origin[1]) * part,
    )


# --- lo que comparten los dos --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Text:
    x: float
    y: float
    text: str
    size: float
    colour: str = INK
    anchor: str = "start"
    bold: bool = False


@dataclass(frozen=True, slots=True)
class _Table:
    lines: tuple[_Text, ...]
    width: float
    height: float


def _writing(box: UnitBox) -> list[_Text]:
    room = box.width - 20
    middle = box.x + box.width / 2
    name = fitted(box.unit, TITLE_SIZE, room)
    lines = [
        _Text(middle, box.y + 20, name, TITLE_SIZE, anchor="middle", bold=True),
        *(
            _Text(middle, box.y + NAME + 7 + TITLE_LINE * index, line, NOTE_SIZE, QUIET, "middle")
            for index, line in enumerate(box.heading)
        ),
    ]
    for pin in box.pins:
        shared = any(other is not pin and other.y == pin.y for other in box.pins)
        text = fitted(pin.name, PIN_SIZE, room / 2 - 4 if shared else room)
        lines.append(_pin_text(box, pin, text))
    return lines


def _pin_text(box: UnitBox, pin: PinRow, text: str) -> _Text:
    y = pin.y + 4
    if pin.left and pin.right:
        return _Text(box.x + box.width / 2, y, text, PIN_SIZE, anchor="middle")
    if pin.left:
        return _Text(box.x + 10, y, text, PIN_SIZE)
    return _Text(box.x + box.width - 10, y, text, PIN_SIZE, anchor="end")


def _dots(box: UnitBox) -> list[Spot]:
    west = [(box.x, y) for pin in box.pins for y in pin.left]
    return west + [(box.x + box.width, y) for pin in box.pins for y in pin.right]


def _table(drawing: Schematic) -> _Table:
    """Cada número con su cable: es lo que se tiene delante al cortarlos y etiquetarlos."""
    head = ("", "From", "To", "Colour", "AWG", "Length")
    rows = [
        (
            str(trace.number),
            f"{trace.wire.start.unit} {trace.wire.start.pin}",
            f"{trace.wire.end.unit} {trace.wire.end.pin}",
            trace.wire.colour or "any",
            str(trace.wire.awg),
            f"{trace.wire.length:g} mm",
        )
        for trace in drawing.traces
    ]
    limits = (40.0, 260.0, 260.0, 130.0, 50.0, 80.0)
    widths = [
        min(limit, max(text_width(row[index], TABLE_SIZE) for row in [head, *rows]))
        for index, limit in enumerate(limits)
    ]
    top = drawing.height + 16
    lines: list[_Text] = []
    for number, row in enumerate([head, *rows]):
        x = MARGIN
        for index, (cell, wide) in enumerate(zip(row, widths, strict=True)):
            quiet = number == 0
            text = fitted(cell, TABLE_SIZE, wide)
            colour = QUIET if quiet else INK
            y = top + number * TABLE_ROW
            lines.append(_Text(x, y, text, TABLE_SIZE, colour, bold=index == 0))
            x += wide + 20
    bottom = top + (len(rows) + 1) * TABLE_ROW
    wide = sum(widths) + 20 * (len(widths) - 1) + 2 * MARGIN
    if drawing.unwired:
        note = "Without wires: " + ", ".join(drawing.unwired)
        room = max(wide, drawing.width) - 2 * MARGIN
        lines.append(_Text(MARGIN, bottom, fitted(note, TABLE_SIZE, room), TABLE_SIZE, QUIET))
        bottom += TABLE_ROW
    return _Table(tuple(lines), wide, bottom - drawing.height)


def _sheet(drawing: Schematic, rows: _Table | None) -> tuple[float, float]:
    if rows is None:
        return drawing.width, drawing.height
    return max(drawing.width, rows.width), drawing.height + rows.height


# --- PNG -----------------------------------------------------------------------------------------


#: Lo que en una patilla o un título tiene una forma corriente de escribirse sin el signo.
_SPELLED = {"×": "x", "–": "-", "—": "-", "→": ">", "Ω": "ohm", "µ": "u", "μ": "u"}


def legible(text: str) -> str:
    """El texto con las letras que tiene la fuente de Pillow, que no trae ni la eñe.

    Sin acento se sigue entendiendo; un cuadrado vacío, no. Lo que no tiene arreglo sale como «?».
    """
    return "".join(_spelled(letter) for letter in _printable(text))


@lru_cache(maxsize=1024)
def _spelled(letter: str) -> str:
    if letter.isascii() or _has_glyph(letter):
        return letter
    if letter in _SPELLED:
        return _SPELLED[letter]
    base = unicodedata.normalize("NFKD", letter).encode("ascii", "ignore").decode()
    return base or ("" if unicodedata.combining(letter) else "?")


def _has_glyph(letter: str) -> bool:
    # U+FFFF no es ningún carácter: lo que se dibuja para él es el cuadrado de lo que falta.
    drawn, missing = (font(24).getmask(one) for one in (letter, "\uffff"))
    return (drawn.size, bytes(drawn)) != (missing.size, bytes(missing))


def to_png(drawing: Schematic) -> bytes:
    rows = _table(drawing)
    width, height = _sheet(drawing, rows)
    final = min(PNG_SCALE, MAX_PIXELS / max(width, height))
    # Al doble y encogido: Pillow no suaviza las líneas.
    scale = final * 2
    picture = Image.new("RGB", (round(width * scale), round(height * scale)), PAPER)
    draw = ImageDraw.Draw(picture)

    def scaled(route: Sequence[Spot]) -> list[Spot]:
        return [(x * scale, y * scale) for x, y in route]

    def disc(spot: Spot, radius: float, fill: str, outline: str | None = None) -> None:
        x, y = spot
        box = [
            (x - radius) * scale,
            (y - radius) * scale,
            (x + radius) * scale,
            (y + radius) * scale,
        ]
        draw.ellipse(box, fill=fill, outline=outline, width=round(scale))

    def write(line: _Text) -> None:
        letters = font(line.size * scale)
        anchor = {"start": "ls", "middle": "ms", "end": "rs"}[line.anchor]
        # La letra que trae Pillow no tiene negrita: se engorda con el mismo color.
        weight = round(0.35 * scale) if line.bold else 0
        draw.text(
            (line.x * scale, line.y * scale),
            legible(line.text),
            font=letters,
            fill=line.colour,
            anchor=anchor,
            stroke_width=weight,
            stroke_fill=line.colour,
        )

    for trace in drawing.traces:
        wide = thickness(trace.wire)
        for extra, colour in ((5.0, PAPER), (1.2, QUIET), (0.0, paint(trace.wire))):
            pen = max(1, round((wide + extra) * scale))
            for route in trace.paths:
                for start, end in pairwise(scaled(route)):
                    draw.line([start, end], fill=colour, width=pen)
                # Sin esto, en cada esquina falta un cuadradito.
                for spot in route[1:-1]:
                    disc(spot, (wide + extra) / 2, colour)
    for box in drawing.boxes:
        corners = scaled([(box.x, box.y), (box.x + box.width, box.y + box.height)])
        draw.rounded_rectangle(
            [*corners[0], *corners[1]], 10 * scale, fill=SUNK, outline=LINE, width=round(scale)
        )
        for line in _writing(box):
            write(line)
        for spot in _dots(box):
            disc(spot, 3, INK)
    for trace in drawing.traces:
        for spot in trace.badges:
            disc(spot, BADGE, PAPER, INK)
            size = 9.5 if trace.number < 100 else 7.5
            write(
                _Text(spot[0], spot[1] + 3.4, str(trace.number), size, anchor="middle", bold=True)
            )
    for line in rows.lines:
        write(line)
    picture = picture.resize(
        (round(width * final), round(height * final)), Image.Resampling.LANCZOS
    )
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
