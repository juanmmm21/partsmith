"""El encargo de la pieza de un cuerpo: lo que el proyecto ya ha decidido, puesto donde se dibuja.

Quien escribe la pieza no vuelve a teclear dónde va cada cosa: lo recibe en el sistema de su script,
y el mismo reparto viaja con la pieza para que la midan contra él (ADR 0011).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Iterable, Sequence
from typing import Any, Literal

import numpy as np

from partsmith.catalog import SCREWS, Box, Component, ScrewName
from partsmith.errors import ProjectError
from partsmith.mesh import Floats
from partsmith.models import (
    Into,
    Model,
    Mounted,
    Mounting,
    Part,
    Screwing,
    Seat,
    Severity,
    ShaftLine,
    Vec3,
    hole_shape,
    shape_of,
)
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.kinematics import Skeleton, moved, placement, unit_axis
from partsmith.project.models import Body, End, Fastener, Issue, Joint, Project, Stage, Wire
from partsmith.screws import drill, seats

#: Lo que se puede apartar una pieza de donde se midió sin que haya que decirlo.
SEAT_MM = 0.05


class Line(Model):
    """Una recta: un punto por el que pasa y hacia dónde va."""

    at: Vec3
    axis: Vec3


class ScrewHole(Line):
    diameter: float


class RoomShape(Model):
    """Un trozo del sitio reservado. `at` es el centro de la cara desde la que crece."""

    kind: Literal["box", "cylinder"]
    at: Vec3
    rotate: Vec3
    #: Ancho, fondo y alto; en un cilindro, el diámetro dos veces y el alto.
    size: Vec3


class HeldUnit(Model):
    unit: str
    component: str
    title: str
    purpose: str
    #: Cómo están orientadas las medidas del componente antes de colocarlo.
    frame: str
    at: Vec3
    rotate: Vec3
    #: La caja que ocupa, ya colocado.
    low: Vec3
    high: Vec3
    screw_holes: tuple[ScrewHole, ...] = ()
    shaft: Line | None = None
    approximate: str = ""


class JointSide(Model):
    """Una articulación de este cuerpo, vista desde él con todo a 0°."""

    joint: str
    other_body: str
    turns: bool
    at: Vec3
    axis: Vec3 | None = None
    low: float = 0.0
    high: float = 0.0
    motor: str | None = None
    #: Si el motor va en este cuerpo. Si no, esta pieza se atornilla a su eje.
    holds_motor: bool = False


class Cable(Model):
    wire: str
    #: `inside`: no sale del cuerpo. `leaves`: un extremo está aquí. `passes`: solo lo cruza.
    path: Literal["inside", "leaves", "passes"]
    start: str
    end: str
    #: De los extremos que están en este cuerpo, los que se sabe por dónde salen.
    places: dict[str, Vec3]
    #: Las articulaciones que lo doblan.
    crosses: tuple[str, ...] = ()
    awg: int
    #: Solo el cobre: el aislante depende del cable que se compre.
    copper_mm: float
    colour: str = ""


class ScrewSet(Model):
    """Unos tornillos de la pieza y lo que piden de ella. Sale de `Fastener` y del componente."""

    #: La unidad, o la articulación si van al plato de su motor. Es lo que pide `drill()`.
    holds: str
    screw: ScrewName
    length: float
    count: int
    into: Into
    #: El agujero de la pieza, y lo que ocupan la cabeza y la tuerca.
    hole_diameter: float
    head_diameter: float
    head_height: float
    nut_width: float | None = None
    nut_height: float | None = None
    #: Los agujeros de lo que sujetan. Los de un plato pueden girar todos a la vez sobre su eje.
    seats: tuple[Seat, ...] = ()


class Brief(Model):
    """Todo en el sistema del script: el del cuerpo, girado como se va a imprimir la pieza."""

    body: str
    #: Giro que lleva la pieza impresa a su sitio. Se cambia con `part_rotate` en el proyecto.
    part_rotate: Vec3
    part: str | None = None
    room: tuple[RoomShape, ...] = ()
    holds: tuple[HeldUnit, ...] = ()
    joints: tuple[JointSide, ...] = ()
    cables: tuple[Cable, ...] = ()
    screws: tuple[ScrewSet, ...] = ()
    not_checked: tuple[str, ...]


NOT_CHECKED = (
    "whether each component can be slid into its place and out again",
    "whether there is a way through for the cables and their plugs",
    "whether the pocket of a nut stops it from turning, and any screw that does not say what it "
    "holds",
    "whether the part is strong enough",
)


def mounting_of(project: Project, body: str) -> Mounting:
    """Lo que se le manda a medir a la caja, con las cifras del proyecto tal cual."""
    chosen = _body(project, body)
    components = known_components(project)
    units = {unit.id: unit.component for unit in project.units}
    return Mounting(
        body=chosen.id,
        rotate=chosen.part_rotate,
        room=chosen.space,
        units=tuple(
            _mounted(place.unit, components[units[place.unit]], place.at, place.rotate)
            for place in chosen.holds
        ),
        screws=tuple(
            job
            for fastener in chosen.fasteners
            if (job := screwing(project, chosen, fastener)) is not None
        ),
    )


def screwing(project: Project, body: Body, fastener: Fastener) -> Screwing | None:
    """Esos tornillos con los agujeros de lo que sujetan, o `None` si no han dicho qué es."""
    components = known_components(project)
    units = {unit.id: components[unit.component] for unit in project.units}
    found: tuple[Seat, ...] = ()
    shaft: ShaftLine | None = None
    if fastener.unit is not None:
        holds = fastener.unit
        place = next(place for place in body.holds if place.unit == holds)
        component = units[holds]
        found = _seats(seats(component, component.holes), placement(place.at, place.rotate))
    elif fastener.joint is not None:
        holds = fastener.joint
        joint = next(joint for joint in project.joints if joint.id == holds)
        if joint.actuator is None:
            return None
        component, pose = units[joint.actuator], _motor_from(project, joint, body)
        if component.shaft is not None and component.horn and pose is not None:
            found = _seats(seats(component, component.horn), pose)
            line = _line(component.shaft.at, component.shaft.axis, pose)
            shaft = ShaftLine(at=line.at, axis=line.axis)
    else:
        return None
    return Screwing(
        holds=holds,
        screw=fastener.screw,
        length=fastener.length,
        count=fastener.count,
        into=fastener.into,
        seats=found,
        shaft=shaft,
    )


def _motor_from(project: Project, joint: Joint, body: Body) -> Floats | None:
    """Dónde está el motor de una articulación, visto a 0° desde el cuerpo de su otro lado."""
    for holder in project.bodies:
        for place in holder.holds:
            if place.unit == joint.actuator:
                shift = np.array(joint.at) * (1 if holder.id == joint.child else -1)
                pose = placement(place.at, place.rotate)
                pose[:3, 3] += shift
                return pose
    return None


def _seats(found: Iterable[Seat], pose: Floats) -> tuple[Seat, ...]:
    return tuple(seat.model_copy(update=dict(_line(seat.at, seat.axis, pose))) for seat in found)


def _body(project: Project, name: str) -> Body:
    if any(issue.severity is Severity.ERROR for issue in check_coherence(project)):
        raise ProjectError("the document contradicts itself: fix that before making its parts")
    for body in project.bodies:
        if body.id == name:
            return body
    known = ", ".join(body.id for body in project.bodies) or "none yet"
    raise ProjectError(f"there is no body called {name!r}; there are: {known}")


def _mounted(unit: str, component: Component, at: Vec3, rotate: Vec3) -> Mounted:
    shaft = component.shaft
    return Mounted(
        unit=unit,
        component=component.name,
        title=component.title,
        kind=component.kind,
        frame=component.frame,
        solids=tuple(shape_of(solid) for solid in component.solids),
        holes=tuple(hole_shape(hole) for hole in component.holes),
        mount_z=component.mount_z,
        shaft=None if shaft is None else ShaftLine(at=shaft.at, axis=shaft.axis),
        source=component.source,
        approximate=component.approximate,
        at=at,
        rotate=rotate,
    )


def brief(project: Project, body: str) -> Brief:
    chosen = _body(project, body)
    return Brief(
        body=chosen.id,
        part_rotate=chosen.part_rotate,
        part=chosen.part,
        room=_room(chosen),
        holds=_holds(project, chosen),
        joints=_joints(project, chosen),
        cables=_cables(project, chosen),
        screws=_screws(project, chosen),
        not_checked=NOT_CHECKED,
    )


# --- en el sistema del script --------------------------------------------------------------------


def _to_script(body: Body) -> Floats:
    return np.asarray(np.linalg.inv(placement((0.0, 0.0, 0.0), body.part_rotate)))


def _vec(values: Iterable[float]) -> Vec3:
    x, y, z = (round(float(value), 3) + 0.0 for value in values)
    return x, y, z


def turns_of(pose: Floats) -> Vec3:
    """Los giros en X, Y y Z sobre ejes fijos que dan esa rotación, como los pide `rotate`."""
    flat = math.hypot(pose[0, 0], pose[1, 0])
    y = math.atan2(-pose[2, 0], flat)
    if flat > 1e-9:
        x, z = math.atan2(pose[2, 1], pose[2, 2]), math.atan2(pose[1, 0], pose[0, 0])
    else:
        # Con Y a 90°, X y Z giran sobre la misma recta: vale con uno.
        x, z = math.atan2(-pose[1, 2], pose[1, 1]), 0.0
    return _vec(math.degrees(angle) for angle in (x, y, z))


def _line(at: Sequence[float], axis: Sequence[float], pose: Floats) -> Line:
    return Line(
        at=_vec(moved(np.asarray(at, dtype=np.float64), pose)),
        axis=_vec(pose[:3, :3] @ unit_axis(axis)),
    )


def _room(body: Body) -> tuple[RoomShape, ...]:
    pose = _to_script(body)
    shapes: list[RoomShape] = []
    for shape in body.space:
        solid = shape.as_solid()
        shapes.append(
            RoomShape(
                kind=shape.kind,
                at=_vec(moved(np.array(shape.at), pose)),
                rotate=turns_of(pose),
                size=(solid.dx, solid.dy, solid.dz)
                if isinstance(solid, Box)
                else (solid.diameter, solid.diameter, solid.height),
            )
        )
    return tuple(shapes)


def _holds(project: Project, body: Body) -> tuple[HeldUnit, ...]:
    units = {unit.id: unit for unit in project.units}
    held: list[HeldUnit] = []
    for one in mounting_of(project, body.id).units:
        component = one.as_component()
        pose = _to_script(body) @ placement(one.at, one.rotate)
        corners = moved(_corners(component), pose)
        held.append(
            HeldUnit(
                unit=one.unit,
                component=component.name,
                title=component.title,
                purpose=units[one.unit].purpose,
                frame=component.frame,
                at=_vec(pose[:3, 3]),
                rotate=turns_of(pose),
                low=_vec(corners.min(axis=0)),
                high=_vec(corners.max(axis=0)),
                screw_holes=tuple(
                    ScrewHole(
                        diameter=hole.diameter,
                        **dict(_line((hole.x, hole.y, component.mount_z), (0, 0, 1), pose)),
                    )
                    for hole in component.holes
                ),
                shaft=None
                if component.shaft is None
                else _line(component.shaft.at, component.shaft.axis, pose),
                approximate=component.approximate,
            )
        )
    return tuple(held)


def _screws(project: Project, body: Body) -> tuple[ScrewSet, ...]:
    sets: list[ScrewSet] = []
    for job in mounting_of(project, body.id).screws:
        size = SCREWS[job.screw]
        nut = job.into == "nut"
        sets.append(
            ScrewSet(
                **job.model_dump(include={"holds", "screw", "length", "count", "into"}),
                hole_diameter=drill(size, job.into),
                head_diameter=size.head_diameter,
                head_height=size.head_height,
                nut_width=size.nut_width if nut else None,
                nut_height=size.nut_height if nut else None,
                seats=_seats(job.seats, _to_script(body)),
            )
        )
    return tuple(sets)


def _corners(component: Component) -> Floats:
    return np.array(list(itertools.product(*zip(*component.bounds, strict=True))))


def _joints(project: Project, body: Body) -> tuple[JointSide, ...]:
    held = {place.unit for place in body.holds}
    pose = _to_script(body)
    sides: list[JointSide] = []
    for joint in project.joints:
        if body.id not in (joint.parent, joint.child):
            continue
        # A 0° los sistemas de padre e hijo son paralelos y el origen del hijo está en el eje.
        parent = joint.parent == body.id
        line = _line(joint.at if parent else (0.0, 0.0, 0.0), joint.axis, pose)
        turns = joint.kind == "revolute"
        sides.append(
            JointSide(
                joint=joint.id,
                other_body=joint.child if parent else joint.parent,
                turns=turns,
                at=line.at,
                axis=line.axis if turns else None,
                low=joint.low,
                high=joint.high,
                motor=joint.actuator,
                holds_motor=joint.actuator in held,
            )
        )
    return tuple(sides)


def _cables(project: Project, body: Body) -> tuple[Cable, ...]:
    skeleton = Skeleton(project)
    holder = {place.unit: one.id for one in project.bodies for place in one.holds}
    components = {unit.id: unit.component for unit in project.units}
    placed = {place.unit: placement(place.at, place.rotate) for place in body.holds}
    pins = {
        (sheet.component, pin.name): pin.place.at
        for sheet in project.datasheets
        for pin in sheet.pins
        if pin.place is not None
    }

    def path(wire: Wire) -> tuple[Literal["inside", "leaves", "passes"] | None, tuple[str, ...]]:
        here = [end.unit in placed for end in (wire.start, wire.end)]
        # Lo suelto no tiene cuerpo: no se sabe qué cruza su cable.
        if any(end.unit not in holder for end in (wire.start, wire.end)):
            return ("leaves" if any(here) else None), ()
        ways = skeleton.between(holder[wire.start.unit], holder[wire.end.unit])
        joints = [joint for way in ways for joint in way]
        crossed = tuple(joint.id for joint in joints if joint.kind == "revolute")
        if all(here):
            return "inside", ()
        if any(here):
            return "leaves", crossed
        between = {name for joint in joints for name in (joint.parent, joint.child)}
        return ("passes" if body.id in between else None), crossed

    def places(ends: Iterable[End]) -> dict[str, Vec3]:
        found: dict[str, Vec3] = {}
        for end in ends:
            at = pins.get((components[end.unit], end.pin))
            if end.unit in placed and at is not None:
                pose = _to_script(body) @ placed[end.unit]
                found[_name(end)] = _vec(moved(np.array(at), pose))
        return found

    cables: list[Cable] = []
    for wire in project.wires:
        how, crossed = path(wire)
        if how is not None:
            cables.append(
                Cable(
                    wire=wire.id,
                    path=how,
                    start=_name(wire.start),
                    end=_name(wire.end),
                    places=places((wire.start, wire.end)),
                    crosses=crossed,
                    awg=wire.awg,
                    copper_mm=round(wire.copper_mm, 2),
                    colour=wire.colour,
                )
            )
    return tuple(cables)


def _name(end: End) -> str:
    return f"{end.unit} {end.pin}"


# --- la pieza, de vuelta en el proyecto ----------------------------------------------------------


def seat(part: Part) -> Vec3:
    """El `part_at` que deja la pieza guardada donde se midió: deshace lo que se subió."""
    mounting = part.requirements.mounting
    if mounting is None:
        raise ProjectError(f"the part {part.id} was not made for a body of a project")
    up = placement((0.0, 0.0, 0.0), mounting.rotate)[:3, 2]
    return _vec(-part.report.raised * up)


def entry(part: Part) -> dict[str, Any] | None:
    """El cambio que pone la pieza en su cuerpo, o `None` si no es de ninguno o tiene errores."""
    mounting = part.requirements.mounting
    if mounting is None or not part.report.printable:
        return None
    return {
        "bodies": [
            {
                "id": mounting.body,
                "part": part.id,
                "part_at": list(seat(part)),
                "part_rotate": list(mounting.rotate),
                "space": [],
            }
        ]
    }


def check_parts(project: Project, find: Callable[[str], Part | None]) -> list[Issue]:
    """Si cada pieza se midió contra lo que su cuerpo lleva ahora, y está donde se midió."""
    issues: list[Issue] = []
    for body in project.bodies:
        part = find(body.part) if body.part is not None else None
        if part is None:
            continue  # Que no esté en el taller ya lo dice el ensamblaje.
        made_for = part.requirements.mounting
        if made_for is None:
            if body.holds:
                message = (
                    f"the part of {body.id} was not made for this project: nobody has checked that "
                    "it holds what the body carries"
                )
                issues.append(_issue(Severity.NOTE, message, body.id))
            continue
        if _carried(made_for) != _carried(mounting_of(project, body.id)):
            message = (
                f"what {body.id} carries has changed since its part was measured: make it again"
            )
            issues.append(_issue(Severity.WARNING, message, body.id))
        elif math.dist(seat(part), body.part_at) > SEAT_MM:
            where = ", ".join(f"{value:g}" for value in seat(part))
            message = f"the part of {body.id} is not where it was measured: part_at is ({where})"
            issues.append(_issue(Severity.WARNING, message, body.id))
    return issues


def _carried(mounting: Mounting) -> object:
    """Lo que obliga a rehacer una pieza si cambia. El sitio reservado, no: ya hay pieza."""
    shape = {"solids", "holes", "mount_z", "at", "rotate"}
    units = {unit.unit: unit.model_dump(include=shape) for unit in mounting.units}
    return mounting.rotate, units, mounting.screws


def _issue(severity: Severity, message: str, about: str) -> Issue:
    return Issue(stage=Stage.ASSEMBLY, severity=severity, message=message, about=(about,))
