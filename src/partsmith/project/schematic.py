"""El esquema: qué se une con qué, colocado para que se lea (ADR 0010).

Aquí se decide dónde va cada caja y por dónde pasa cada cable. Pintarlo es cosa de `drawing.py`. No
sale de datos nuevos: son las mismas patillas y los mismos cables que se comprueban.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import pairwise, zip_longest

import numpy as np
from PIL import ImageFont

from partsmith.errors import ProjectError
from partsmith.mesh import Floats
from partsmith.models import Severity
from partsmith.project.circuit import Circuit, wire_keys
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.models import PinRole, Project, Wire

Key = tuple[str, str]
Spot = tuple[float, float]

ROW = 24.0
NAME, TITLE_LINE = 28.0, 14.0
FOOT = 8.0
GAP = 30.0
MARGIN = 16.0
#: Entre dos cables que bajan en paralelo cabe el número de uno de ellos.
TRACK = 20.0
PAD = 22.0
#: Lo que se separan los cables que salen de una misma patilla.
SLOT = 12.0
#: Dos horizontales más juntas que esto parecen la misma. Cabe una entre dos de una patilla.
CLEAR = SLOT / 2
BADGE = 8.0
NARROWEST, WIDEST = 112.0, 230.0
#: Un título más largo que esto se parte en dos en vez de ensanchar la caja.
TITLE_ROOM = 140.0
TITLE_SIZE, NOTE_SIZE, PIN_SIZE = 13.0, 11.0, 12.0
#: Cruces por cable a partir de los cuales se quitan trazos de en medio.
TANGLED = 1.0
#: El renglón de los cables cortados. Ningún identificador de cable empieza así.
CUT = "/cut"


@dataclass(frozen=True, slots=True)
class PinRow:
    name: str
    y: float
    #: A qué alturas le llegan cables por cada lado. El nombre va pegado a ellos.
    left: tuple[float, ...]
    right: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class UnitBox:
    unit: str
    title: str
    #: El título, ya partido para que quepa.
    heading: tuple[str, ...]
    x: float
    y: float
    width: float
    height: float
    pins: tuple[PinRow, ...]


@dataclass(frozen=True, slots=True)
class Trace:
    """El dibujo de un cable. Con dos trazos, está cortado: cada extremo lleva su número."""

    wire: Wire
    number: int
    paths: tuple[tuple[Spot, ...], ...]
    badges: tuple[Spot, ...]


@dataclass(frozen=True, slots=True)
class Schematic:
    title: str
    width: float
    height: float
    boxes: tuple[UnitBox, ...]
    traces: tuple[Trace, ...]
    #: Unidades sin ningún cable: no se dibujan, pero se dicen.
    unwired: tuple[str, ...]
    crossings: int


def wired(project: Project) -> bool:
    """Si hay un esquema que enseñar."""
    return bool(project.wires) and not _contradicts(project)


def schematic(project: Project) -> Schematic:
    if _contradicts(project):
        raise ProjectError("the document contradicts itself: fix that before drawing its wires")
    if not project.wires:
        raise ProjectError("this project has no wires to draw yet")
    circuit = Circuit(project)
    kinds = {wire.id: circuit.net_of[wire_keys(wire)[0]].kind for wire in project.wires}
    best, tangled = _draw(project, circuit, set())
    cut: set[str] = set()
    # Un cable cortado se sigue por su número, que cuesta más que seguir un trazo: solo se corta
    # donde hay un lío, primero las masas, y si así se quitan cruces de verdad.
    for kind in ("ground", "power"):
        extra = {name for name in tangled if kinds[name] == kind}
        if not extra:
            continue
        drawn, still = _draw(project, circuit, cut | extra)
        if drawn.crossings < best.crossings:
            best, tangled, cut = drawn, still, cut | extra
    return best


def _contradicts(project: Project) -> bool:
    return any(issue.severity is Severity.ERROR for issue in check_coherence(project))


# --- letra ---------------------------------------------------------------------------------------


@lru_cache(maxsize=16)
def font(size: float) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def text_width(text: str, size: float) -> float:
    """Lo que ocupa, con margen: la página lo escribe con otra letra algo más ancha."""
    wide = sum(unicodedata.east_asian_width(letter) in "WF" for letter in text)
    return font(size).getlength(text) * 1.1 + wide * size * 0.6


def fitted(text: str, size: float, room: float) -> str:
    if text_width(text, size) <= room:
        return text
    while text and text_width(text + "…", size) > room:
        text = text[:-1]
    return text.rstrip() + "…"


def wrapped(text: str, size: float, room: float) -> tuple[str, ...]:
    """En una línea o en dos, partido entre palabras. Lo que no quepa se corta."""
    words = text.split()
    first = ""
    while words and text_width(f"{first} {words[0]}".strip(), size) <= room:
        first = f"{first} {words.pop(0)}".strip()
    if not first:
        return (fitted(text, size, room),)
    return (first, fitted(" ".join(words), size, room)) if words else (first,)


# --- columnas ------------------------------------------------------------------------------------


def _columns(project: Project, circuit: Circuit) -> list[list[list[str]]]:
    """Las unidades de cada circuito separado, por columnas desde su fuente.

    La columna es a cuántos cables está de la fuente. Así ningún cable se salta una: une dos
    columnas seguidas o se queda en la suya, y no hay que esquivar cajas.
    """
    near: dict[str, dict[str, None]] = {}
    for wire in project.wires:
        near.setdefault(wire.start.unit, {})[wire.end.unit] = None
        near.setdefault(wire.end.unit, {})[wire.start.unit] = None
    gives, takes = set[str](), set[str]()
    for net in circuit.nets:
        gives |= {pin.unit for pin in net.sources}
        takes |= {pin.unit for pin in net.having(PinRole.POWER_IN)}
    supplies = {
        unit
        for unit, component in circuit.component.items()
        if circuit.kinds[component] == "supply"
    }
    order = [unit.id for unit in project.units if unit.id in near]
    left = dict.fromkeys(order)
    circuits: list[list[list[str]]] = []
    while left:
        group = _reached([next(iter(left))], near)
        members = [name for name in order if name in group]
        # Una placa que saca 3,3 V también da tensión, pero la toma de otra: no empieza ella.
        first = (
            [name for name in members if name in (gives | supplies) - takes]
            or [name for name in members if name in gives]
            or [max(members, key=lambda name: len(near[name]))]
        )
        far = _reached(first, near)
        columns: list[list[str]] = [[] for _ in range(max(far.values()) + 1)]
        for name in members:
            columns[far[name]].append(name)
            del left[name]
        circuits.append(columns)
    return circuits


def _reached(first: Sequence[str], near: Mapping[str, Iterable[str]]) -> dict[str, int]:
    far = dict.fromkeys(first, 0)
    queue = list(first)
    for name in queue:
        for other in near[name]:
            if other not in far:
                far[other] = far[name] + 1
                queue.append(other)
    return far


# --- cajas ---------------------------------------------------------------------------------------


@dataclass
class _Lane:
    """Un cable en el pasillo a la derecha de su columna. `right` es `None` si vuelve a ella."""

    wire: Wire
    left: tuple[Key, ...]
    right: Key | None
    cut: bool
    track: int = 0

    @property
    def slot(self) -> str:
        """Los cortados salen todos por el mismo renglón: no van a ningún sitio."""
        return CUT if self.cut else self.wire.id


@dataclass
class _Side:
    """Las patillas de un lado de una caja, de arriba abajo, y los cables que llegan a cada una.

    Cada cable tiene su altura: si varios salieran del mismo punto, se taparían hasta separarse y
    no se sabría cuál es cuál.
    """

    pins: dict[str, list[str]] = field(default_factory=dict)

    def add(self, pin: str, slot: str) -> None:
        slots = self.pins.setdefault(pin, [])
        if slot not in slots:
            slots.append(slot)

    def tall(self, pin: str) -> float:
        return ROW + SLOT * max(len(self.pins.get(pin, ())) - 1, 0)

    def offset(self, pin: str, slot: str) -> float:
        slots = self.pins[pin]
        return SLOT * (slots.index(slot) - (len(slots) - 1) / 2)


@dataclass
class _Block:
    """Una caja antes de saber dónde va. `rows` es la altura de cada patilla dentro de ella."""

    unit: str
    title: str
    left: _Side = field(default_factory=_Side)
    right: _Side = field(default_factory=_Side)
    x: float = 0.0
    y: float = 0.0
    rows: dict[str, float] = field(default_factory=dict)
    width: float = NARROWEST
    height: float = 0.0
    heading: tuple[str, ...] = ()

    def settle(self) -> None:
        """Las patillas de un solo lado comparten renglón; la que usa los dos lo ocupa entero."""
        west = [pin for pin in self.left.pins if pin not in self.right.pins]
        east = [pin for pin in self.right.pins if pin not in self.left.pins]
        rows = [[pin for pin in pair if pin] for pair in zip_longest(west, east)]
        rows += [[pin] for pin in self.left.pins if pin in self.right.pins]
        self.rows = {}
        self.heading = wrapped(self.title, NOTE_SIZE, TITLE_ROOM)
        below = NAME + TITLE_LINE * len(self.heading) + 6
        widest = 0.0
        for pins in rows:
            tall = max(max(self.left.tall(pin), self.right.tall(pin)) for pin in pins)
            self.rows |= dict.fromkeys(pins, below + tall / 2)
            below += tall
            widest = max(widest, sum(text_width(pin, PIN_SIZE) for pin in pins) + 40)
        longest = max(text_width(line, NOTE_SIZE) for line in self.heading)
        heading = max(text_width(self.unit, TITLE_SIZE), longest) + 24
        self.width = min(WIDEST, max(NARROWEST, widest, heading))
        self.height = below + FOOT

    def leaves(self, pin: str, slot: str) -> float:
        return self.y + self.rows[pin] + self.right.offset(pin, slot)

    def enters(self, pin: str, slot: str) -> float:
        return self.y + self.rows[pin] + self.left.offset(pin, slot)


def _blocks(
    project: Project,
    columns: Sequence[Sequence[str]],
    titles: Mapping[str, str],
    cut: set[str],
) -> tuple[dict[str, _Block], list[list[_Lane]]]:
    column = {name: index for index, names in enumerate(columns) for name in names}
    blocks = {name: _Block(name, titles[name]) for names in columns for name in names}
    lanes: list[list[_Lane]] = [[] for _ in columns]
    for wire in project.wires:
        if wire.start.unit not in column:
            continue
        start, end = wire_keys(wire)
        if column[start[0]] > column[end[0]]:
            start, end = end, start
        here = column[start[0]]
        same = column[end[0]] == here
        left = (start, end) if same else (start,)
        lane = _Lane(wire, left, None if same else end, wire.id in cut)
        lanes[here].append(lane)
        for unit, pin in left:
            blocks[unit].right.add(pin, lane.slot)
        if lane.right is not None:
            blocks[end[0]].left.add(end[1], lane.slot)
    return blocks, lanes


def _place(
    columns: Sequence[Sequence[str]], blocks: Mapping[str, _Block], lanes: Sequence[Sequence[_Lane]]
) -> None:
    """Cada columna se coloca mirando a la anterior, para que los cables salgan rectos."""
    for index, names in enumerate(columns):
        coming = lanes[index - 1] if index else ()
        incoming: dict[str, list[tuple[_Lane, str]]] = {name: [] for name in names}
        for lane in coming:
            if lane.right is not None:
                incoming[lane.right[0]].append((lane, lane.right[1]))
        for name in names:
            block, pulls = blocks[name], incoming[name]
            facing = {
                pin: _mean(_leaves(blocks, lane) for lane, mine in pulls if mine == pin)
                for pin in block.left.pins
            }
            block.left.pins = {
                pin: block.left.pins[pin] for pin in sorted(facing, key=facing.__getitem__)
            }
            block.settle()
        order = _settle_column(names, blocks, incoming, [])
        if index:
            _sort_leaving(columns[index - 1], blocks, coming)
            for name in names:
                _sort_entering(blocks[name], blocks, incoming[name])
            taken = [
                (blocks[unit].leaves(pin, slot), slot)
                for unit in columns[index - 1]
                for pin, slots in blocks[unit].right.pins.items()
                for slot in slots
            ]
            _settle_column(order, blocks, incoming, taken)
    if lanes:
        _sort_leaving(columns[-1], blocks, lanes[-1])


def _settle_column(
    names: Sequence[str],
    blocks: Mapping[str, _Block],
    incoming: Mapping[str, Sequence[tuple[_Lane, str]]],
    taken: Sequence[tuple[float, str]],
) -> list[str]:
    """Baja o sube cada caja hasta donde tiran sus cables. Devuelve en qué orden quedan."""
    ideal: dict[str, float] = {}
    for name in names:
        block = blocks[name]
        block.y = 0.0
        ideal[name] = _mean(
            _leaves(blocks, lane) - block.enters(pin, lane.slot) for lane, pin in incoming[name]
        )
    order = sorted(names, key=ideal.__getitem__)
    places = _spread([ideal[name] for name in order], [blocks[name].height for name in order])
    heights = np.array([y for y, _ in taken])
    cursor = -np.inf
    for name, wanted in zip(order, places, strict=True):
        block = blocks[name]
        block.y = max(wanted, cursor)
        block.y += _clearance(block, heights, [slot for _, slot in taken])
        cursor = block.y + block.height + GAP
    return order


def _clearance(block: _Block, heights: Floats, slots: Sequence[str]) -> float:
    """Cuánto hay que bajar la caja para que ningún cable se tape con otro que tiene enfrente.

    A la misma altura se pisarían en el pasillo y parecerían uno. El mismo cable sí puede: va recto.
    """
    gaps: list[Floats] = []
    straight: list[Floats] = []
    for pin, mine in block.left.pins.items():
        for slot in mine:
            gaps.append(heights - block.enters(pin, slot))
            own = [slot != CUT and slot == other for other in slots]
            straight.append(np.array(own, dtype=bool))
    if not gaps or not slots:
        return 0.0
    apart, same = np.array(gaps), np.array(straight)
    down = 0.0
    while ((np.abs(apart - down) < CLEAR) & ~(same & (apart == down))).any():
        down += 1.0
    return down


def _sort_leaving(
    names: Sequence[str], blocks: Mapping[str, _Block], lanes: Sequence[_Lane]
) -> None:
    """Los cables de una misma patilla, en el orden en que llegan a su destino."""
    far: dict[tuple[Key, str], float] = {}
    for lane in lanes:
        if lane.right is not None:
            unit, pin = lane.right
            far[lane.left[0], lane.slot] = blocks[unit].enters(pin, lane.slot)
        else:
            for one, (unit, pin) in zip(lane.left, reversed(lane.left), strict=True):
                far[one, lane.slot] = blocks[unit].y + blocks[unit].rows[pin]
    for name in names:
        for pin, slots in blocks[name].right.pins.items():
            slots.sort(key=lambda slot, key=(name, pin): far[key, slot])  # type: ignore[misc]


def _sort_entering(
    block: _Block, blocks: Mapping[str, _Block], pulls: Sequence[tuple[_Lane, str]]
) -> None:
    near = {(pin, lane.slot): _leaves(blocks, lane) for lane, pin in pulls}
    for pin, slots in block.left.pins.items():
        slots.sort(key=lambda slot, pin=pin: near[pin, slot])  # type: ignore[misc]


def _leaves(blocks: Mapping[str, _Block], lane: _Lane) -> float:
    unit, pin = lane.left[0]
    return blocks[unit].leaves(pin, lane.slot)


def _mean(values: Iterable[float]) -> float:
    found = list(values)
    return sum(found) / len(found) if found else 0.0


def _spread(ideal: Sequence[float], heights: Sequence[float]) -> list[float]:
    """Lo más cerca posible de donde quiere ir cada caja, sin que se pisen ni cambien de orden."""
    offsets = np.concatenate([[0.0], np.cumsum([height + GAP for height in heights])])
    groups: list[tuple[float, int]] = []
    for wanted, offset in zip(ideal, offsets, strict=False):
        total, count = wanted - float(offset), 1
        while groups and groups[-1][0] / groups[-1][1] > total / count:
            above = groups.pop()
            total, count = total + above[0], count + above[1]
        groups.append((total, count))
    levels = [round(total / count) for total, count in groups for _ in range(count)]
    return [level + float(offset) for level, offset in zip(levels, offsets, strict=False)]


# --- pasillos ------------------------------------------------------------------------------------


def _ends(lane: _Lane, blocks: Mapping[str, _Block]) -> tuple[list[float], list[float]]:
    left = [blocks[unit].leaves(pin, lane.slot) for unit, pin in lane.left]
    if lane.right is None:
        return left, []
    unit, pin = lane.right
    return left, [blocks[unit].enters(pin, lane.slot)]


def _assign_tracks(lanes: Sequence[_Lane], blocks: Mapping[str, _Block]) -> int:
    """En qué carril baja cada cable, para que se crucen poco. Devuelve cuántos hay."""
    bending: list[_Lane] = []
    lefts: list[list[float]] = []
    rights: list[float] = []
    for lane in lanes:
        left, right = _ends(lane, blocks)
        if len({*left, *right}) > 1:
            bending.append(lane)
            lefts.append([*left, np.nan][:2])
            rights.append(right[0] if right else np.nan)
    if not bending:
        return 0
    west, east = np.array(lefts), np.array(rights)
    every = np.column_stack([west, east])
    low, high = np.nanmin(every, axis=1), np.nanmax(every, axis=1)
    # Primero los que suben, de arriba abajo; luego los que bajan, de abajo arriba. Así un mazo no
    # se cruza consigo mismo.
    down = np.where(np.isnan(east), west[:, 1], east) > west[:, 0]
    order = np.lexsort((np.where(down, -west[:, 0], west[:, 0]), down)).tolist()
    done: list[tuple[int, float, float]] = []
    for index in order:
        # Con sitio para que quepan sus números, dos cables pueden bajar por el mismo carril.
        top, bottom = float(low[index]) - 2 * BADGE, float(high[index]) + 2 * BADGE
        over = [track for track, a, b in done if top < b and a < bottom]
        bending[index].track = 1 + max(over, default=0)
        done.append((bending[index].track, top + 2 * BADGE, bottom - 2 * BADGE))
    return max(track for track, _, _ in done)


# --- todo junto ----------------------------------------------------------------------------------


def _draw(project: Project, circuit: Circuit, cut: set[str]) -> tuple[Schematic, set[str]]:
    """El esquema con esos cables cortados, y los que pasan por un pasillo que cuesta seguir."""
    titles = {name: one.title for name, one in known_components(project).items()}
    named = {unit.id: titles[unit.component] for unit in project.units}
    numbers = {wire.id: number for number, wire in enumerate(project.wires, start=1)}
    boxes: list[UnitBox] = []
    traces: dict[str, Trace] = {}
    tangled: set[str] = set()
    crossings = 0
    top, width = MARGIN, 0.0
    for columns in _columns(project, circuit):
        blocks, lanes = _blocks(project, columns, named, cut)
        _place(columns, blocks, lanes)
        shift = top - min(block.y for block in blocks.values())
        for block in blocks.values():
            block.y += shift
        x = MARGIN
        for index, names in enumerate(columns):
            wide = max(blocks[name].width for name in names)
            for name in names:
                blocks[name].x, blocks[name].width = x, wide
            x += wide
            found, room = _corridor(lanes[index], blocks, numbers, x)
            traces |= found
            crossed = _crossings(found.values())
            crossings += crossed
            if crossed > TANGLED * len(found):
                tangled |= found.keys()
            x += room if index + 1 < len(columns) or lanes[index] else 0.0
        width = max(width, x + MARGIN)
        top = max(block.y + block.height for block in blocks.values()) + 2 * GAP
        boxes += [_box(block) for block in blocks.values()]
    drawn = {box.unit for box in boxes}
    sheet = Schematic(
        title=project.title,
        width=width,
        height=top - 2 * GAP + MARGIN,
        boxes=tuple(boxes),
        traces=tuple(traces[wire.id] for wire in project.wires),
        unwired=tuple(unit.id for unit in project.units if unit.id not in drawn),
        crossings=crossings,
    )
    return sheet, tangled


def _box(block: _Block) -> UnitBox:
    return UnitBox(
        unit=block.unit,
        title=block.title,
        heading=block.heading,
        x=block.x,
        y=block.y,
        width=block.width,
        height=block.height,
        pins=tuple(
            PinRow(
                name,
                block.y + row,
                tuple(block.enters(name, slot) for slot in block.left.pins.get(name, ())),
                tuple(block.leaves(name, slot) for slot in block.right.pins.get(name, ())),
            )
            for name, row in block.rows.items()
        ),
    )


def _corridor(
    lanes: Sequence[_Lane],
    blocks: Mapping[str, _Block],
    numbers: Mapping[str, int],
    x: float,
) -> tuple[dict[str, Trace], float]:
    """Los cables del pasillo que empieza en `x`, y lo ancho que tiene que ser."""
    whole = [lane for lane in lanes if not lane.cut]
    stubs: dict[tuple[Key, bool], list[_Lane]] = {}
    for lane in lanes:
        if lane.cut:
            for key in lane.left:
                stubs.setdefault((key, True), []).append(lane)
            if lane.right is not None:
                stubs.setdefault((lane.right, False), []).append(lane)

    def longest(on_left: bool) -> float:
        most = max((len(found) for (_, side), found in stubs.items() if side is on_left), default=0)
        return (most + 0.5) * 2 * (BADGE + 1) if most else 0.0

    tracks = _assign_tracks(whole, blocks)
    first = x + PAD + longest(on_left=True)
    end = first + max(tracks - 1, 0) * TRACK + PAD + longest(on_left=False)
    paths: dict[str, list[tuple[Spot, ...]]] = {lane.wire.id: [] for lane in lanes}
    badges: dict[str, list[Spot]] = {lane.wire.id: [] for lane in lanes}
    for lane in whole:
        left, right = _ends(lane, blocks)
        middle = first + (lane.track - 1) * TRACK
        stop = middle if lane.right is None else end
        start, finish = left[0], (right or left[1:])[0]
        route = [(x, start), (stop, start)]
        if start != finish:
            back = x if lane.right is None else end
            route = [(x, start), (middle, start), (middle, finish), (back, finish)]
        paths[lane.wire.id].append(tuple(route))
    for (key, on_left), found in stubs.items():
        block = blocks[key[0]]
        y = block.leaves(key[1], CUT) if on_left else block.enters(key[1], CUT)
        side, step = (x, 1) if on_left else (end, -1)
        for place, lane in enumerate(found, start=1):
            tip = (side + step * place * 2 * (BADGE + 1), y)
            paths[lane.wire.id].append(((side, y), tip))
            badges[lane.wire.id].append(tip)
    _number(whole, paths, badges)
    found_traces = {
        lane.wire.id: Trace(
            wire=lane.wire,
            number=numbers[lane.wire.id],
            paths=tuple(paths[lane.wire.id]),
            badges=tuple(badges[lane.wire.id]),
        )
        for lane in lanes
    }
    return found_traces, end - x


def _number(
    lanes: Sequence[_Lane],
    paths: Mapping[str, Sequence[tuple[Spot, ...]]],
    badges: dict[str, list[Spot]],
) -> None:
    """Pone el número de cada cable donde más lejos queda de los demás cables y números."""
    spans = [
        (wire, min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        for wire, routes in paths.items()
        for route in routes
        for a, b in pairwise(route)
    ]
    owners = np.array([span[0] for span in spans])
    walls = np.array([span[1:] for span in spans], dtype=float)
    taken = [spot for spots in badges.values() for spot in spots]
    # Primero los rectos: solo caben en su renglón, y los demás tienen dónde elegir.
    for lane in sorted(lanes, key=lambda lane: len(paths[lane.wire.id][0])):
        route = paths[lane.wire.id][0]
        spots = np.array(
            [
                (a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part)
                for a, b in pairwise(route)
                for part in np.linspace(0, 1, _places(a, b))
            ]
        )
        ends = np.array([route[0], route[-1]])
        # Las patillas tapan: el número no se come la punta del cable.
        room = np.minimum(_apart(spots, np.hstack([ends, ends])) - 4, 3 * BADGE)
        others = walls[owners != lane.wire.id]
        if len(others):
            room = np.minimum(room, _apart(spots, others) + BADGE)
        if taken:
            marks = np.array(taken)
            room = np.minimum(room, _apart(spots, np.hstack([marks, marks])))
        # A igual sitio, el más cercano al centro del trazo.
        centre = np.abs(np.arange(len(spots)) - (len(spots) - 1) / 2) / len(spots)
        x, y = spots[int(np.argmax(np.round(room, 1) - centre))]
        badges[lane.wire.id].append((float(x), float(y)))
        taken.append((float(x), float(y)))


def _places(a: Spot, b: Spot) -> int:
    """Cuántos sitios se prueban en un tramo: cada 4 unidades, sin pasarse en los larguísimos."""
    return min(max(int(math.dist(a, b) / 4) + 1, 2), 80)


def _apart(spots: Floats, walls: Floats) -> Floats:
    """De cada punto a la caja más cercana, todas alineadas con los ejes."""
    x, y = spots[:, None, 0], spots[:, None, 1]
    dx = np.maximum(np.maximum(walls[:, 0] - x, x - walls[:, 2]), 0)
    dy = np.maximum(np.maximum(walls[:, 1] - y, y - walls[:, 3]), 0)
    nearest: Floats = np.hypot(dx, dy).min(axis=1)
    return nearest


def _crossings(traces: Iterable[Trace]) -> int:
    flat, upright = [], []
    for trace in traces:
        for route in trace.paths:
            for (ax, ay), (bx, by) in pairwise(route):
                if ay == by:
                    flat.append((ay, min(ax, bx), max(ax, bx)))
                else:
                    upright.append((ax, min(ay, by), max(ay, by)))
    if not flat or not upright:
        return 0
    y, west, east = np.array(flat).T[:, :, None]
    x, low, high = np.array(upright).T[:, None, :]
    return int(((west < x) & (x < east) & (low < y) & (y < high)).sum())
