"""La segunda etapa: colocar piezas y componentes, moverlos y ver si algo se toca o no llega.

Qué es un error y qué un aviso: una articulación tiene que poder hacer entero el recorrido que
declara. Que un brazo pueda golpearse combinando varias es normal, y es el firmware quien tiene
que evitarlo: se avisa con una postura de ejemplo.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

import numpy as np
from pydantic import Field

from partsmith.errors import NotFoundError, ProjectError
from partsmith.mesh import Floats, Mesh, from_stl
from partsmith.models import Model, Severity
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.collisions import (
    CONTACT_MM,
    MAX_POSES,
    STEP_DEGREES,
    Pair,
    Volume,
    joined,
    placed,
    shape_mesh,
    shrunk,
)
from partsmith.project.kinematics import (
    Skeleton,
    moved,
    placement,
    pose_text,
    start_angle,
    unit_axis,
)
from partsmith.project.models import Body, Issue, Joint, Project, Stage
from partsmith.store import Store

#: La malla de una pieza del taller, o `None` si no está.
Meshes = Callable[[str], Mesh | None]

#: Lo que se puede desviar el eje de un motor del de su articulación.
AXIS_MM = 0.2
AXIS_DEGREES = 0.5
#: Posturas que se miran entre todas las parejas: un proyecto con muchos cuerpos también acaba.
TOTAL_POSES = 200_000
#: A más distancia, el motor no llega a lo que tiene que mover.
REACHED_MM = 0.5


class Assembly(Model):
    """Lo que las etapas siguientes necesitan saber del montaje."""

    issues: tuple[Issue, ...]
    #: Lo más lejos que llega la punta del eje desde el que se mide, y en qué postura.
    reach_mm: float | None = None
    reach_angles: dict[str, float] = Field(default_factory=dict)


@dataclass(frozen=True)
class _Element:
    """Algo que ocupa sitio en un cuerpo: su pieza, su espacio reservado o una unidad."""

    name: str
    volume: Volume
    reserved: bool = False


def stored_meshes(store: Store) -> Meshes:
    def read(identifier: str) -> Mesh | None:
        try:
            return from_stl(store.file(identifier, "stl").read_bytes())
        except (NotFoundError, FileNotFoundError):
            return None

    return read


def assemble(project: Project, meshes: Meshes) -> Assembly:
    if any(issue.severity is Severity.ERROR for issue in check_coherence(project)):
        return Assembly(issues=(_error("the document contradicts itself: fix that first"),))
    return _Assembler(project, meshes).run()


def posed(project: Project, meshes: Meshes, angles: Mapping[str, float]) -> Mesh:
    """Todo montado en una postura, en una sola malla para dibujarla."""
    if not project.bodies:
        raise ProjectError("the project has no bodies yet: there is nothing to draw")
    if any(issue.severity is Severity.ERROR for issue in check_coherence(project)):
        raise ProjectError("the document contradicts itself: fix that before drawing it")
    turning = {joint.id: joint for joint in project.joints if joint.kind == "revolute"}
    for name, angle in angles.items():
        if name not in turning:
            raise ProjectError(f"there is no joint called {name!r} that turns")
        if not turning[name].low <= angle <= turning[name].high:
            raise ProjectError(
                f"{name} turns from {turning[name].low:g}° to {turning[name].high:g}°, "
                f"not to {angle:g}°"
            )
    mesh = _Assembler(project, meshes).posed(angles)
    if mesh is None:
        raise ProjectError("no body has a part, a reserved space or a component to draw")
    return mesh


def first_hit(
    project: Project, meshes: Meshes, poses: Iterable[Mapping[str, float]]
) -> tuple[str, Mapping[str, float]] | None:
    """La primera de esas posturas en la que se tocan dos cuerpos que montados no se tocaban."""
    return _Assembler(project, meshes).first_hit(poses)


def _issue(
    severity: Severity, message: str, *about: str, angles: Mapping[str, float] | None = None
) -> Issue:
    return Issue(
        stage=Stage.ASSEMBLY,
        severity=severity,
        message=message,
        about=about,
        angles=dict(angles or {}),
    )


def _error(message: str, *about: str, angles: Mapping[str, float] | None = None) -> Issue:
    return _issue(Severity.ERROR, message, *about, angles=angles)


class _Assembler:
    def __init__(self, project: Project, meshes: Meshes) -> None:
        self._project = project
        self._meshes = meshes
        self._skeleton = Skeleton(project)
        self._components = known_components(project)
        self._units = {unit.id: unit for unit in project.units}
        self._issues: list[Issue] = []
        self._poses_left = TOTAL_POSES
        self._elements = {body.id: self._fill(body) for body in project.bodies}
        self._volumes = {
            name: Volume(joined([element.volume.mesh for element in elements]))
            for name, elements in self._elements.items()
            if elements
        }
        self._pairs = {
            (first, second): Pair(
                self._skeleton,
                (first, self._volumes[first]),
                (second, self._volumes[second]),
            )
            for first, second in itertools.combinations(self._volumes, 2)
        }

    def run(self) -> Assembly:
        self._check_inside_bodies()
        for joint in self._project.joints:
            self._check_motor(joint)
        for pair in self._pairs:
            self._check_pair(*pair)
        reach, angles = self._check_reach()
        return Assembly(issues=tuple(self._issues), reach_mm=reach, reach_angles=angles)

    def posed(self, angles: Mapping[str, float]) -> Mesh | None:
        placed_bodies = [
            placed(volume.mesh, self._skeleton.body_pose(body, angles))
            for body, volume in self._volumes.items()
        ]
        return joined(placed_bodies) if placed_bodies else None

    def first_hit(
        self, poses: Iterable[Mapping[str, float]]
    ) -> tuple[str, Mapping[str, float]] | None:
        apart = [pair for pair in self._pairs if not self._touch(*pair, {})]
        for angles in poses:
            for first, second in apart:
                if self._touch(first, second, angles):
                    return self._who(first, second, angles), angles
        return None

    def _touch(self, first: str, second: str, angles: Mapping[str, float]) -> bool:
        poses = (self._skeleton.body_pose(body, angles) for body in (first, second))
        return self._volumes[first].overlaps(self._volumes[second], *poses)

    def _fill(self, body: Body) -> list[_Element]:
        elements: list[_Element] = []
        if body.part is not None:
            mesh = self._meshes(body.part)
            if mesh is None or len(mesh.triangles) == 0:
                self._issues.append(
                    _error(f"{body.id} uses the part {body.part}, which is not in the workshop")
                )
            else:
                pose = placement(body.part_at, body.part_rotate)
                elements.append(_Element(body.id, Volume(placed(shrunk(mesh), pose))))
        elif body.space:
            self._issues.append(
                _issue(
                    Severity.NOTE,
                    f"{body.id} has no part yet: the space reserved for it is what was checked",
                    body.id,
                )
            )
            elements += [
                _Element(body.id, Volume(shape_mesh(shape.as_solid())), reserved=True)
                for shape in body.space
            ]
        else:
            self._issues.append(
                _issue(
                    Severity.WARNING,
                    f"{body.id} has no part and no space reserved for one: "
                    "nothing says whether it fits",
                    body.id,
                )
            )
        for place in body.holds:
            component = self._components[self._units[place.unit].component]
            mesh = joined([shape_mesh(solid) for solid in component.solids])
            pose = placement(place.at, place.rotate)
            elements.append(_Element(place.unit, Volume(placed(mesh, pose))))
        return elements

    def _check_inside_bodies(self) -> None:
        still = np.eye(4)
        for body, elements in self._elements.items():
            for one, other in itertools.combinations(elements, 2):
                # En el espacio reservado va la pieza con los huecos de lo que el cuerpo lleva.
                if one.reserved or other.reserved:
                    continue
                if one.volume.overlaps(other.volume, still, still):
                    self._issues.append(
                        _error(
                            f"in {body}, {one.name} and {other.name} take the same place",
                            one.name,
                            other.name,
                        )
                    )

    def _check_motor(self, joint: Joint) -> None:
        if joint.actuator is None:
            return
        motor = self._units[joint.actuator]
        shaft = self._components[motor.component].shaft
        places = [
            (body.id, place)
            for body in self._project.bodies
            for place in body.holds
            if place.unit == motor.id
        ]
        if not places:
            return  # La coherencia ya avisa de que no lo sujeta nadie.
        if shaft is None:
            self._issues.append(
                _issue(
                    Severity.WARNING,
                    f"nothing says where the shaft of {motor.component} is: "
                    f"it may not be on the axis of {joint.id}",
                    joint.id,
                    motor.id,
                )
            )
            return
        holder, place = places[0]
        pose = placement(place.at, place.rotate)
        # A 0° los sistemas de padre e hijo son paralelos y el origen del hijo está en el eje.
        axis_at = np.asarray(joint.at) if holder == joint.parent else np.zeros(3)
        axis, turning = unit_axis(joint.axis), pose[:3, :3] @ unit_axis(shaft.axis)
        away = moved(np.asarray(shaft.at, dtype=np.float64), pose) - axis_at
        offset = float(np.linalg.norm(np.cross(away, axis)))
        tilt = math.degrees(
            math.atan2(np.linalg.norm(np.cross(axis, turning)), abs(axis @ turning))
        )
        if offset > AXIS_MM or tilt > AXIS_DEGREES:
            self._issues.append(
                _error(
                    f"the shaft of {motor.id} is not on the axis of {joint.id}: "
                    f"{offset:.1f} mm away and tilted {tilt:.1f}°",
                    joint.id,
                    motor.id,
                )
            )
            return
        self._check_grip(joint, motor.id, holder)

    def _check_grip(self, joint: Joint, motor: str, holder: str) -> None:
        """El motor tiene que tocar el cuerpo que no lo sujeta: si no, gira en el aire."""
        driven = joint.child if holder == joint.parent else joint.parent
        if driven not in self._volumes:
            return
        volume = next(e.volume for e in self._elements[holder] if e.name == motor)
        parent_view = np.eye(4)
        child_view = self._skeleton.pose([joint], {})
        views = {joint.parent: parent_view, joint.child: child_view}
        gap = volume.gap(self._volumes[driven], views[holder], views[driven]) - 2 * CONTACT_MM
        if gap > REACHED_MM:
            self._issues.append(
                _error(
                    f"{motor} does not reach {driven}, which it has to move: "
                    f"there are {gap:.1f} mm between them",
                    joint.id,
                    motor,
                )
            )

    def _check_pair(self, first: str, second: str) -> None:
        pair = self._pairs[first, second]
        if pair.overlaps({}):
            start = {joint.id: start_angle(joint) for joint in pair.moving}
            where = f" with {pose_text(start)}" if start else ""
            self._issues.append(
                _error(
                    f"{self._who(first, second, start)} take the same place{where}, "
                    "before anything moves",
                    first,
                    second,
                    angles=start,
                )
            )
        elif len(pair.moving) == 1:
            joint = pair.moving[0]
            sweep = pair.sweep()
            if not sweep.clear:
                beyond = {joint.id: sweep.high + STEP_DEGREES}
                if sweep.high == joint.high:
                    beyond = {joint.id: sweep.low - STEP_DEGREES}
                self._issues.append(
                    _error(
                        f"{joint.id} cannot turn from {joint.low:g}° to {joint.high:g}°: "
                        f"it is free from {sweep.low:.0f}° to {sweep.high:.0f}° and then "
                        f"{self._who(first, second, beyond)} hit each other",
                        joint.id,
                        first,
                        second,
                        angles=beyond,
                    )
                )
        elif pair.moving:
            found = pair.search(min(MAX_POSES, self._poses_left))
            self._poses_left -= found.poses
            if found.hit:
                self._issues.append(
                    _issue(
                        Severity.WARNING,
                        f"{self._who(first, second, found.angles)} can hit each other, for "
                        f"example with {pose_text(found.angles)}: the firmware has to avoid it",
                        first,
                        second,
                        angles=found.angles,
                    )
                )
            elif found.gap == math.inf:
                self._issues.append(
                    _issue(
                        Severity.WARNING,
                        f"there are too many bodies to check whether {first} and {second} "
                        "hit each other",
                        first,
                        second,
                    )
                )
            elif found.gap is not None:
                self._issues.append(
                    _issue(
                        Severity.WARNING,
                        f"{first} and {second} pass too close to be sure they never touch: "
                        f"{found.gap:.1f} mm with {pose_text(found.angles)}",
                        first,
                        second,
                        angles=found.angles,
                    )
                )

    def _who(self, first: str, second: str, angles: Mapping[str, float]) -> str:
        """Los nombres de lo que se toca, bajando del cuerpo a la unidad si es una unidad."""
        paths = self._skeleton.between(first, second)
        one_pose, other_pose = (self._skeleton.pose(path, angles) for path in paths)
        for one, other in itertools.product(self._elements[first], self._elements[second]):
            if one.volume.overlaps(other.volume, one_pose, other_pose):
                return f"{_named(one, first)} and {_named(other, second)}"
        return f"{first} and {second}"

    def _check_reach(self) -> tuple[float | None, dict[str, float]]:
        tip = self._project.tip
        if tip is None:
            return None, {}
        reach, angles = self._farthest(tip.measured_from, tip.body, tip.at)
        root = self._skeleton.joints[tip.measured_from]
        turns = np.arange(root.low, root.high + STEP_DEGREES, 5 * STEP_DEGREES).clip(max=root.high)
        poses = [angles | {root.id: float(turn)} for turn in sorted(turns, key=abs)]
        free = next((pose for pose in poses if self._free(pose)), None)
        # Si algo ya se toca parado, todas las posturas chocan y repetirlo aquí no ayuda.
        if free is None and self._free({}):
            stretched = f" ({pose_text(angles)})" if angles else ""
            self._issues.append(
                _error(
                    f"the arm cannot stretch out without hitting itself{stretched}",
                    tip.body,
                    angles=angles,
                )
            )
        for goal in self._project.goals:
            if goal.measure != "reach":
                continue
            if goal.least is not None and reach < goal.least - 0.05:
                self._issues.append(
                    _error(f"it reaches {reach:.0f} mm and has to reach {goal.least:g}", goal.id)
                )
            if goal.most is not None and reach > goal.most + 0.05:
                self._issues.append(
                    _error(f"it reaches {reach:.0f} mm and cannot go past {goal.most:g}", goal.id)
                )
        return reach, free or angles

    def _free(self, angles: Mapping[str, float]) -> bool:
        return all(pair.gap(angles) > 0 for pair in self._pairs.values())

    def _farthest(
        self, root: str, body: str, point: tuple[float, float, float]
    ) -> tuple[float, dict[str, float]]:
        """La postura que más aleja la punta del eje.

        Sube por la cuesta desde varias posturas, porque puede haber más de una cima.
        """
        from scipy.optimize import minimize

        chain = [joint for joint in self._skeleton.chain(body) if joint.kind == "revolute"]
        below = chain[[joint.id for joint in chain].index(root) + 1 :]

        def distance(values: Floats) -> float:
            named = {j.id: float(v) for j, v in zip(below, values, strict=True)}
            return self._skeleton.distance_to_axis(root, body, point, named)

        if not below:
            return distance(np.empty(0)), {}
        limits = [(joint.low, joint.high) for joint in below]
        starts = [np.array([start_angle(joint) for joint in below])]
        random = np.random.default_rng(0)
        lows, highs = np.array(limits).T
        starts += list(random.uniform(lows, highs, size=(200, len(below))))
        starts.sort(key=distance, reverse=True)
        best = starts[0]
        for start in starts[:6]:
            found = minimize(lambda v: -distance(v), start, bounds=limits, method="L-BFGS-B").x
            if distance(found) > distance(best) + 1e-6:
                best = found
        angles = {joint.id: round(float(v), 3) for joint, v in zip(below, best, strict=True)}
        return distance(best), angles


def _named(element: _Element, body: str) -> str:
    return element.name if element.name == body else f"{element.name} (in {body})"
