"""Si lo que se apoya sin más en una mesa se cae solo, o con lo poco que está torcida o se toca.

Cada pareja de borde y postura da un número: lo que el centro de masas se pasa de ese borde. Con las
demás articulaciones quietas es una sinusoide del ángulo de cada una, también con la mesa inclinada,
así que la peor postura se busca como la del par de un motor (ADR 0019).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from pydantic import Field
from shapely import MultiPoint, Polygon, hausdorff_distance

from partsmith.mesh import Floats
from partsmith.models import Model, Severity
from partsmith.project.assembly import Meshes
from partsmith.project.circuit import listed
from partsmith.project.coherence import known_components, require_coherent
from partsmith.project.collisions import Volume, joined, placed, shape_mesh
from partsmith.project.extremes import Function, climb, simplest, starting_poses
from partsmith.project.kinematics import Skeleton, placement, pose_text, start_angle, unit_axis
from partsmith.project.models import Body, Issue, Joint, Project, Stage
from partsmith.project.weights import NOTHING, Find, Hanging, Weight, payload_of, weigh

#: Lo que se inclina un aparato de casa en su ensayo de estabilidad (IEC 60335-1, 20.1).
TILT = 10.0
#: Con menos que esto se cae solo: ninguna mesa está así de nivelada. Criterio propio (ADR 0019).
LEVEL = 1.0
#: A partir de aquí da igual cuánto más aguante.
_MOST_TILT = 60.0
#: Lo que puede quedar un punto por encima del más bajo y contar como apoyo.
_CONTACT_MM = 0.2
#: Dos cuerpos a menos distancia van sujetos uno al otro.
_TOUCH_MM = 0.5
#: Cada cuánto se gira lo que se mueve y toca la mesa, para ver si rueda o pisa en otro sitio.
_TURN_DEGREES = 15.0
#: Cuánto puede cambiar entonces su apoyo: los milímetros de altura y la parte de su tamaño.
_ROLLS_MM = 0.5
_ROLLS_SHARE = 0.1


class Standing(Model):
    """Cómo se tiene en pie algo que se apoya sin sujetar, en su peor postura."""

    #: Los cuerpos que tocan la mesa.
    rests_on: tuple[str, ...]
    weight_g: float
    #: Lo que se puede inclinar antes de volcar. `None` si son más de 60°.
    tilt_deg: float | None
    #: Lo que el peso queda por fuera del apoyo, si se cae solo.
    outside_mm: float = 0.0
    #: Pasa con la carga en la punta.
    loaded: bool = False
    angles: dict[str, float] = Field(default_factory=dict)


class Stability(Model):
    issues: tuple[Issue, ...] = ()
    standing: tuple[Standing, ...] = ()
    #: Hay algo que se apoya sin sujetar.
    free: bool = False
    #: Se ha podido mirar todo lo que se apoya sin sujetar.
    counted: bool = False


@dataclass(frozen=True, slots=True)
class _Ground:
    """Dónde se apoya algo, en el plano de la mesa."""

    height: float
    outline: Polygon
    bodies: tuple[str, ...]


def check_stability(project: Project, meshes: Meshes, find: Find) -> Stability:
    require_coherent(project, "seeing whether it tips over")
    return _Table(project, meshes, find).run()


class _Table:
    def __init__(self, project: Project, meshes: Meshes, find: Find) -> None:
        self._project = project
        self._skeleton = Skeleton(project)
        self._joints = {joint.child: joint for joint in project.joints}
        self._up = unit_axis(project.up)
        # Dos direcciones cualesquiera de la mesa.
        side = np.eye(3)[int(np.argmin(np.abs(self._up)))]
        east = np.cross(side, self._up)
        self._east = east / np.linalg.norm(east)
        self._north = np.cross(self._up, self._east)
        self._weights = weigh(project, meshes, find)
        self._payload = payload_of(project)
        self._volumes = self._shapes(meshes)

    def run(self) -> Stability:
        issues: list[Issue] = []
        standing: list[Standing] = []
        free, counted = False, True
        groups = self._groups()
        for group in groups:
            held = [body for body in self._project.bodies if body.id in group and body.anchored]
            if held:
                issues += (self._held(body) for body in held)
                continue
            free = True
            found = self._stands(group)
            if isinstance(found, Issue):
                issues.append(found)
                counted = False
                continue
            standing.append(found)
            issues += self._judged(found)
        if standing:
            issues += self._assumed(groups, standing)
        return Stability(
            issues=tuple(issues), standing=tuple(standing), free=free, counted=free and counted
        )

    # --- qué va junto ---

    def _shapes(self, meshes: Meshes) -> dict[str, Volume]:
        components = known_components(self._project)
        kinds = {unit.id: unit.component for unit in self._project.units}
        volumes = {}
        for body in self._project.bodies:
            solids = [shape_mesh(shape.as_solid(), 0.0) for shape in body.space]
            part = meshes(body.part) if body.part is not None else None
            if part is not None and len(part.triangles):
                solids.append(placed(part, placement(body.part_at, body.part_rotate)))
            for place in body.holds:
                pose = placement(place.at, place.rotate)
                solids += (
                    placed(shape_mesh(solid, 0.0), pose)
                    for solid in components[kinds[place.unit]].solids
                )
            if solids:
                volumes[body.id] = Volume(joined(solids))
        return volumes

    def _groups(self) -> list[tuple[str, ...]]:
        """Los cuerpos que se tienen en pie juntos.

        Una caja aparte, unida solo por su cable, se escribe con una articulación fija. Si contara
        como apoyo del resto, nada volcaría nunca.
        """
        group = {body.id: {body.id} for body in self._project.bodies}

        def join(first: str, second: str) -> None:
            if group[first] is not group[second]:
                group[first] |= group[second]
                for name in group[second]:
                    group[name] = group[first]

        for joint in self._project.joints:
            still = all(one.kind == "fixed" for one in self._skeleton.chain(joint.child))
            if not still or joint.child not in self._volumes or joint.parent not in self._volumes:
                join(joint.parent, joint.child)
        poses = {name: self._skeleton.body_pose(name, {}) for name in self._volumes}
        for first, second in itertools.combinations(self._volumes, 2):
            if group[first] is not group[second]:
                one, other = self._volumes[first], self._volumes[second]
                if one.gap(other, poses[first], poses[second]) <= _TOUCH_MM:
                    join(first, second)
        # Lo que aún queda en alto encima de otra cosa se sujeta en ella con algo sin escribir. Se
        # mira por grupos: un brazo que pasa por encima de una caja ya tiene su propio pie.
        points = {name: self._points(name, {}) for name in self._volumes}

        def seen(name: str) -> Floats:
            return np.concatenate([points[one] for one in group[name] if one in points])

        for first, second in itertools.permutations(self._volumes, 2):
            if group[first] is group[second]:
                continue
            high, low = seen(first), seen(second)
            if high[:, 2].min() > low[:, 2].min() + _TOUCH_MM:
                shadows = [MultiPoint(at[:, :2]).convex_hull for at in (high, low)]
                if shadows[0].intersects(shadows[1]):
                    join(first, second)
        # En el orden del documento, que es el que conoce quien lo lee.
        order = [body.id for body in self._project.bodies]
        distinct = {id(group[name]): group[name] for name in order}
        return [tuple(sorted(names, key=order.index)) for names in distinct.values()]

    def _points(self, body: str, angles: Mapping[str, float]) -> Floats:
        """Los vértices de un cuerpo: dos medidas sobre la mesa y la altura."""
        mesh = placed(self._volumes[body].mesh, self._skeleton.body_pose(body, angles))
        return np.asarray(mesh.vertices @ np.stack([self._east, self._north, self._up], axis=1))

    # --- dónde se apoya ---

    def _stands(self, group: Sequence[str]) -> Standing | Issue:
        """Cómo se tiene en pie, o por qué no se puede saber."""
        unknown = [name for body in group for name in self._weights[body].unknown]
        shaped = [name for name in group if name in self._volumes]
        if unknown or not shaped:
            return _issue(
                Severity.NOTE,
                "whether it tips over is not checked until it is known how much these weigh: "
                f"{listed(unknown or group)}",
                *(unknown or group),
            )
        ground = self._ground(shaped, {})
        steps = [name for name in ground.bodies if self._steps(name, shaped, ground)]
        if steps:
            return _issue(
                Severity.WARNING,
                f"it stands on {listed(steps)}, which a joint moves, so whether it tips over is "
                "not checked. If that is a base, make it the first body of the tree",
                *steps,
            )
        return self._worst(group, ground)

    def _ground(self, group: Sequence[str], angles: Mapping[str, float]) -> _Ground:
        points = {name: self._points(name, angles) for name in group}
        # Lo que se mueve solo cuenta como apoyo si sin ello no se toca la mesa: puede levantarse.
        still = [
            name
            for name in group
            if all(joint.kind == "fixed" for joint in self._skeleton.chain(name))
        ]
        lowest = min(float(at[:, 2].min()) for at in points.values())
        if still and min(float(points[name][:, 2].min()) for name in still) <= lowest + _CONTACT_MM:
            points = {name: points[name] for name in still}
            lowest = min(float(at[:, 2].min()) for at in points.values())
        touching = {name: at[at[:, 2] <= lowest + _CONTACT_MM] for name, at in points.items()}
        touching = {name: at for name, at in touching.items() if len(at)}
        outline = MultiPoint(np.concatenate(list(touching.values()))[:, :2]).convex_hull
        if not isinstance(outline, Polygon):
            # Un canto o una punta: casi nada, pero con bordes de los que pasarse.
            outline = outline.buffer(0.01, cap_style="square", join_style="mitre")
        return _Ground(lowest, outline, tuple(touching))

    def _steps(self, body: str, group: Sequence[str], ground: _Ground) -> bool:
        """Al moverse deja de apoyarse donde estaba: es una pata, y no una rueda."""
        size = math.dist(ground.outline.bounds[:2], ground.outline.bounds[2:])
        for joint in self._skeleton.chain(body):
            if joint.kind != "revolute":
                continue
            turns = max(2, math.ceil((joint.high - joint.low) / _TURN_DEGREES) + 1)
            for angle in np.linspace(joint.low, joint.high, turns):
                there = self._ground(group, {joint.id: float(angle)})
                if (
                    abs(there.height - ground.height) > _ROLLS_MM
                    or hausdorff_distance(there.outline, ground.outline) > _ROLLS_SHARE * size
                ):
                    return True
        return False

    # --- la peor postura ---

    def _worst(self, group: Sequence[str], ground: _Ground) -> Standing:
        root = next(body.id for body in self._project.bodies if body.id not in self._joints)
        weights: dict[str, Weight] = {
            body.id: self._weights[body.id] if body.id in group else NOTHING
            for body in self._project.bodies
        }
        tip = self._project.tip
        payload = self._payload if tip is not None and tip.body in group else 0.0
        hanging = Hanging(self._project, weights, payload)
        turning = [joint for joint in self._project.joints if joint.kind == "revolute"]
        turning = [joint for joint in turning if joint.child in group]
        # Lo de otros grupos aquí no pesa: da igual cómo esté girado.
        others = [joint.id for joint in self._project.joints if joint not in turning]
        outward, edge = self._edges(ground)
        starts = starting_poses(turning)
        rows = np.tile(starts, (len(edge), 1))
        normals, edges = np.repeat(outward, len(starts), axis=0), np.repeat(edge, len(starts))

        def centre(angles: Floats, loaded: bool) -> Floats:
            turns = {joint.id: angles[:, column] for column, joint in enumerate(turning)}
            turns |= {name: np.zeros(len(angles)) for name in others}
            moment = hanging.moment(root, turns, loaded) / hanging.grams(root, loaded)
            return np.broadcast_to(moment, (len(angles), 3))

        def past(normal: Floats, limit: Floats, slope: float, loaded: bool) -> Function:
            """Lo que el peso se pasa de un borde con la mesa inclinada hacia él."""

            def value(angles: Floats) -> Floats:
                at = centre(angles, loaded)
                out = np.einsum("ij,ij->i", at, np.broadcast_to(normal, at.shape)) - limit
                return np.asarray(out + slope * (at @ self._up - ground.height))

            return value

        def furthest(slope: float) -> tuple[float, bool, int, Floats]:
            """Lo más que se pasa, si es con la carga, de qué borde y en qué postura."""
            found = []
            for loaded in (False, True) if payload else (False,):
                best, angles = climb(past(normals, edges, slope, loaded), rows, turning)
                index = int(np.argmax(best))
                found.append((float(best[index]), loaded, index, angles[index : index + 1]))
            return max(found, key=lambda one: one[0])

        def standing(
            slope: float, worst: tuple[float, bool, int, Floats], tilt: float | None
        ) -> Standing:
            most, loaded, index, pose = worst
            value = past(normals[index : index + 1], edges[index : index + 1], slope, loaded)
            enough = most - max(0.01 * abs(most), 1e-6)
            chosen = simplest(value, pose, turning, enough)
            return Standing(
                rests_on=ground.bodies,
                weight_g=round(hanging.grams(root, loaded), 1),
                tilt_deg=None if tilt is None else round(tilt, 1),
                outside_mm=round(max(most, 0.0), 1) if slope == 0 else 0.0,
                loaded=loaded,
                angles={
                    joint.id: round(float(angle), 3)
                    for joint, angle in zip(turning, chosen, strict=True)
                },
            )

        level = furthest(0.0)
        if level[0] > 0:
            return standing(0.0, level, 0.0)
        # Con la inclinación que tumba una postura se busca otra que caiga antes, hasta que no la
        # hay. Cada vuelta baja, y bastan unas pocas (es el método de Dinkelbach para cocientes).
        slope, worst = math.tan(math.radians(_MOST_TILT)), None
        while (tried := furthest(slope))[0] > 1e-6:
            worst = tried
            _, loaded, index, pose = worst
            at = centre(pose, loaded)[0]
            room = float(edges[index] - normals[index] @ at)
            slope = max(room, 0.0) / float(at @ self._up - ground.height)
            if slope == 0:
                break
        if worst is None:
            return standing(slope, tried, None)
        return standing(slope, worst, math.degrees(math.atan(slope)))

    def _edges(self, ground: _Ground) -> tuple[Floats, Floats]:
        """Cada borde del apoyo: hacia dónde queda fuera y a qué distancia del origen."""
        corners = np.asarray(ground.outline.normalize().exterior.coords)
        along = np.diff(corners, axis=0)
        # `normalize` deja el contorno en el sentido del reloj: lo de fuera queda a la izquierda.
        flat = np.stack([-along[:, 1], along[:, 0]], axis=1)
        flat /= np.linalg.norm(along, axis=1, keepdims=True)
        outward = flat[:, :1] * self._east + flat[:, 1:] * self._north
        return np.asarray(outward), np.asarray(np.einsum("ij,ij->i", flat, corners[:-1]))

    # --- contarlo ---

    def _held(self, body: Body) -> Issue:
        return _issue(
            Severity.NOTE,
            f"{body.id} does not stand by itself, it is held by this: {body.anchored}. Whether "
            "that is strong enough is not checked",
            body.id,
        )

    def _judged(self, one: Standing) -> Iterator[Issue]:
        if one.tilt_deg is None or one.tilt_deg >= TILT:
            return
        when = self._when(one)
        base = listed(one.rests_on)
        advice = (
            f"Make {base} wider or heavier on that side, bring the weight in or, if "
            "something holds it down, say what (anchored)"
        )
        if one.outside_mm > 0:
            severity = Severity.ERROR
            said = f"it tips over by itself{when}: its weight falls {_short(one.outside_mm)} mm "
            said += f"outside what {base} stands on"
        elif one.tilt_deg < LEVEL:
            severity = Severity.ERROR
            said = f"it is about to tip over by itself{when}: no table is that level"
        else:
            severity = Severity.WARNING
            said = f"it tips over if it leans {one.tilt_deg:.2g}°{when}. Household appliances are "
            said += f"tested at {TILT:g}°"
        yield _issue(severity, f"{said}. {advice}", *one.rests_on, angles=one.angles)

    def _when(self, one: Standing) -> str:
        joints: dict[str, Joint] = {joint.id: joint for joint in self._project.joints}
        away = {
            name: angle
            for name, angle in one.angles.items()
            if abs(angle - start_angle(joints[name])) > 0.5
        }
        load = f" carrying {self._payload:g} g" if one.loaded else ""
        return load + (f" with {pose_text(away)}" if away else "")

    def _assumed(
        self, groups: Sequence[Sequence[str]], standing: Sequence[Standing]
    ) -> Iterator[Issue]:
        if len(groups) > 1:
            apart = "; ".join(listed(group) for group in groups)
            yield _issue(
                Severity.NOTE,
                f"these do not touch each other, so each one has to stand by itself: {apart}",
                *itertools.chain(*groups),
            )
        guessed = [body.id for body in self._project.bodies if self._weights[body.id].guessed]
        plastic = (
            f", with the plastic of {listed(guessed)} guessed from the room kept for it"
            if guessed
            else ""
        )
        bases = list(dict.fromkeys(name for one in standing for name in one.rests_on))
        yield _issue(
            Severity.NOTE,
            f"it is counted as standing on something flat, on the lowest points of {listed(bases)}"
            f"{plastic}: not pushes, fast moves, nor what its cables weigh or pull",
            *bases,
        )


def _short(value: float) -> str:
    return f"{value:.0f}" if value >= 10 else f"{value:.1f}"


def _issue(
    severity: Severity, message: str, *about: str, angles: Mapping[str, float] | None = None
) -> Issue:
    return Issue(
        stage=Stage.STABILITY,
        severity=severity,
        message=message,
        about=tuple(dict.fromkeys(about)),
        angles=dict(angles or {}),
    )
