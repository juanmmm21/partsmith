"""Si los tornillos de un cuerpo entran, agarran y caben. Se mide en el sólido de la pieza.

Todo se cuenta a lo largo del tornillo, desde donde apoya la cabeza. Hay dos casos: el que atraviesa
el componente y agarra en la pieza, y el que atraviesa la pieza y agarra en el componente.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from partsmith.catalog import SCREWS, Box, Component, MountHole, Screw
from partsmith.mesh import Floats
from partsmith.models import Finding, Into, MeasuredHole, Screwing, Seat, Severity, Vec3

#: Lo que se puede desviar un agujero de su sitio, y su diámetro del que toca.
COAXIAL_MM = 0.35
DIAMETER_MM = 0.15
#: A más distancia de la cara, un agujero de la pieza es de otra cosa.
BESIDE_MM = 1.5
#: Lo que puede faltar o sobrar de largo sin que importe.
LENGTH_MM = 0.05
#: Rosca metida en plástico, en diámetros. Las guías de tornillos para plástico piden de 2 a 2,5
#: (JC Fasteners, Plastite Screw Guide). Por debajo de 1 no se da por bueno: criterio propio.
GOOD_IN_PLASTIC = 2.0
LEAST_BITE = 1.0
#: En la rosca de un componente, que suele ser metal o poco honda. Criterio propio.
LEAST_IN_COMPONENT = 0.5
#: Menos volumen común que esto es ruido del núcleo de CAD.
CLASH_MM3 = 0.5
#: Hasta dónde se mira si un destornillador llega a la cabeza.
REACH_MM = 300.0


def nominal(screw: str) -> float:
    return float(screw[1:])


def seats(component: Component, holes: Sequence[MountHole]) -> tuple[Seat, ...]:
    """Los agujeros de un componente, en su propio sistema."""
    found: list[Seat] = []
    for hole in holes:
        z = component.mount_z if hole.z is None else hole.z
        depth, up = hole.depth, hole.side == "+z"
        if depth is None:
            low, high = slab(component, hole, z)
            z, depth = (high if up else low), high - low
        found.append(
            Seat(
                at=(hole.x, hole.y, z),
                axis=(0.0, 0.0, 1.0 if up else -1.0),
                diameter=hole.diameter,
                depth=depth,
                thread=hole.thread,
            )
        )
    return tuple(found)


def slab(component: Component, hole: MountHole, z: float) -> tuple[float, float]:
    """Dónde empieza y acaba el componente en un agujero, a la altura en que se atornilla."""
    low = high = z
    spans: list[tuple[float, float]] = []
    for solid in component.solids:
        x, y = hole.x - solid.x, hole.y - solid.y
        if isinstance(solid, Box):
            inside = abs(x) <= solid.dx / 2 and abs(y) <= solid.dy / 2
            height = solid.dz
        else:
            inside = math.hypot(x, y) <= solid.diameter / 2
            height = solid.height
        if inside:
            spans.append((solid.z, solid.z + height))
    # De abajo arriba y de arriba abajo: así se juntan los volúmenes apilados.
    for bottom, top in sorted(spans):
        if bottom <= high + LENGTH_MM and top >= z - LENGTH_MM:
            high = max(high, top)
    for bottom, top in sorted(spans, key=lambda span: -span[1]):
        if top >= low - LENGTH_MM and bottom <= z + LENGTH_MM:
            low = min(low, bottom)
    return low, high


def drill(screw: Screw, into: Into) -> float:
    """El diámetro que tiene que tener el agujero de la pieza."""
    return {
        "plastic": screw.pilot,
        "insert": screw.insert,
        "nut": screw.clearance,
        "component": screw.clearance,
    }[into]


def mismatch(seat: Seat, job: Screwing) -> str | None:
    """Por qué ese tornillo no es para ese agujero del componente, mire quien mire la pieza."""
    screw = SCREWS[job.screw]
    thick = nominal(job.screw)
    if seat.thread is not None:
        if job.into != "component":
            return f"its holes have their own {seat.thread} thread: that is into 'component'"
        if seat.thread != job.screw:
            return f"its holes take {seat.thread}"
        return None
    if job.into == "component":
        return "its holes have no thread: the screw has to grip in plastic, a nut or an insert"
    if seat.diameter < thick - LENGTH_MM:
        return f"it does not go through its ⌀{seat.diameter:g} mm holes"
    if screw.head_diameter < seat.diameter + 0.5:
        return f"its head slips through the ⌀{seat.diameter:g} mm holes"
    least = seat.depth + (screw.nut_height if job.into == "nut" else LEAST_BITE * thick)
    if job.length < least - LENGTH_MM:
        return (
            f"it is too short: {seat.depth:g} mm go in crossing the component and it needs "
            f"{least:g} mm at least"
        )
    return None


# --- en la pieza ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Try:
    """Un tornillo en un agujero: qué lo impide, o qué tiene de malo si entra."""

    at: Vec3
    problem: str | None = None
    weak: str | None = None


@dataclass(frozen=True, slots=True)
class _Bore:
    """Un agujero de la pieza, medido a lo largo del tornillo desde donde apoya la cabeza."""

    diameter: float
    start: float
    end: float


def check_screws(
    shape: Any,
    holes: Sequence[MeasuredHole],
    jobs: Sequence[Screwing],
    units: Mapping[str, Any],
    to_part: Any,
) -> list[Finding]:
    """`units`, lo que lleva el cuerpo, ya en la pieza; `to_part` lleva del cuerpo a ella."""
    return [_check(shape, holes, job, units, to_part) for job in jobs]


def _check(
    shape: Any,
    holes: Sequence[MeasuredHole],
    job: Screwing,
    units: Mapping[str, Any],
    to_part: Any,
) -> Finding:
    name = f"{job.count} × {job.screw}×{job.length:g} for {job.holds}"
    if not job.seats:
        return Finding(
            check="screws",
            severity=Severity.WARNING,
            message=f"{name}: nobody has said where their holes are, so they are not checked",
        )
    others = {unit: solid for unit, solid in units.items() if unit != job.holds}
    tries = [_fit(shape, holes, job, seat, others) for seat in _placed(job, holes, to_part)]
    # Primero los que entran bien: con más agujeros que tornillos, se usan los mejores.
    good = sorted((one for one in tries if one.problem is None), key=lambda one: bool(one.weak))
    if len(good) < job.count:
        wrong = [one for one in tries if one.problem is not None]
        reasons = Counter(one.problem for one in wrong).most_common(1)
        reason = reasons[0][0] if reasons else f"there are only {len(tries)} holes"
        at = next((one.at for one in wrong if one.problem == reason), None)
        return Finding(
            check="screws",
            severity=Severity.ERROR,
            message=f"{name}: {len(good)} of {job.count} hold: {reason}",
            at=at,
        )
    weak = next((one for one in good[: job.count] if one.weak), None)
    if weak is not None:
        return Finding(
            check="screws",
            severity=Severity.WARNING,
            message=f"{name}: {weak.weak}",
            at=weak.at,
        )
    return Finding(
        check="screws", severity=Severity.OK, message=f"{name}: they go in and grip", at=good[0].at
    )


def _placed(job: Screwing, holes: Sequence[MeasuredHole], to_part: Any) -> list[Seat]:
    """Los agujeros del componente en el sistema de la pieza, con el plato girado como encaje.

    Un plato se puede montar en cualquier ángulo de su eje, así que vale el que case con la pieza.
    """
    placed = [_moved(seat, to_part) for seat in job.seats]
    if job.shaft is None:
        return placed
    origin, axis = _line(job.shaft.at, job.shaft.axis, to_part)
    # Un servo de doble eje tiene dos platos, y cada uno se pone por su lado.
    plates: dict[tuple[float, bool], list[Seat]] = defaultdict(list)
    for seat in placed:
        height = float((np.array(seat.at) - origin) @ axis)
        plates[round(height, 2), float(np.array(seat.axis) @ axis) > 0].append(seat)
    turned: list[Seat] = []
    for plate in plates.values():
        options = [
            [_turned(seat, origin, axis, angle) for seat in plate]
            for angle in _angles(plate[0], holes, origin, axis)
        ]
        turned += max(options, key=lambda seats: sum(_faced(seat, holes) for seat in seats))
    return turned


def _faced(seat: Seat, holes: Sequence[MeasuredHole]) -> bool:
    """Si la pieza tiene un agujero ahí mismo. Los del otro plato están en el eje, pero lejos."""
    return any(
        bore.start <= BESIDE_MM and bore.end >= -seat.depth - BESIDE_MM
        for bore in _bores(seat, holes)
    )


def _angles(
    seat: Seat, holes: Sequence[MeasuredHole], origin: Floats, axis: Floats
) -> Iterator[float]:
    """Los giros que llevan ese agujero del plato a cada uno de la pieza a su distancia."""
    yield 0.0
    arm = _across(np.array(seat.at) - origin, axis)
    for hole in holes:
        spot = _across(np.array(hole.at) - origin, axis)
        if abs(float(np.array(hole.axis) @ axis)) < 0.999:
            continue
        if abs(np.linalg.norm(spot) - np.linalg.norm(arm)) <= COAXIAL_MM:
            yield math.atan2(float(np.cross(arm, spot) @ axis), float(arm @ spot))


def _across(vector: Floats, axis: Floats) -> Floats:
    return np.asarray(vector - (vector @ axis) * axis)


def _turned(seat: Seat, origin: Floats, axis: Floats, angle: float) -> Seat:
    arm = np.array(seat.at) - origin
    along = (arm @ axis) * axis
    flat = arm - along
    spun = flat * math.cos(angle) + np.cross(axis, flat) * math.sin(angle)
    return seat.model_copy(update={"at": _vec(origin + along + spun)})


def _moved(seat: Seat, location: Any) -> Seat:
    at, axis = _line(seat.at, seat.axis, location)
    return seat.model_copy(update={"at": _vec(at), "axis": _vec(axis)})


def _line(at: Sequence[float], axis: Sequence[float], location: Any) -> tuple[Floats, Floats]:
    import cadquery as cq

    way = np.array(axis, dtype=np.float64)
    ends = [
        np.array(cq.Vertex.makeVertex(*point).moved(location).Center().toTuple())
        for point in (np.array(at, dtype=np.float64), np.array(at) + way / np.linalg.norm(way))
    ]
    return ends[0], ends[1] - ends[0]


def _vec(values: Floats) -> Vec3:
    x, y, z = (float(value) for value in values)
    return x, y, z


def _bores(seat: Seat, holes: Sequence[MeasuredHole]) -> list[_Bore]:
    """Los agujeros de la pieza en el eje de ese, con su altura desde la cara, hacia fuera."""
    start, axis = np.array(seat.at), np.array(seat.axis)
    found: list[_Bore] = []
    for hole in holes:
        between = np.array(hole.at) - start
        if abs(float(np.array(hole.axis) @ axis)) < 0.999:
            continue
        if float(np.linalg.norm(_across(between, axis))) <= COAXIAL_MM:
            middle = float(between @ axis)
            found.append(_Bore(hole.diameter, middle - hole.depth / 2, middle + hole.depth / 2))
    return found


def _fit(
    shape: Any,
    holes: Sequence[MeasuredHole],
    job: Screwing,
    seat: Seat,
    others: Mapping[str, Any],
) -> _Try:
    wrong = mismatch(seat, job)
    if wrong is not None:
        return _Try(seat.at, wrong)
    bores = _bores(seat, holes)
    if seat.thread is not None:
        ahead = [bore for bore in bores if bore.end > LENGTH_MM and bore.start > -0.5]
        return _through_part(shape, job, seat, ahead, others)
    # En uno liso, la pieza puede estar a un lado o al otro del componente.
    sides = [
        (
            np.array(seat.at),
            -np.array(seat.axis),
            [_Bore(b.diameter, -b.end, -b.start) for b in bores],
        ),
        (
            np.array(seat.at) - seat.depth * np.array(seat.axis),
            np.array(seat.axis),
            [_Bore(b.diameter, b.start + seat.depth, b.end + seat.depth) for b in bores],
        ),
    ]
    tries = [
        _into_part(shape, job, seat, head, way, ahead, others)
        for head, way, along in sides
        if (ahead := [bore for bore in along if (bore.start + bore.end) / 2 > seat.depth])
    ]
    if not tries:
        return _Try(seat.at, "there is no hole facing it in the part")
    return min(tries, key=lambda one: (one.problem is not None, one.weak is not None))


def _choose(bores: Sequence[_Bore], job: Screwing) -> _Bore | str:
    """El agujero que le toca al tornillo, el más cercano, o por qué ninguno vale."""
    screw = SCREWS[job.screw]
    wanted = drill(screw, job.into) + job.looser
    if job.into in ("plastic", "insert"):
        low, high = wanted - DIAMETER_MM, wanted + DIAMETER_MM
    else:
        # Lo que no roce la rosca y deje cara donde apoyar la cabeza o la tuerca.
        thick = nominal(job.screw)
        low, high = thick + 0.1, (thick + min(screw.head_diameter, screw.nut_width)) / 2
    right = [bore for bore in bores if low - 0.01 <= bore.diameter <= high + 0.01]
    if right:
        return min(right, key=lambda bore: bore.start)
    if not bores:
        return "there is no hole facing it in the part"
    nearest = min(bores, key=lambda bore: bore.start)
    return f"the hole facing it is ⌀{nearest.diameter:g} mm and it needs ⌀{wanted:g} mm"


def _through_part(
    shape: Any, job: Screwing, seat: Seat, bores: Sequence[_Bore], others: Mapping[str, Any]
) -> _Try:
    """La cabeza apoya en la pieza y la rosca está en el componente."""
    bore = _choose(bores, job)
    if isinstance(bore, str):
        return _Try(seat.at, bore)
    way = -np.array(seat.axis)
    head = np.array(seat.at) - bore.end * way
    bite = job.length - bore.end
    if bite > seat.depth + LENGTH_MM:
        return _Try(
            seat.at,
            f"it is too long: with {round(bore.end, 1):g} mm of part under the head, {bite:.1f} mm "
            f"go into the component and it takes {seat.depth:g} mm",
        )
    least = min(LEAST_IN_COMPONENT * nominal(job.screw), seat.depth)
    if bite < least - LENGTH_MM:
        return _Try(
            seat.at,
            f"it is too short: with {round(bore.end, 1):g} mm of part under the head, "
            f"{max(bite, 0):.1f} mm reach the thread and {least:g} mm are needed",
        )
    return _room(shape, job, seat, head, way, others)


def _into_part(
    shape: Any,
    job: Screwing,
    seat: Seat,
    head: Floats,
    way: Floats,
    bores: Sequence[_Bore],
    others: Mapping[str, Any],
) -> _Try:
    """La cabeza apoya en el componente y el tornillo agarra en la pieza o en una tuerca detrás."""
    bore = _choose(bores, job)
    if isinstance(bore, str):
        return _Try(seat.at, bore)
    screw, thick = SCREWS[job.screw], nominal(job.screw)
    if job.into == "nut":
        if _inside(shape, head + (bore.end + 0.1) * way):
            return _Try(seat.at, "its hole does not come out the other side: the nut has no place")
        least = bore.end + screw.nut_height
        if job.length < least - LENGTH_MM:
            return _Try(seat.at, f"it is too short for the nut: it needs {least:.1f} mm")
        nut = _cylinder(head + bore.end * way, way, screw.nut_width, screw.nut_height)
        if _common(shape, nut) > CLASH_MM3:
            return _Try(seat.at, "the part leaves no room for the nut")
        return _room(shape, job, seat, head, way, others)
    beyond = np.arange(bore.end + 0.1, job.length, 0.4)
    if any(_inside(shape, head + float(reach) * way) for reach in beyond):
        return _Try(
            seat.at,
            f"it is too long: it hits the bottom of its hole {job.length - bore.end:.1f} mm "
            "before it is tight",
        )
    bite = min(job.length, bore.end) - bore.start
    if bite < LEAST_BITE * thick - LENGTH_MM:
        return _Try(
            seat.at, f"only {max(bite, 0):.1f} mm of it grip and {LEAST_BITE * thick:g} are needed"
        )
    result = _room(shape, job, seat, head, way, others)
    good = GOOD_IN_PLASTIC * thick
    if result.problem is None and job.into == "plastic" and bite < good - LENGTH_MM:
        return _Try(
            seat.at, weak=f"only {bite:.1f} mm grip in the plastic; {good:g} mm or more hold better"
        )
    return result


def _room(
    shape: Any,
    job: Screwing,
    seat: Seat,
    head: Floats,
    way: Floats,
    others: Mapping[str, Any],
) -> _Try:
    """Que quepa la cabeza, que se llegue a ella y que el tornillo no toque otra cosa."""
    screw = SCREWS[job.screw]
    cap = _cylinder(head, -way, screw.head_diameter, screw.head_height)
    if _common(shape, cap) > CLASH_MM3:
        return _Try(seat.at, "the part leaves no room for its head")
    shank = _cylinder(head, way, nominal(job.screw), job.length)
    for name, solid in others.items():
        if _common(solid, cap) + _common(solid, shank) > CLASH_MM3:
            return _Try(seat.at, f"it runs into {name}")
    driver = _cylinder(head, -way, screw.head_diameter, REACH_MM)
    if _common(shape, driver) > CLASH_MM3:
        return _Try(seat.at, weak="the part is in the way of the screwdriver")
    return _Try(seat.at)


def _cylinder(at: Floats, way: Floats, diameter: float, height: float) -> Any:
    import cadquery as cq

    return cq.Solid.makeCylinder(
        diameter / 2, height, cq.Vector(*at.tolist()), cq.Vector(*way.tolist())
    )


def _common(shape: Any, solid: Any) -> float:
    return float(sum(piece.Volume() for piece in shape.intersect(solid).Solids()))


def _inside(shape: Any, point: Floats) -> bool:
    return any(solid.isInside(tuple(point.tolist())) for solid in shape.Solids())
