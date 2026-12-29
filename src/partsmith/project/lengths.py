"""Si cada cable llega de una patilla a otra en todo el recorrido de las articulaciones que cruza.

Se mide la recta entre sus extremos en la postura que más los separa. Un cable de verdad rodea
cosas, así que la recta sirve para decir que uno no llega, no para prometer que llega.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from pydantic import Field

from partsmith.catalog import Box
from partsmith.errors import ProjectError
from partsmith.mesh import Floats
from partsmith.models import Model, Severity
from partsmith.project.circuit import listed
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.collisions import Volume, placed, shape_mesh
from partsmith.project.kinematics import (
    Skeleton,
    moved,
    placement,
    pose_text,
    start_angle,
    unit_axis,
)
from partsmith.project.models import End, Issue, Joint, Placement, Project, Stage, Wire

_Function = Callable[[Floats], Floats]

#: Lo que se pide de más sobre la recta: una parte de ella y lo que se va en salir de los dos
#: conectores. Es un criterio propio (ADR 0009), no una norma.
SLACK_SHARE = 0.1
SLACK_MM = 20.0
#: Con un giro así, un cable que pase por fuera del eje se enrolla en vez de estirarse.
WIDE_TURN_DEGREES = 180.0
#: Diferencia que no merece cambiar una postura sencilla por otra.
_SAME_MM = 0.01
_ROUNDS = 200
_RANDOM_STARTS = 24


class Span(Model):
    """Lo más que se separan los extremos de un cable."""

    wire: str
    #: Seguro que llegan a separarse esto.
    least_mm: float
    #: Lo más que pueden separarse. Es igual a `least_mm` si se sabe dónde están las dos patillas.
    most_mm: float
    angles: dict[str, float] = Field(default_factory=dict)

    @property
    def advised_mm(self) -> float:
        """Lo que debería medir el cable, redondeado hacia arriba a 5 mm."""
        return 5 * math.ceil((self.most_mm * (1 + SLACK_SHARE) + SLACK_MM) / 5 - 1e-9)

    @property
    def exact(self) -> bool:
        return self.least_mm == self.most_mm


class Lengths(Model):
    issues: tuple[Issue, ...]
    spans: tuple[Span, ...] = ()


def check_lengths(project: Project) -> Lengths:
    if any(issue.severity is Severity.ERROR for issue in check_coherence(project)):
        raise ProjectError("the document contradicts itself: fix that before measuring its wires")
    return _Measurer(project).run()


def _issue(
    severity: Severity, message: str, *about: str, angles: Mapping[str, float] | None = None
) -> Issue:
    return Issue(
        stage=Stage.WIRING,
        severity=severity,
        message=message,
        about=tuple(dict.fromkeys(about)),
        angles=dict(angles or {}),
    )


@dataclass(frozen=True)
class _Spot:
    """Dónde puede estar una patilla, en el sistema de su cuerpo."""

    body: str
    #: Un punto si se sabe; si no, las esquinas de la caja del componente.
    points: Floats
    volume: Volume


class _Measurer:
    def __init__(self, project: Project) -> None:
        self._project = project
        self._skeleton = Skeleton(project)
        self._components = known_components(project)
        self._units = {unit.id: unit for unit in project.units}
        self._held: dict[str, tuple[str, Placement]] = {
            place.unit: (body.id, place) for body in project.bodies for place in body.holds
        }
        self._places = {
            (sheet.component, pin.name): pin.place
            for sheet in project.datasheets
            for pin in sheet.pins
        }

    def run(self) -> Lengths:
        measured: list[tuple[Wire, Span]] = []
        for wire in self._project.wires:
            if {wire.start.unit, wire.end.unit} <= self._held.keys():
                measured.append((wire, self._measure(wire)))
        issues = [*self._short(measured), *self._wide_turns(), *self._unplaced()]
        if measured:
            issues.append(
                _issue(
                    Severity.NOTE,
                    "wires are compared with the straight line between their ends, plus "
                    f"{SLACK_SHARE:.0%} and {SLACK_MM:g} mm: going round a part takes more",
                )
            )
        return Lengths(issues=tuple(issues), spans=tuple(span for _, span in measured))

    # --- medir ---

    def _spot(self, end: End) -> _Spot:
        body, place = self._held[end.unit]
        component = self._units[end.unit].component
        pose = placement(place.at, place.rotate)
        known = self._places.get((component, end.pin))
        if known is not None:
            low = high = known.at
            points = np.array([known.at], dtype=np.float64)
        else:
            low, high = self._components[component].bounds
            points = np.array(list(itertools.product(*zip(low, high, strict=True))))
        box = Box(
            (low[0] + high[0]) / 2,
            (low[1] + high[1]) / 2,
            low[2],
            *(top - bottom for bottom, top in zip(low, high, strict=True)),
        )
        return _Spot(body, moved(points, pose), Volume(placed(shape_mesh(box, 0.0), pose)))

    def _measure(self, wire: Wire) -> Span:
        one, other = self._spot(wire.start), self._spot(wire.end)
        paths = self._skeleton.between(one.body, other.body)
        # Lejos de un punto, lo más lejano de una caja es siempre una esquina.
        pairs = list(itertools.product(one.points, other.points))
        most, angles = farthest(paths, *(np.array(side) for side in zip(*pairs, strict=True)))
        least = most
        if len(pairs) > 1:
            poses = [self._skeleton.pose(path, angles) for path in paths]
            touching = one.volume.overlaps(other.volume, poses[0], poses[1])
            least = 0.0 if touching else one.volume.gap(other.volume, poses[0], poses[1])
        return Span(wire=wire.id, least_mm=least, most_mm=most, angles=angles)

    # --- contar ---

    def _short(self, measured: Sequence[tuple[Wire, Span]]) -> list[Issue]:
        """Los cables de una misma manguera se dicen de una vez, con el que peor va."""
        groups: dict[tuple[object, ...], list[tuple[Wire, Span]]] = {}
        for wire, span in measured:
            if wire.length >= span.most_mm * (1 + SLACK_SHARE) + SLACK_MM:
                continue
            units = frozenset((wire.start.unit, wire.end.unit))
            key = (units, wire.length, span.least_mm > wire.length, span.exact)
            groups.setdefault(key, []).append((wire, span))
        return [self._too_short(group) for group in groups.values()]

    def _too_short(self, group: Sequence[tuple[Wire, Span]]) -> Issue:
        wire, span = max(group, key=lambda one: one[1].most_mm)
        names = [one.id for one, _ in group]
        units = (wire.start.unit, wire.end.unit)
        plural = len(names) > 1
        are = f"{listed(names)} {'are' if plural else 'is'} {wire.length:g} mm"
        their, them = ("their", "them") if plural else ("its", "it")
        where = f" with {pose_text(span.angles)}" if span.angles else ""
        advice = f"make {them} at least {span.advised_mm:g} mm"
        if span.least_mm > wire.length:
            severity = Severity.ERROR
            apart = "" if span.exact else "at least "
            text = (
                f"{are} and cannot reach: {their} ends get {apart}{span.least_mm:.0f} mm "
                f"apart{where}; {advice}"
            )
        elif span.exact:
            severity = Severity.WARNING
            text = (
                f"{are} and would be too tight: {their} ends get {span.least_mm:.0f} mm "
                f"apart{where}; {advice}"
            )
        else:
            # Si nada se mueve, se ve al montarlo; un cable tirante en un giro se suelta después.
            severity = Severity.WARNING if span.angles else Severity.NOTE
            text = (
                f"{are} and may be too short: {units[0]} and {units[1]} reach up to "
                f"{span.most_mm:.0f} mm from end to end{where}; {advice}, or say where the pins "
                "are in `place`"
            )
        return _issue(severity, text, *names, *units, angles=span.angles)

    def _wide_turns(self) -> list[Issue]:
        wide: dict[str, Joint] = {}
        wires: list[str] = []
        for wire in self._project.wires:
            for joint in self._crossed(wire):
                if joint.high - joint.low >= WIDE_TURN_DEGREES:
                    wide[joint.id] = joint
                    wires.append(wire.id)
        if not wide:
            return []
        turns = listed(f"{joint.id} ({joint.high - joint.low:g}°)" for joint in wide.values())
        return [
            _issue(
                Severity.NOTE,
                f"wires cross joints that turn a lot: {turns}. Lead them close to the axis, or "
                "they wind around it and need more length than is counted here",
                *wide,
                *wires,
            )
        ]

    def _crossed(self, wire: Wire) -> list[Joint]:
        chains = [
            # Lo suelto se queda quieto, como la base.
            self._skeleton.chain(self._held[end.unit][0]) if end.unit in self._held else ()
            for end in (wire.start, wire.end)
            if end.unit in self._held or self._units[end.unit].loose
        ]
        if len(chains) < 2:
            return []
        shared = {joint.id for joint in chains[0]} & {joint.id for joint in chains[1]}
        return [
            joint
            for joint in (*chains[0], *chains[1])
            if joint.id not in shared and joint.kind == "revolute"
        ]

    def _unplaced(self) -> list[Issue]:
        away: dict[str, list[str]] = {}
        for wire in self._project.wires:
            for end in (wire.start, wire.end):
                if end.unit not in self._held:
                    away.setdefault(end.unit, []).append(wire.id)
        return [
            _issue(
                Severity.NOTE,
                f"{unit} {'is loose' if self._units[unit].loose else 'is not mounted anywhere'}, "
                f"so whether {listed(dict.fromkeys(wires))} "
                f"reach{'es' if len(set(wires)) == 1 else ''} it is not checked",
                unit,
                *wires,
            )
            for unit, wires in away.items()
        ]


# --- la postura que más separa dos puntos --------------------------------------------------------


def farthest(
    paths: tuple[Sequence[Joint], Sequence[Joint]], first: Floats, second: Floats
) -> tuple[float, dict[str, float]]:
    """Lo más que se separan dos puntos, uno al final de cada cadena, y en qué postura.

    `first` y `second` traen varias parejas, una por fila; se da la peor. Con las demás
    articulaciones quietas, el cuadrado de la distancia es una sinusoide del ángulo de cada una,
    así que su máximo se sabe sin recorrerla. Con una articulación el resultado es exacto; con
    varias se sube de una en una desde muchas posturas, porque puede haber más de una cima.
    """
    joints = [joint for path in paths for joint in path if joint.kind == "revolute"]
    lows = np.array([joint.low for joint in joints])
    highs = np.array([joint.high for joint in joints])
    starts = np.array([[start_angle(joint) for joint in joints]])
    if len(joints) > 1:
        random = np.random.default_rng(0).uniform(lows, highs, (_RANDOM_STARTS, len(joints)))
        starts = np.concatenate([starts, [lows], [highs], random])
    # La postura de partida va delante para todas las parejas: a igualdad, gana la más sencilla.
    angles = np.repeat(starts, len(first), axis=0)
    one, other = (np.tile(points, (len(starts), 1)) for points in (first, second))

    def squared(values: Floats) -> Floats:
        turns = {joint.id: values[:, column] for column, joint in enumerate(joints)}
        apart = _carried(paths[0], one, turns) - _carried(paths[1], other, turns)
        return np.asarray(np.einsum("ij,ij->i", apart, apart))

    best = squared(angles)
    for _ in range(_ROUNDS if joints else 0):
        for column in range(len(joints)):
            angles[:, column] = _peak(squared, angles, column, lows[column], highs[column])
        before, best = best, squared(angles)
        if np.all(best - before <= 1e-6):
            break
    distances = np.sqrt(best)
    chosen = int(np.argmax(distances >= distances.max() - _SAME_MM))
    named = {j.id: round(float(v), 3) for j, v in zip(joints, angles[chosen], strict=True)}
    return float(distances.max()), named


def _carried(path: Sequence[Joint], points: Floats, turns: Mapping[str, Floats]) -> Floats:
    """Cada punto con sus propios ángulos, visto desde donde empieza la cadena."""
    for joint in reversed(path):
        if joint.kind == "revolute":
            axis = unit_axis(joint.axis)
            angle = np.radians(turns[joint.id])[:, None]
            along = (points @ axis)[:, None] * axis
            points = (
                along + (points - along) * np.cos(angle) + np.cross(axis, points) * np.sin(angle)
            )
        points = points + np.asarray(joint.at)
    return points


def _peak(squared: _Function, angles: Floats, column: int, low: float, high: float) -> Floats:
    """El ángulo de una articulación que más separa, con las demás donde están."""

    def at(degrees: float) -> Floats:
        tried = angles.copy()
        tried[:, column] = degrees
        return squared(tried)

    # Tres puntos bastan para una sinusoide: centro, coseno y seno.
    zero, quarter, half = at(0.0), at(90.0), at(180.0)
    cosine = (zero - half) / 2
    sine = quarter - (zero + half) / 2
    crest = np.degrees(np.arctan2(sine, cosine))
    current = angles[:, column]
    # La misma cima se repite cada vuelta: vale la que caiga en el recorrido.
    crest = np.where(crest > high, crest - 360 * np.ceil((crest - high) / 360), crest)
    crest = np.where(crest < low, crest + 360 * np.ceil((low - crest) / 360), crest)

    def height(degrees: Floats | float) -> Floats:
        return np.asarray(cosine * np.cos(np.radians(degrees)) + sine * np.sin(np.radians(degrees)))

    end = np.where(height(low) >= height(high), low, high)
    best = np.where(crest <= high, crest, end)
    # Lo que no cambia la distancia se deja como estaba.
    return np.asarray(np.where(height(best) > height(current) + 1e-9, best, current))
