"""Lo que pesa cada cuerpo de un proyecto, y cómo se reparte ese peso según la postura."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

import numpy as np

from partsmith.inspection import estimate_filament
from partsmith.mesh import Floats
from partsmith.models import Part, Printer
from partsmith.project.assembly import Meshes
from partsmith.project.coherence import known_components
from partsmith.project.collisions import joined, shape_mesh
from partsmith.project.kinematics import moved, placement, unit_axis
from partsmith.project.models import Body, Joint, Project

#: Una pieza del taller por su identificador, o `None` si no está.
Find = Callable[[str], Part | None]


@dataclass(frozen=True, slots=True)
class Weight:
    """Los gramos de un cuerpo y su momento (gramos por posición), en su sistema."""

    grams: float
    moment: Floats
    #: Lo que lleva y no se sabe lo que pesa.
    unknown: tuple[str, ...] = ()
    #: Su plástico se calcula por su sitio reservado.
    guessed: bool = False

    def plus(self, grams: float, at: Floats) -> Weight:
        return replace(self, grams=self.grams + grams, moment=self.moment + grams * at)

    def without(self, name: str) -> Weight:
        return replace(self, unknown=(*self.unknown, name))


NOTHING = Weight(0.0, np.zeros(3))


def weigh(project: Project, meshes: Meshes, find: Find, *, most: bool = False) -> dict[str, Weight]:
    """Cada cuerpo con lo que lleva. Con `most`, lo más que pueden pesar los componentes."""
    components = known_components(project)
    masses = {
        sheet.component: sheet.mass_g.value + (sheet.mass_g.spread if most else 0)
        for sheet in project.datasheets
    }
    kinds = {unit.id: unit.component for unit in project.units}

    def of(body: Body) -> Weight:
        weight = NOTHING
        if body.part is not None:
            part, mesh = find(body.part), meshes(body.part)
            if part is not None and mesh is not None:
                pose = placement(body.part_at, body.part_rotate)
                weight = weight.plus(part.report.filament_g, moved(mesh.centroid, pose))
            else:
                weight = weight.without(body.id)
        elif body.space:
            room = joined([shape_mesh(shape.as_solid(), 0.0) for shape in body.space])
            weight = replace(
                weight.plus(estimate_filament(room, Printer()), room.centroid), guessed=True
            )
        for place in body.holds:
            name = kinds[place.unit]
            if name not in masses:
                weight = weight.without(place.unit)
                continue
            solids = joined([shape_mesh(solid, 0.0) for solid in components[name].solids])
            at = moved(solids.centroid, placement(place.at, place.rotate))
            weight = weight.plus(masses[name], at)
        return weight

    return {body.id: of(body) for body in project.bodies}


def payload_of(project: Project) -> float:
    """Los gramos que tiene que levantar la punta, si algún objetivo lo dice."""
    return max(
        (
            (goal.least or 0) * (1000 if goal.unit == "kg" else 1)
            for goal in project.goals
            if goal.measure == "payload"
        ),
        default=0.0,
    )


class Hanging:
    """El peso de un cuerpo con todo lo que cuelga de él, para muchas posturas a la vez."""

    def __init__(self, project: Project, weights: Mapping[str, Weight], payload: float) -> None:
        self._weights = weights
        self._tip = project.tip
        self._payload = payload
        self.below: dict[str, list[Joint]] = {body.id: [] for body in project.bodies}
        for joint in project.joints:
            self.below[joint.parent].append(joint)

    def grams(self, body: str, loaded: bool) -> float:
        own = self._weights[body].grams + (self._payload if self._carries(body, loaded) else 0)
        return own + sum(self.grams(joint.child, loaded) for joint in self.below[body])

    def moment(self, body: str, turns: Mapping[str, Floats], loaded: bool) -> Floats:
        """Gramos por posición, en el sistema del cuerpo, por postura."""
        total = self._weights[body].moment
        if self._carries(body, loaded) and self._tip is not None:
            total = total + self._payload * np.asarray(self._tip.at)
        rows = np.asarray(total)[None, :]
        for joint in self.below[body]:
            inner = turned(joint, self.moment(joint.child, turns, loaded), turns)
            rows = rows + inner + self.grams(joint.child, loaded) * np.asarray(joint.at)
        return rows

    def _carries(self, body: str, loaded: bool) -> bool:
        return loaded and self._tip is not None and self._tip.body == body


def turned(
    joint: Joint, points: Floats, turns: Mapping[str, Floats], *, back: bool = False
) -> Floats:
    """Vectores del hijo vistos desde el padre, una postura por fila; con `back`, al revés."""
    if joint.kind != "revolute":
        return points
    axis = unit_axis(joint.axis)
    angle = np.radians(turns[joint.id])[:, None] * (-1 if back else 1)
    along = (points @ axis)[:, None] * axis
    return np.asarray(
        along + (points - along) * np.cos(angle) + np.cross(axis, points) * np.sin(angle)
    )
