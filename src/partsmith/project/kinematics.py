"""Dónde queda cada cuerpo según los ángulos de las articulaciones.

Supone un proyecto que ya pasó la coherencia: los cuerpos forman un solo árbol.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np

from partsmith.mesh import Floats
from partsmith.project.models import Joint, Project

#: Grados de cada articulación. La que falta está en su posición de partida.
Angles = Mapping[str, float]


def placement(at: Sequence[float], rotate: Sequence[float] = (0.0, 0.0, 0.0)) -> Floats:
    """Matriz 4 × 4 con el convenio de `FitSpec`: giros en X, Y y Z sobre ejes fijos, y traslado."""
    pose = np.eye(4)
    for axis, degrees in zip(np.eye(3), rotate, strict=True):
        pose[:3, :3] = turn(axis, degrees) @ pose[:3, :3]
    pose[:3, 3] = at
    return pose


def turn(axis: Floats, degrees: float) -> Floats:
    """Giro alrededor de un eje de longitud uno (fórmula de Rodrigues)."""
    x, y, z = (float(value) for value in axis)
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    k = 1 - c
    return np.array(
        [
            [c + x * x * k, x * y * k - z * s, x * z * k + y * s],
            [y * x * k + z * s, c + y * y * k, y * z * k - x * s],
            [z * x * k - y * s, z * y * k + x * s, c + z * z * k],
        ]
    )


def moved(points: Floats, pose: Floats) -> Floats:
    return np.asarray(points @ pose[:3, :3].T + pose[:3, 3])


def unit_axis(axis: Sequence[float]) -> Floats:
    vector = np.asarray(axis, dtype=np.float64)
    return np.asarray(vector / np.linalg.norm(vector))


def start_angle(joint: Joint) -> float:
    """La posición de partida: 0°, o el extremo más cercano si el 0 no está en el recorrido."""
    return min(max(0.0, joint.low), joint.high)


def pose_text(angles: Angles) -> str:
    return ", ".join(f"{name} at {angle:.0f}°" for name, angle in angles.items())


class Skeleton:
    def __init__(self, project: Project) -> None:
        self.joints = {joint.id: joint for joint in project.joints}
        self._above = {joint.child: joint for joint in project.joints}
        self._axes = {
            joint.id: unit_axis(joint.axis) for joint in project.joints if joint.kind == "revolute"
        }

    def chain(self, body: str) -> tuple[Joint, ...]:
        """Las articulaciones de la base al cuerpo, en orden."""
        joints: list[Joint] = []
        while body in self._above:
            joints.append(self._above[body])
            body = self._above[body].parent
        return tuple(reversed(joints))

    def between(self, first: str, second: str) -> tuple[tuple[Joint, ...], tuple[Joint, ...]]:
        """Lo que separa a dos cuerpos: del último cuerpo del que cuelgan ambos, a cada uno."""
        one, other = self.chain(first), self.chain(second)
        shared = 0
        while shared < min(len(one), len(other)) and one[shared].id == other[shared].id:
            shared += 1
        return one[shared:], other[shared:]

    def pose(self, joints: Sequence[Joint], angles: Angles) -> Floats:
        """El sistema en que acaba la cadena, visto desde el cuerpo donde empieza."""
        rotation, origin = np.eye(3), np.zeros(3)
        for joint in joints:
            origin = origin + rotation @ np.asarray(joint.at)
            if joint.kind == "revolute":
                degrees = angles.get(joint.id, start_angle(joint))
                rotation = rotation @ turn(self._axes[joint.id], degrees)
        pose = np.eye(4)
        pose[:3, :3], pose[:3, 3] = rotation, origin
        return pose

    def body_pose(self, body: str, angles: Angles) -> Floats:
        return self.pose(self.chain(body), angles)

    def distance_to_axis(self, joint: str, body: str, point: Sequence[float], at: Angles) -> float:
        """Lo que separa un punto de un cuerpo del eje de una articulación que lo mueve."""
        joints = self.chain(body)
        below = joints[[one.id for one in joints].index(joint) + 1 :]
        seen = moved(np.asarray(point, dtype=np.float64), self.pose(below, at))
        return float(np.linalg.norm(np.cross(seen, self._axes[joint])))
