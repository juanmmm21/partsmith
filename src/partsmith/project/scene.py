"""Lo que hace falta para dibujar un proyecto y moverlo fuera de aquí, sin volver a preguntar.

Las cajas y los cilindros van como medidas y las piezas por su identificador: quien dibuja ya sabe
hacer unas y pedir las otras. El ensamblaje se comprueba en `assembly.py`; esto solo lo describe.
"""

from __future__ import annotations

from typing import Literal

from partsmith.catalog import Box, Cylinder
from partsmith.errors import NotFoundError, ProjectError
from partsmith.models import Model, Severity
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.kinematics import placement, start_angle, unit_axis
from partsmith.project.models import Body, BoxShape, CylinderShape, Point, Project, Shape
from partsmith.store import Store


class Element(Model):
    """Algo que se ve en un cuerpo: su pieza, el sitio reservado para ella o un componente."""

    name: str
    kind: Literal["part", "space", "unit"]
    title: str = ""
    purpose: str = ""
    component: str | None = None
    #: La pieza del taller cuyo STL hay que pedir.
    part: str | None = None
    #: Dentro del cuerpo: matriz 4 × 4 por filas.
    pose: tuple[float, ...]
    solids: tuple[Shape, ...] = ()


class SceneBody(Model):
    id: str
    elements: tuple[Element, ...]


class Hinge(Model):
    """Una articulación lista para girar: `axis` mide uno y `start` es donde empieza."""

    id: str
    parent: str
    child: str
    turns: bool
    at: Point
    axis: tuple[float, float, float]
    low: float
    high: float
    start: float


class LooseUnit(Model):
    name: str
    title: str
    purpose: str


class Scene(Model):
    bodies: tuple[SceneBody, ...]
    joints: tuple[Hinge, ...]
    #: Lo que va aparte, unido por un cable. No se dibuja, porque nadie ha dicho dónde está.
    loose: tuple[LooseUnit, ...]


def drawable(project: Project) -> bool:
    return bool(project.bodies) and not _contradicts(project)


def scene(project: Project, store: Store) -> Scene:
    if _contradicts(project):
        raise ProjectError("the document contradicts itself: fix that before drawing it")
    components = known_components(project)
    units = {unit.id: unit for unit in project.units}

    def fill(body: Body) -> SceneBody:
        elements: list[Element] = []
        if body.part is not None and _is_stored(store, body.part):
            pose = _flat(body.part_at, body.part_rotate)
            elements.append(Element(name=body.id, kind="part", part=body.part, pose=pose))
        elif body.space:
            pose = _flat((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
            elements.append(Element(name=body.id, kind="space", pose=pose, solids=body.space))
        for place in body.holds:
            unit = units[place.unit]
            component = components[unit.component]
            elements.append(
                Element(
                    name=unit.id,
                    kind="unit",
                    title=component.title,
                    purpose=unit.purpose,
                    component=component.name,
                    pose=_flat(place.at, place.rotate),
                    solids=tuple(_shape(solid) for solid in component.solids),
                )
            )
        return SceneBody(id=body.id, elements=tuple(elements))

    return Scene(
        bodies=tuple(fill(body) for body in project.bodies),
        joints=tuple(
            Hinge(
                id=joint.id,
                parent=joint.parent,
                child=joint.child,
                turns=joint.kind == "revolute",
                at=joint.at,
                axis=_axis(joint.axis) if joint.kind == "revolute" else (0.0, 0.0, 1.0),
                low=joint.low,
                high=joint.high,
                start=start_angle(joint),
            )
            for joint in project.joints
        ),
        loose=tuple(
            LooseUnit(name=unit.id, title=components[unit.component].title, purpose=unit.purpose)
            for unit in project.units
            if unit.loose
        ),
    )


def _contradicts(project: Project) -> bool:
    return any(issue.severity is Severity.ERROR for issue in check_coherence(project))


def _is_stored(store: Store, part: str) -> bool:
    try:
        return store.file(part, "stl").is_file()
    except NotFoundError:
        return False


def _flat(at: Point, rotate: tuple[float, float, float]) -> tuple[float, ...]:
    return tuple(float(value) for value in placement(at, rotate).reshape(-1))


def _axis(axis: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = unit_axis(axis)
    return float(x), float(y), float(z)


def _shape(solid: Box | Cylinder) -> Shape:
    at = (solid.x, solid.y, solid.z)
    if isinstance(solid, Box):
        return BoxShape(kind="box", at=at, size=(solid.dx, solid.dy, solid.dz))
    return CylinderShape(kind="cylinder", at=at, diameter=solid.diameter, height=solid.height)
