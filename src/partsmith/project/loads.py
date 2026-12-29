"""Si cada motor puede con el peso que mueve, en la postura en la que más le cuesta.

Solo cuenta el peso, quieto: ni lo que cuesta arrancar, ni los roces, ni un empujón. El plástico
sale de la pieza terminada; mientras no la hay, se calcula como si su sitio reservado fuera ella.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from pydantic import Field

from partsmith.errors import ProjectError
from partsmith.inspection import estimate_filament
from partsmith.mesh import Floats
from partsmith.models import Model, Part, Printer, Severity
from partsmith.project.assembly import Meshes
from partsmith.project.circuit import listed
from partsmith.project.coherence import coherent, known_components
from partsmith.project.collisions import joined, shape_mesh
from partsmith.project.extremes import Function, climb, starting_poses
from partsmith.project.kinematics import moved, placement, pose_text, start_angle, unit_axis
from partsmith.project.models import ActuatorSheet, Body, Issue, Joint, Project, Stage

#: De gramos por milímetro a N·mm.
_GRAVITY = 9.80665e-3
#: Lo que se toma como sostenible si la hoja solo da el par de bloqueo. Criterio propio (ADR 0017).
STALL_SHARE = 1 / 3
#: Lo que se pide de más sobre el peso quieto, para poder arrancar. Criterio propio (ADR 0017).
MARGIN = 1.25
#: Parte del par que no merece nombrar una articulación más al decir la postura.
_SAME = 0.01


class MotorLoad(Model):
    """Lo que el peso le pide a un motor en su peor postura. Los pares, en N·m."""

    joint: str
    motor: str
    #: Lo que cuelga de la articulación, con la carga si la lleva.
    hanging_g: float
    torque: float
    #: Lo que puede sostener: su par nominal o, si su hoja no lo da, un tercio del de bloqueo.
    holds: float | None
    #: `holds` viene de su hoja, no de esa regla.
    rated: bool
    stall: float | None
    angles: dict[str, float] = Field(default_factory=dict)


class Loads(Model):
    issues: tuple[Issue, ...] = ()
    motors: tuple[MotorLoad, ...] = ()
    #: Se sabe lo que pesa todo lo que se mueve y la fuerza de cada motor.
    counted: bool = False


@dataclass(frozen=True, slots=True)
class _Weight:
    """Los gramos de un cuerpo y su momento (gramos por posición), en su sistema."""

    grams: float
    moment: Floats

    def plus(self, grams: float, at: Floats) -> _Weight:
        return _Weight(self.grams + grams, self.moment + grams * at)


def motorised(project: Project) -> bool:
    return any(joint.actuator for joint in project.joints)


def check_loads(project: Project, meshes: Meshes, find: Callable[[str], Part | None]) -> Loads:
    if not coherent(project):
        raise ProjectError("the document contradicts itself: fix that before weighing it")
    if not motorised(project):
        return Loads()
    return _Scales(project, meshes, find).run()


class _Scales:
    def __init__(
        self, project: Project, meshes: Meshes, find: Callable[[str], Part | None]
    ) -> None:
        self._project = project
        self._up = unit_axis(project.up)
        self._below: dict[str, list[Joint]] = {body.id: [] for body in project.bodies}
        for joint in project.joints:
            self._below[joint.parent].append(joint)
        self._above = {joint.child: joint for joint in project.joints}
        self._sheets = {sheet.component: sheet for sheet in project.datasheets}
        self._units = {unit.id: unit for unit in project.units}
        #: Lo que se mueve y no se sabe lo que pesa.
        self._unknown: list[str] = []
        #: Cuerpos cuyo plástico se calcula por su sitio reservado.
        self._guessed: list[str] = []
        self._moving = {
            body.id for joint in project.joints if joint.actuator for body in self._under(joint)
        }
        self._weights = {body.id: self._weigh(body, meshes, find) for body in project.bodies}
        self._payload = max(
            (
                (goal.least or 0) * (1000 if goal.unit == "kg" else 1)
                for goal in project.goals
                if goal.measure == "payload"
            ),
            default=0.0,
        )

    # --- lo que pesa cada cosa ---

    def _under(self, joint: Joint) -> list[Body]:
        """Los cuerpos que mueve una articulación."""
        names, bodies = [joint.child], {body.id: body for body in self._project.bodies}
        for name in names:
            names.extend(below.child for below in self._below[name])
        return [bodies[name] for name in names]

    def _weigh(self, body: Body, meshes: Meshes, find: Callable[[str], Part | None]) -> _Weight:
        weight = _Weight(0.0, np.zeros(3))
        moves = body.id in self._moving
        if body.part is not None:
            part, mesh = find(body.part), meshes(body.part)
            if part is not None and mesh is not None:
                pose = placement(body.part_at, body.part_rotate)
                weight = weight.plus(part.report.filament_g, moved(mesh.centroid, pose))
            elif moves:
                self._unknown.append(body.id)
        elif body.space:
            room = joined([shape_mesh(shape.as_solid(), 0.0) for shape in body.space])
            weight = weight.plus(estimate_filament(room, Printer()), room.centroid)
            if moves:
                self._guessed.append(body.id)
        components = known_components(self._project)
        for place in body.holds:
            name = self._units[place.unit].component
            if name not in self._sheets:
                if moves:
                    self._unknown.append(place.unit)
                continue
            mass = self._sheets[name].mass_g
            solids = joined([shape_mesh(solid, 0.0) for solid in components[name].solids])
            at = moved(solids.centroid, placement(place.at, place.rotate))
            weight = weight.plus(mass.value + mass.spread, at)
        return weight

    # --- el par ---

    def _hanging(self, body: str, loaded: bool) -> float:
        grams = self._weights[body].grams + (self._payload if self._carries(body, loaded) else 0)
        return grams + sum(self._hanging(joint.child, loaded) for joint in self._below[body])

    def _carries(self, body: str, loaded: bool) -> bool:
        tip = self._project.tip
        return loaded and tip is not None and tip.body == body

    def _moment(self, body: str, turns: Mapping[str, Floats], loaded: bool) -> Floats:
        """Gramos por posición de un cuerpo y lo que cuelga de él, en su sistema, por postura."""
        total = self._weights[body].moment
        if self._carries(body, loaded) and self._project.tip is not None:
            total = total + self._payload * np.asarray(self._project.tip.at)
        rows = np.asarray(total)[None, :]
        for joint in self._below[body]:
            inner = _turned(joint, self._moment(joint.child, turns, loaded), turns)
            rows = rows + inner + self._hanging(joint.child, loaded) * np.asarray(joint.at)
        return rows

    def _worst(self, joint: Joint) -> tuple[float, dict[str, float]]:
        """El mayor par, en N·m, y la postura. Exacto con una articulación; con más, se busca."""
        above = []
        body = joint.parent
        while body in self._above:
            above.append(self._above[body])
            body = self._above[body].parent
        moving = [*reversed(above), joint]
        for name in [one.id for one in self._under(joint)]:
            moving += self._below[name]
        turning = [one for one in moving if one.kind == "revolute"]
        axis = unit_axis(joint.axis)

        def torque(angles: Floats, sign: int, loaded: bool) -> Floats:
            turns = {one.id: angles[:, column] for column, one in enumerate(turning)}
            up = self._up[None, :]
            for one in reversed(above):
                up = _turned(one, up, turns, back=True)
            weight = _turned(joint, self._moment(joint.child, turns, loaded), turns)
            pull = np.einsum("ij,j->i", np.cross(weight, -up), axis)
            return np.broadcast_to(sign * _GRAVITY * pull, (len(angles),))

        def pulled(loaded: bool, sign: int) -> Function:
            return lambda angles: torque(angles, sign, loaded)

        # Un peso al otro lado del eje equilibra: a veces cuesta más sin la carga que con ella.
        cases = itertools.product((True, False) if self._payload else (False,), (1, -1))
        starts = starting_poses(turning)
        found = [
            (value, *climb(value, starts, turning)) for value in itertools.starmap(pulled, cases)
        ]
        most = max(float(best.max()) for _, best, _ in found)
        enough = most * (1 - _SAME)
        poses = [
            _simplest(value, angles[best >= enough], turning, enough)
            for value, best, angles in found
            if best.max() >= enough
        ]
        # A igualdad de par, la postura que menos mueve.
        pose = min(poses, key=lambda one: float(np.abs(one - starts[0]).sum()))
        named = {one.id: round(float(v), 3) for one, v in zip(turning, pose, strict=True)}
        return most / 1000, named

    # --- contar ---

    def run(self) -> Loads:
        motors: list[MotorLoad] = []
        issues: list[Issue] = []
        unrated = False
        for joint in self._project.joints:
            if joint.actuator is None:
                continue
            sheet = self._sheets.get(self._units[joint.actuator].component)
            actuator = sheet.actuator if sheet else None
            load = self._load(joint, joint.actuator, actuator)
            motors.append(load)
            unrated |= load.holds is None
            issues += self._judged(load)
        issues += self._not_known()
        return Loads(
            issues=tuple(issues),
            motors=tuple(motors),
            counted=not unrated and not self._unknown,
        )

    def _load(self, joint: Joint, motor: str, sheet: ActuatorSheet | None) -> MotorLoad:
        torque, angles = self._worst(joint)
        stall = holds = None
        if sheet is not None:
            stall = sheet.stall_torque.value - sheet.stall_torque.spread
            holds = stall * STALL_SHARE
            if sheet.rated_torque is not None:
                holds = sheet.rated_torque.value - sheet.rated_torque.spread
        return MotorLoad(
            joint=joint.id,
            motor=motor,
            hanging_g=round(self._hanging(joint.child, loaded=True), 1),
            torque=round(torque, 4),
            holds=None if holds is None else round(holds, 4),
            rated=sheet is not None and sheet.rated_torque is not None,
            stall=None if stall is None else round(stall, 4),
            angles=angles,
        )

    def _judged(self, load: MotorLoad) -> Iterator[Issue]:
        asks = f"the weight asks {load.motor} for {load.torque:.2g} N·m{self._where(load)}"
        advice = (
            f"Make what {load.joint} moves lighter or shorter, narrow its travel, or use a "
            "stronger motor"
        )
        about = (load.joint, load.motor)
        if load.holds is None or load.stall is None:
            yield _issue(
                Severity.WARNING,
                f"{asks}, and how strong it is is not in its datasheet, so it is not checked",
                *about,
                angles=load.angles,
            )
        elif load.torque > load.stall:
            yield _issue(
                Severity.ERROR,
                f"{asks}, and it stalls at {load.stall:.2g}: it cannot lift it. {advice}",
                *about,
                angles=load.angles,
            )
        elif load.torque > load.holds and load.rated:
            yield _issue(
                Severity.ERROR,
                f"{asks}, and it can only keep up {load.holds:.2g}: held there, it overheats. "
                f"{advice}",
                *about,
                angles=load.angles,
            )
        elif load.torque > load.holds:
            yield _issue(
                Severity.WARNING,
                f"{asks}. Its datasheet only says that it stalls at {load.stall:.2g}, and more "
                f"than a third of that is not safe to keep up. {advice}",
                *about,
                angles=load.angles,
            )
        elif load.torque * MARGIN > load.holds:
            yield _issue(
                Severity.WARNING,
                f"{asks} and it can keep up {load.holds:.2g}: that leaves little to start moving. "
                f"{advice}",
                *about,
                angles=load.angles,
            )

    def _where(self, load: MotorLoad) -> str:
        """La postura, sin las articulaciones que están como al empezar."""
        starts = {joint.id: start_angle(joint) for joint in self._project.joints}
        away = {name: at for name, at in load.angles.items() if abs(at - starts[name]) > 0.5}
        return f" with {pose_text(away)}" if away else ""

    def _not_known(self) -> Iterator[Issue]:
        if self._unknown:
            yield _issue(
                Severity.WARNING,
                "how much these weigh is not known, so the motors carry more than is counted: "
                f"{listed(self._unknown)}",
                *self._unknown,
            )
        if self._guessed:
            yield _issue(
                Severity.NOTE,
                f"the plastic of {listed(self._guessed)} is weighed as if the room kept for it "
                "were the part, until there is one",
                *self._guessed,
            )
        x, y, z = self._project.up
        yield _issue(
            Severity.NOTE,
            f"for the motors only weight is counted, standing still with ({x:g}, {y:g}, {z:g}) "
            "up: not speed, friction, pushes, screws or cables",
        )


def _simplest(value: Function, poses: Floats, joints: Sequence[Joint], enough: float) -> Floats:
    """De unas posturas, la que menos mueve, con lo que no cuenta donde empieza."""
    starts = np.array([start_angle(joint) for joint in joints])
    for column, start in enumerate(starts):
        tried = poses.copy()
        tried[:, column] = start
        poses = np.where((value(tried) >= enough)[:, None], tried, poses)
    return np.asarray(poses[np.argmin(np.abs(poses - starts).sum(axis=1))])


def _turned(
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


def _issue(
    severity: Severity, message: str, *about: str, angles: Mapping[str, float] | None = None
) -> Issue:
    return Issue(
        stage=Stage.LOADS,
        severity=severity,
        message=message,
        about=tuple(dict.fromkeys(about)),
        angles=dict(angles or {}),
    )
