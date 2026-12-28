"""Si dos cuerpos se tocan, en una postura y en todo el recorrido que los separa.

Todo se mide como malla de triángulos con FCL, encogida `CONTACT_MM`: un plato atornillado a su
servo se apoya en él y eso no es un choque. A cambio, no se ve un solape de menos del doble.
"""

from __future__ import annotations

import heapq
import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import fcl
import numpy as np

from partsmith.catalog import Box, Cylinder
from partsmith.mesh import Floats, Ints, Mesh
from partsmith.project.kinematics import Skeleton, moved, start_angle
from partsmith.project.models import Joint

CONTACT_MM = 0.1
#: Lo que separa dos posiciones vecinas de una articulación al recorrerla.
STEP_DEGREES = 1.0
#: Posturas que se miran como mucho para dos cuerpos separados por varias articulaciones.
MAX_POSES = 20_000

_SIDES = 48
_BOX_TRIANGLES: Ints = np.array(
    [
        *((0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1)),
        *((2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)),
    ],
    dtype=np.int64,
)


def shape_mesh(shape: Box | Cylinder, shrink: float = CONTACT_MM) -> Mesh:
    """La malla de una caja o un cilindro, con cada cara metida `shrink` mm hacia dentro."""

    def inner(size: float) -> float:
        return max(size - 2 * shrink, 0.01)

    if isinstance(shape, Box):
        corners = np.array(list(itertools.product((-0.5, 0.5), (-0.5, 0.5), (0.0, 1.0))))
        size = (inner(shape.dx), inner(shape.dy), inner(shape.dz))
        return Mesh(corners * size + (shape.x, shape.y, shape.z + shrink), _BOX_TRIANGLES)
    turns = np.arange(_SIDES) * 2 * math.pi / _SIDES
    ring = np.stack([np.cos(turns), np.sin(turns)], axis=1) * inner(shape.diameter) / 2
    low, high = np.zeros((_SIDES, 1)), np.full((_SIDES, 1), inner(shape.height))
    vertices = np.concatenate(
        [np.hstack([ring, low]), np.hstack([ring, high]), [[0, 0, 0], [0, 0, high[0, 0]]]]
    )
    here = np.arange(_SIDES)
    after = (here + 1) % _SIDES
    bottom, top = np.full(_SIDES, 2 * _SIDES), np.full(_SIDES, 2 * _SIDES + 1)
    triangles = np.concatenate(
        [
            np.stack([here, after, after + _SIDES], axis=1),
            np.stack([here, after + _SIDES, here + _SIDES], axis=1),
            np.stack([bottom, after, here], axis=1),
            np.stack([top, here + _SIDES, after + _SIDES], axis=1),
        ]
    )
    return Mesh(vertices + (shape.x, shape.y, shape.z + shrink), triangles)


def shrunk(mesh: Mesh, by: float = CONTACT_MM) -> Mesh:
    """Una malla cualquiera con sus caras metidas `by` mm.

    Cada vértice va al punto que se aleja `by` de todas sus caras. En un filo muy agudo ese punto
    cae lejísimos: ahí se recorta.
    """
    normals = np.repeat(mesh.normals, 3, axis=0)
    owners = mesh.triangles.reshape(-1)
    spread = np.zeros((len(mesh.vertices), 3, 3))
    total = np.zeros((len(mesh.vertices), 3))
    np.add.at(spread, owners, normals[:, :, None] * normals[:, None, :])
    np.add.at(total, owners, normals)
    inward = -by * np.einsum(
        "nij,nj->ni", np.linalg.pinv(spread, rcond=1e-3, hermitian=True), total
    )
    length = np.linalg.norm(inward, axis=1, keepdims=True)
    inward *= np.minimum(1.0, 3 * by / np.maximum(length, 1e-12))
    return Mesh(mesh.vertices + inward, mesh.triangles)


def placed(mesh: Mesh, pose: Floats) -> Mesh:
    return Mesh(moved(mesh.vertices, pose), mesh.triangles)


def joined(meshes: Sequence[Mesh]) -> Mesh:
    """Varias mallas en una, sin fundir sus volúmenes."""
    offsets = np.cumsum([0, *(len(mesh.vertices) for mesh in meshes[:-1])])
    return Mesh(
        np.concatenate([mesh.vertices for mesh in meshes]),
        np.concatenate([m.triangles + o for m, o in zip(meshes, offsets, strict=True)]),
    )


class Volume:
    """Una malla lista para medir distancias. `radius` es lo más lejos que llega de su origen."""

    def __init__(self, mesh: Mesh) -> None:
        self.mesh = mesh
        self.radius = float(np.linalg.norm(mesh.vertices, axis=1).max())
        model = fcl.BVHModel()
        model.beginModel(len(mesh.vertices), len(mesh.triangles))
        model.addSubModel(mesh.vertices, mesh.triangles)
        model.endModel()
        self._object = fcl.CollisionObject(model, fcl.Transform())

    def gap(self, other: Volume, pose: Floats, other_pose: Floats) -> float:
        """Milímetros entre las dos superficies; 0 si se cortan."""
        self._object.setTransform(fcl.Transform(pose[:3, :3], pose[:3, 3]))
        other._object.setTransform(fcl.Transform(other_pose[:3, :3], other_pose[:3, 3]))
        return max(0.0, float(fcl.distance(self._object, other._object)))

    def overlaps(self, other: Volume, pose: Floats, other_pose: Floats) -> bool:
        """Como `gap`, pero ve también cuando uno está entero dentro del otro sin tocarlo."""
        if self.gap(other, pose, other_pose) <= 0:
            return True
        mine = moved(self.mesh.vertices[self.mesh.triangles[0, 0]], pose)
        theirs = moved(other.mesh.vertices[other.mesh.triangles[0, 0]], other_pose)
        return _inside(mine, placed(other.mesh, other_pose)) or _inside(
            theirs, placed(self.mesh, pose)
        )


def _inside(point: Floats, mesh: Mesh) -> bool:
    """Por el ángulo sólido con que se ve la malla: vale aunque la formen volúmenes solapados."""
    a, b, c = (mesh.corners[:, i] - point for i in range(3))
    la, lb, lc = (np.linalg.norm(side, axis=1) for side in (a, b, c))
    above = np.einsum("ij,ij->i", a, np.cross(b, c))
    dots = [np.einsum("ij,ij->i", p, q) for p, q in ((a, b), (b, c), (c, a))]
    below = la * lb * lc + dots[0] * lc + dots[1] * la + dots[2] * lb
    return float(np.arctan2(above, below).sum() / (2 * math.pi)) > 0.5


# --- recorridos ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sweep:
    """Una articulación recorrida entera: hasta dónde llega desde su partida sin tocar nada."""

    low: float
    high: float
    clear: bool


@dataclass(frozen=True, slots=True)
class Search:
    """Lo peor que se ha encontrado entre dos cuerpos.

    `hit`: se tocan en `angles`. Si no, `gap` es lo más cerca que se han visto cuando no se ha
    podido descartar que se toquen, y `None` cuando está descartado en todo el recorrido.
    Es infinito si no quedaban posturas ni para empezar.
    """

    hit: bool
    gap: float | None
    angles: Mapping[str, float]
    #: Cuántas posturas ha costado.
    poses: int


class Pair:
    """Dos cuerpos y las articulaciones que cambian la postura de uno respecto al otro."""

    def __init__(self, skeleton: Skeleton, first: tuple[str, Volume], second: tuple[str, Volume]):
        self._skeleton = skeleton
        self._volumes = first[1], second[1]
        self._paths = skeleton.between(first[0], second[0])
        self.moving = tuple(
            joint for path in self._paths for joint in path if joint.kind == "revolute"
        )
        # Cuánto se puede mover un punto del cuerpo por cada radián de una articulación: como
        # mucho, la cadena estirada desde ella más lo que mide el cuerpo.
        self._levers = tuple(
            _lever(path, index, volume.radius)
            for path, volume in zip(self._paths, self._volumes, strict=True)
            for index, joint in enumerate(path)
            if joint.kind == "revolute"
        )

    def gap(self, angles: Mapping[str, float]) -> float:
        first, second = (self._skeleton.pose(path, angles) for path in self._paths)
        return self._volumes[0].gap(self._volumes[1], first, second)

    def overlaps(self, angles: Mapping[str, float]) -> bool:
        first, second = (self._skeleton.pose(path, angles) for path in self._paths)
        return self._volumes[0].overlaps(self._volumes[1], first, second)

    def sweep(self) -> Sweep:
        """Recorre la única articulación que los separa, grado a grado, desde su partida.

        Con más de una articulación, o con ninguna, no tiene sentido: para eso está `search`.
        """
        (joint,) = self.moving
        start = start_angle(joint)
        ends: list[float] = []
        for limit in (joint.low, joint.high):
            steps = max(1, math.ceil(abs(limit - start) / STEP_DEGREES))
            reached = start
            for angle in np.linspace(start, limit, steps + 1)[1:]:
                if self.gap({joint.id: float(angle)}) <= 0:
                    break
                reached = float(angle)
            else:
                reached = limit
            ends.append(reached)
        return Sweep(ends[0], ends[1], clear=ends == [joint.low, joint.high])

    def search(self, max_poses: int = MAX_POSES) -> Search:
        """Busca un choque en todas las combinaciones de ángulos, empezando por lo más cercano.

        No es un muestreo: si en el centro de un bloque de posturas los cuerpos están más lejos de
        lo que pueden moverse dentro de él, el bloque entero queda descartado. Si no, se parte.
        """
        order = itertools.count()
        middle = tuple((joint.low + joint.high) / 2 for joint in self.moving)
        half = tuple((joint.high - joint.low) / 2 for joint in self.moving)
        blocks = [(math.inf, next(order), middle, half)]
        unsure: list[tuple[float, tuple[float, ...]]] = []
        poses = 0
        while blocks and poses < max_poses:
            _, _, middle, half = heapq.heappop(blocks)
            index = self._widest(half)
            halves = _changed(half, index, half[index] / 2)
            for side in (-1, 1):
                centre = _changed(middle, index, middle[index] + side * halves[index])
                gap = self.gap(self._named(centre))
                poses += 1
                if gap <= 0:
                    return Search(True, 0.0, self._named(centre), poses)
                if gap > sum(self._travel(halves)):
                    continue
                if halves[self._widest(halves)] <= STEP_DEGREES / 2:
                    unsure.append((gap, centre))
                else:
                    heapq.heappush(blocks, (gap, next(order), centre, halves))
        unsure += [(gap, centre) for gap, _, centre, _ in blocks]
        if not unsure:
            return Search(False, None, {}, poses)
        gap, centre = min(unsure)
        return Search(False, gap, self._named(centre), poses)

    def _named(self, angles: tuple[float, ...]) -> dict[str, float]:
        return {joint.id: angle for joint, angle in zip(self.moving, angles, strict=True)}

    def _travel(self, half: tuple[float, ...]) -> list[float]:
        """Lo que puede moverse un punto, por cada articulación, del centro al borde del bloque."""
        return [r * math.radians(h) for r, h in zip(self._levers, half, strict=True)]

    def _widest(self, half: tuple[float, ...]) -> int:
        travel = self._travel(half)
        return max(range(len(travel)), key=travel.__getitem__)


def _changed(values: tuple[float, ...], index: int, value: float) -> tuple[float, ...]:
    return (*values[:index], value, *values[index + 1 :])


def _lever(path: Sequence[Joint], index: int, radius: float) -> float:
    return radius + sum(math.dist(joint.at, (0, 0, 0)) for joint in path[index + 1 :])
