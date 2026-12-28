"""Malla de triángulos del sólido: soldada, exportable a STL y con lo justo para medirla."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import Any

import numpy as np
import numpy.typing as npt

Floats = npt.NDArray[np.float64]
Ints = npt.NDArray[np.int64]

LINEAR_TOLERANCE = 0.05
ANGULAR_TOLERANCE = 0.2
# Por encima, una pieza llena de detalles curvos se tesela más gruesa antes que tardar minutos.
MAX_TRIANGLES = 150_000


@dataclass(frozen=True)
class Mesh:
    vertices: Floats
    triangles: Ints

    @cached_property
    def corners(self) -> Floats:
        """(n, 3, 3): los tres vértices de cada triángulo."""
        result: Floats = self.vertices[self.triangles]
        return result

    @cached_property
    def _cross(self) -> Floats:
        a, b, c = self.corners[:, 0], self.corners[:, 1], self.corners[:, 2]
        return np.asarray(np.cross(b - a, c - a), dtype=np.float64)

    @cached_property
    def areas(self) -> Floats:
        return np.asarray(np.linalg.norm(self._cross, axis=1) / 2, dtype=np.float64)

    @cached_property
    def normals(self) -> Floats:
        return np.asarray(self._cross / (2 * self.areas)[:, None], dtype=np.float64)

    @property
    def area(self) -> float:
        return float(self.areas.sum())

    @cached_property
    def volume(self) -> float:
        a, b, c = self.corners[:, 0], self.corners[:, 1], self.corners[:, 2]
        return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)

    @cached_property
    def centroid(self) -> Floats:
        """Centro de masas del sólido macizo."""
        a, b, c = self.corners[:, 0], self.corners[:, 1], self.corners[:, 2]
        weights = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6
        return np.asarray(((a + b + c) / 4 * weights[:, None]).sum(axis=0) / weights.sum())

    @cached_property
    def edges(self) -> tuple[Ints, Ints]:
        """Aristas compartidas por dos triángulos: (vértices, triángulos), cada una (m, 2)."""
        tri = self.triangles
        directed = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
        owner = np.tile(np.arange(len(tri)), 3)
        undirected = np.sort(directed, axis=1)
        order = np.lexsort((undirected[:, 1], undirected[:, 0]))
        undirected, owner = undirected[order], owner[order]
        same = np.flatnonzero((undirected[1:] == undirected[:-1]).all(axis=1))
        return undirected[same], np.stack([owner[same], owner[same + 1]], axis=1)

    @cached_property
    def watertight(self) -> bool:
        tri = self.triangles
        directed = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
        _, counts = np.unique(np.sort(directed, axis=1), axis=0, return_counts=True)
        return len(tri) > 0 and bool((counts % 2 == 0).all())

    def to_stl(self) -> bytes:
        data = np.zeros(len(self.triangles), dtype=_STL)
        data["normal"], data["corners"] = self.normals, self.corners
        header = b"partsmith, units: mm".ljust(80, b" ")
        return header + np.uint32(len(data)).tobytes() + data.tobytes()


_STL = np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("attribute", "<u2")])


def from_stl(data: bytes) -> Mesh:
    """Lee un STL binario, el que escribe `Mesh.to_stl`."""
    count = int.from_bytes(data[80:84], "little")
    if len(data) != 84 + count * _STL.itemsize:
        raise ValueError("the STL file is cut or is not binary")
    corners = np.frombuffer(data, dtype=_STL, offset=84)["corners"].astype(np.float64)
    if not np.isfinite(corners).all():
        raise ValueError("the STL file has vertices that are not numbers")
    return weld(corners.reshape(-1, 3), np.arange(3 * count, dtype=np.int64).reshape(-1, 3))


def bounds(shape: Any) -> tuple[Floats, Floats]:
    """La caja exacta del sólido. La normal de CadQuery crece unas centésimas al teselarlo."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, False)
    if box.IsVoid():
        return np.zeros(3), np.zeros(3)
    low, high = box.CornerMin(), box.CornerMax()
    return np.array([low.X(), low.Y(), low.Z()]), np.array([high.X(), high.Y(), high.Z()])


def tessellate(shape: Any) -> Mesh:
    """Tesela un sólido de CadQuery, soldando los vértices que comparten sus caras."""
    linear, angular = LINEAR_TOLERANCE, ANGULAR_TOLERANCE
    for _ in range(4):
        points, triangles = shape.tessellate(linear, angular)
        if len(triangles) <= MAX_TRIANGLES:
            break
        shape.clean()
        linear, angular = linear * 2.5, angular * 1.6
    vertices = np.array([(p.x, p.y, p.z) for p in points], dtype=np.float64).reshape(-1, 3)
    return weld(vertices, np.array(triangles, dtype=np.int64).reshape(-1, 3))


def weld(vertices: Floats, triangles: Ints) -> Mesh:
    """Une los vértices que coinciden y quita los triángulos que se quedan sin área."""
    if len(triangles) == 0:
        return Mesh(vertices, triangles)
    keys = np.round(vertices, 5)
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    tri = inverse.reshape(-1)[triangles]
    distinct = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 2] != tri[:, 0])
    mesh = Mesh(vertices[first], tri[distinct])
    # Un triángulo con área nula no tiene normal; quitarlo no abre un hueco que se note.
    solid = mesh.areas > 1e-9
    return mesh if solid.all() else Mesh(mesh.vertices, mesh.triangles[solid])
