"""Una pieza pequeña para probar un encaje antes de imprimir la grande.

Lleva tres veces el mismo asiento de un componente, cada vez con más holgura, y sale de lo que el
proyecto ya dice de él. Lo que la persona anote al probarla vuelve al proyecto (`Tried`).
"""

from __future__ import annotations

from partsmith.catalog import SCREWS, Box, Cylinder
from partsmith.errors import ProjectError
from partsmith.models import (
    Lead,
    Model,
    Mounted,
    Mounting,
    PlugSize,
    Printer,
    Requirements,
    Screwing,
    Vec3,
)
from partsmith.project.brief import mounting_of
from partsmith.project.models import Project
from partsmith.screws import nominal, seats, slab

#: Lo que se deja a cada lado, y lo que se agrandan los agujeros, en cada una de las tres.
GAPS = (0.2, 0.3, 0.4)
LOOSER = (0.0, 0.1, 0.2)
_WALL = 3.0
_LIP = 1.5
_FLOOR = 2.0
_THINNEST = 1.0
#: Donde caben las tres marcas de la última.
_NARROWEST = 9.0
#: Cómo se llama el cuerpo de una pieza que no es de ninguno.
BODY = "fit-test"


class Try(Model):
    """Una de las tres, reconocible por sus marcas en el borde."""

    marks: int
    gap: float
    #: Lo que se han agrandado los agujeros de sus tornillos.
    holes: float


class Trial(Model):
    component: str
    title: str
    script: str
    requirements: Requirements
    tries: tuple[Try, ...]
    #: Los enchufes que llevan sus ranuras, en el mismo orden que las marcas.
    plugs: tuple[PlugSize, ...] = ()


def trial_of(project: Project, body: str, unit: str) -> Trial:
    """La prueba de una unidad de un cuerpo, con los tornillos y enchufes que le tocan."""
    mounting = mounting_of(project, body)
    held = next((one for one in mounting.units if one.unit == unit), None)
    if held is None:
        known = ", ".join(one.unit for one in mounting.units) or "nothing"
        raise ProjectError(f"{body} does not hold {unit!r}; it holds: {known}")
    jobs = [job for job in mounting.screws if job.holds == unit and job.shaft is None]
    plugs = _plugs(mounting.cables, unit)
    return _Tray(held, jobs, plugs).trial()


def _plugs(cables: tuple[Lead, ...], unit: str) -> tuple[PlugSize, ...]:
    sizes = (plug for lead in cables if lead.unit == unit for plug in lead.plugs)
    return tuple(dict.fromkeys(sizes))


#: Tipo, sitio, medidas y desde qué altura se vacía.
_Shape = tuple[str, float, float, float, float, float]


class _Tray:
    def __init__(self, held: Mounted, jobs: list[Screwing], plugs: tuple[PlugSize, ...]) -> None:
        self._held = held
        self._component = held.as_component()
        self._plugs = plugs
        self._jobs = jobs if self._component.holes else []
        holes = self._component.holes if self._jobs else ()
        # Lo que se asoma por una pared, como los ojos de un sensor.
        self._eyes = [
            solid.z
            for solid in self._component.solids
            if not self._jobs
            and self._component.shaft is None
            and isinstance(solid, Cylinder)
            and solid.z > self._component.mount_z
        ]
        # Con la rosca o los ojos hacia arriba, la pieza va encima: se prueba boca abajo.
        self._over = bool(self._eyes) or any(
            hole.thread is not None and hole.side == "+z" for hole in holes
        )
        self._rest = self._resting()
        self._floor = self._thickness()

    def _resting(self) -> float:
        """La altura a la que el componente apoya en la pieza."""
        if self._eyes:
            return min(self._eyes)
        sides = [
            slab(self._component, hole, self._component.mount_z if hole.z is None else hole.z)
            for hole in (self._component.holes if self._jobs else ())
        ]
        if not sides:
            return self._component.mount_z
        return max(high for _, high in sides) if self._over else min(low for low, _ in sides)

    def _thickness(self) -> float:
        """El suelo que pide cada tornillo para agarrar sin tocar fondo."""
        floors: list[float] = []
        for job in self._jobs:
            thick, screw = nominal(job.screw), SCREWS[job.screw]
            seat = seats(self._component, self._component.holes)[0]
            room = job.length - seat.depth
            if job.into == "component":
                # El tornillo cruza el suelo y tiene que llegar a la rosca.
                bite = min(seat.depth - 0.3, 1.5 * thick)
                floors.append(job.length - bite - abs(self._rest - seat.at[2]))
            elif job.into == "nut":
                floors.append(room - screw.nut_height - 0.5)
            else:
                floors.append(min(2 * thick, room))
        return max(_THINNEST, min(floors, default=_FLOOR))

    def trial(self) -> Trial:
        shapes = self._shapes()
        low, high = self._outline(shapes)
        width, depth = (max(b - a, _NARROWEST) for a, b in zip(low, high, strict=True))
        middle = tuple((a + b) / 2 for a, b in zip(low, high, strict=True))
        # Las tres se ponen de lado por donde menos ocupan.
        across = width <= depth
        pitch = (width if across else depth) + _WALL + 2 * max(GAPS)
        tries = self._that_fit(width, depth, pitch, across)
        spots = [
            (away, 0.0) if across else (0.0, away)
            for away in ((step - (len(tries) - 1) / 2) * pitch for step in range(len(tries)))
        ]
        units, screws = [], []
        for (x, y), one in zip(spots, tries, strict=True):
            number, gap, looser = one.marks, one.gap, one.holes
            units.append(self._placed(str(number), (x - middle[0], y - middle[1]), gap))
            screws += [
                job.model_copy(
                    update={
                        "holds": str(number),
                        "looser": looser,
                        "seats": self._seated(units[-1]),
                    }
                )
                for job in self._jobs
            ]
        script = _SCRIPT.format(
            spots=[(round(x, 3), round(y, 3)) for x, y in spots],
            gaps=list(GAPS),
            tries=[one.marks for one in tries],
            shapes=[
                (kind, round(x - middle[0], 3), round(y - middle[1], 3), *rest)
                for kind, x, y, *rest in shapes
            ],
            seat=(round(width, 3), round(depth, 3)),
            screwed=bool(self._jobs),
            plugs=[plug[:2] for plug in self._plugs],
            across=across,
            floor=round(self._floor, 3),
            top=round(self._floor + _LIP, 3),
            margin=max(GAPS),
        )
        return Trial(
            component=self._component.name,
            title=f"Fit test: {self._component.title}",
            script=script,
            requirements=Requirements(
                mounting=Mounting(body=BODY, units=tuple(units), screws=tuple(screws), trial=True)
            ),
            tries=tries,
            plugs=self._plugs,
        )

    def _that_fit(self, width: float, depth: float, pitch: float, across: bool) -> tuple[Try, ...]:
        """Las tres, o las que quepan en la cama: antes que ninguna, la del medio."""
        every = [
            Try(marks=number, gap=gap, holes=looser if self._jobs else 0.0)
            for number, (gap, looser) in enumerate(zip(GAPS, LOOSER, strict=True), 1)
        ]
        side = 2 * (_WALL + max(GAPS))
        rows = sum(plug[1] + 2 * max(GAPS) + _WALL for plug in self._plugs)
        bed = Printer().bed[:2]
        for chosen in (every, every[::2], every[1:2]):
            row = (len(chosen) - 1) * pitch
            size = (
                width + side + (row if across else rows),
                depth + side + (rows if across else row),
            )
            if all(mm <= limit for mm, limit in zip(size, bed, strict=True)):
                return tuple(chosen)
        raise ProjectError(
            f"a seat for {self._component.title} does not fit on the bed ({bed[0]:g} × {bed[1]:g} "
            "mm): try it on the real part"
        )

    def _height(self, z: float) -> float:
        """De la altura en el componente a la altura en la prueba."""
        return round(self._floor + (self._rest - z if self._over else z - self._rest), 4)

    def _shapes(self) -> list[_Shape]:
        """Lo que asoma en la prueba."""
        found: list[_Shape] = []
        for solid in self._component.solids:
            tall = solid.dz if isinstance(solid, Box) else solid.height
            low, high = sorted((self._height(solid.z), self._height(solid.z + tall)))
            if high <= 0 or low >= self._floor + _LIP:
                continue
            # Lo que baja del apoyo atraviesa el suelo: así se ve también si pasa.
            start = 0.0 if low < self._floor - 0.01 else low
            y = -solid.y if self._over else solid.y
            if isinstance(solid, Box):
                found.append(("box", solid.x, y, solid.dx, solid.dy, start))
            else:
                found.append(("cylinder", solid.x, y, solid.diameter, solid.diameter, start))
        return found + self._bridges(found)

    def _bridges(self, shapes: list[_Shape]) -> list[_Shape]:
        """Une un círculo con el rectángulo que lo pisa, que si no dejan una lengüeta fina."""
        across = [one for one in shapes if one[0] == "box" and one[5] == 0]
        found: list[_Shape] = []
        for kind, x, y, wide, _, start in shapes:
            if kind == "box" or start > 0:
                continue
            for _, bx, by, dx, dy, _ in across:
                off_x, off_y = abs(bx - x), abs(by - y)
                if max(off_x - dx / 2, 0) ** 2 + max(off_y - dy / 2, 0) ** 2 > (wide / 2) ** 2:
                    continue
                if off_y < 0.01 and off_x > dx / 2 and dy < wide:
                    found.append(("box", (x + bx) / 2, y, off_x, dy, 0.0))
                elif off_x < 0.01 and off_y > dy / 2 and dx < wide:
                    found.append(("box", x, (y + by) / 2, dx, off_y, 0.0))
        return found

    def _outline(self, shapes: list[_Shape]) -> tuple[tuple[float, float], tuple[float, float]]:
        if not shapes:
            raise ProjectError(
                f"nothing of {self._component.title} touches the part at the height where it is "
                "mounted: check its `mount_z`"
            )
        spans = [(x, dx, y, dy) for _, x, y, dx, dy, _ in shapes]
        return (
            (min(x - dx / 2 for x, dx, _, _ in spans), min(y - dy / 2 for _, _, y, dy in spans)),
            (max(x + dx / 2 for x, dx, _, _ in spans), max(y + dy / 2 for _, _, y, dy in spans)),
        )

    def _placed(self, name: str, spot: tuple[float, float], gap: float) -> Mounted:
        z = self._floor + (self._rest if self._over else -self._rest)
        return self._held.model_copy(
            update={
                "unit": name,
                "at": (round(spot[0], 3), round(spot[1], 3), round(z, 3)),
                "rotate": (180.0, 0.0, 0.0) if self._over else (0.0, 0.0, 0.0),
                "gap": gap,
            }
        )

    def _seated(self, unit: Mounted) -> tuple[object, ...]:
        x, y, z = unit.at
        turn = -1.0 if self._over else 1.0
        found = []
        for seat in seats(self._component, self._component.holes):
            at: Vec3 = (x + seat.at[0], y + turn * seat.at[1], z + turn * seat.at[2])
            axis: Vec3 = (0.0, 0.0, turn * seat.axis[2])
            found.append(seat.model_copy(update={"at": at, "axis": axis}))
        return tuple(found)


_SCRIPT = '''\
import cadquery as cq
from partsmith.kit import drill

PARAMS = {{"wall": {{"value": 3.0, "min": 2.5, "max": 5.0, "step": 0.5, "label": "Wall"}}}}

SPOTS = {spots}  # where each of the three goes, from tight to loose
GAPS = {gaps}  # room left on each side
TRIES = {tries}  # which of them there is a seat for
SHAPES = {shapes}  # kind, x, y, width, depth and from what height it is cut
SEAT = {seat}
PLUGS = {plugs}
SCREWED, ACROSS = {screwed}, {across}
FLOOR, TOP, MARGIN = {floor}, {top}, {margin}


def slab(p):
    side = 2 * (p.wall + MARGIN)
    last = SPOTS[-1]
    return SEAT[0] + 2 * last[0] + side, SEAT[1] + 2 * last[1] + side


def strips(p):
    """The slots for the plugs, in rows beyond the seats: centre, length and depth of each."""
    edge = slab(p)[1 if ACROSS else 0] / 2
    for width, thick in PLUGS:
        deep = thick + 2 * MARGIN + p.wall
        length = 3 * (width + 2 * MARGIN) + 4 * p.wall
        yield width, thick, edge + deep / 2, length, deep
        edge += deep


def build(p):
    part = cq.Workplane().box(*slab(p), TOP, centered=(True, True, False))
    cuts = []
    for number, (x, y) in zip(TRIES, SPOTS):
        gap = GAPS[number - 1]
        for kind, cx, cy, width, depth, start in SHAPES:
            start = max(FLOOR, start - gap) if start else -1.0
            tool = cq.Workplane().workplane(offset=start).center(x + cx, y + cy)
            if kind == "box":
                tool = tool.rect(width + 2 * gap, depth + 2 * gap)
            else:
                tool = tool.circle(width / 2 + gap)
            cuts.append(tool.extrude(TOP + 1 - start))
        for mark in range(number):
            away = 2.4 * (mark - (number - 1) / 2)
            size, at = (1.0, p.wall, 0.8), (x + away, -slab(p)[1] / 2, TOP - 0.4)
            if not ACROSS:
                size, at = (p.wall, 1.0, 0.8), (-slab(p)[0] / 2, y + away, TOP - 0.4)
            cuts.append(cq.Workplane().box(*size).translate(at))
    for width, thick, place, length, deep in strips(p):
        size = (length, deep) if ACROSS else (deep, length)
        at = (0, place, 0) if ACROSS else (place, 0, 0)
        strip = cq.Workplane().box(*size, TOP, centered=(True, True, False))
        part = part.union(strip.translate(at))
        for number, gap in enumerate(GAPS):
            along = (number - 1) * (width + 2 * MARGIN + p.wall)
            hole = (width + 2 * gap, thick + 2 * gap)
            inner = place - p.wall / 2
            size, at = (hole, (along, inner, 0)) if ACROSS else (hole[::-1], (inner, along, 0))
            cuts.append(cq.Workplane().box(*size, 3 * TOP).translate(at))
    if SCREWED:
        cuts += [drill(str(number)) for number in TRIES]
    for tool in cuts:
        part = part.cut(tool)
    return part


def expect(p):
    size = list(slab(p))
    along, beyond = (0, 1) if ACROSS else (1, 0)
    for _, _, _, length, deep in strips(p):
        size[along] = max(size[along], length)
        size[beyond] += deep
    return {{"size": (*size, TOP)}}
'''
