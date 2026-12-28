"""Voladizos: qué techos aguantan solos y cuáles piden soportes.

Mirar solo el ángulo de las caras da falsas alarmas: el techo de una ranura estrecha mira hacia
abajo y se imprime sin problema, tendiendo el plástico de lado a lado. Aquí se mira cada techo
contra lo que tiene justo debajo y se distingue el puente (apoya en los dos lados), el voladizo
(apoya en uno) y la cuesta.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import numpy as np

from partsmith.mesh import Floats, Mesh

# Lo que un techo puede asomar sin apoyo sin que se note: un par de líneas de plástico.
FREE_CANTILEVER = 1.5
# Una cuesta estrecha es el techo redondo de un agujero horizontal: se imprime bien.
FREE_SLOPE = 8.0


class OverhangKind(StrEnum):
    BRIDGE = "bridge"
    CANTILEVER = "cantilever"
    SLOPE = "slope"


@dataclass(frozen=True, slots=True)
class Overhang:
    kind: OverhangKind
    #: Milímetros de luz (puente), de vuelo (voladizo) o de ancho (cuesta).
    reach: float
    at: tuple[float, float, float]


def overhang_area(mesh: Mesh, down: Floats, max_angle: float) -> float:
    """Superficie que mira hacia abajo más de lo que aguanta, sin contar la que apoya."""
    heights = mesh.corners @ down
    resting = heights.min(axis=1) > heights.max() - 0.05
    steep = mesh.normals @ down > math.sin(math.radians(max_angle)) + 1e-3
    return float(mesh.areas[steep & ~resting].sum())


def find_overhangs(mesh: Mesh, max_angle: float) -> list[Overhang]:
    limit = -math.sin(math.radians(max_angle)) - 1e-3
    base = float(mesh.vertices[:, 2].min()) if len(mesh.vertices) else 0.0
    steep = (mesh.normals[:, 2] < limit) & (mesh.corners[:, :, 2].max(axis=1) > base + 0.05)
    result: list[Overhang] = []
    for group in _connected(mesh, np.flatnonzero(steep)):
        overhang = _classify(mesh, group)
        if overhang is not None:
            result.append(overhang)
    return result


def _connected(mesh: Mesh, chosen: Any) -> list[Any]:
    """Agrupa los triángulos elegidos que comparten arista."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    if len(chosen) == 0:
        return []
    place = np.full(len(mesh.triangles), -1)
    place[chosen] = np.arange(len(chosen))
    pairs = place[mesh.edges[1]]
    pairs = pairs[(pairs >= 0).all(axis=1)]
    graph = coo_matrix(
        (np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(chosen), len(chosen))
    )
    count, labels = connected_components(graph, directed=False)
    return [chosen[labels == label] for label in range(count)]


def _classify(mesh: Mesh, group: Any) -> Overhang | None:
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    corners = mesh.corners[group]
    low, high = float(corners[:, :, 2].min()), float(corners[:, :, 2].max())
    region = unary_union([Polygon(corner[:, :2]).buffer(0.001) for corner in corners])
    if region.area < 1:
        return None
    if high - low > 0.05:
        width = min(_rectangle(region)[1])
        if width <= FREE_SLOPE:
            return None
        return Overhang(OverhangKind.SLOPE, width, _inside(region, (low + high) / 2))
    support = section(mesh, low - 0.05)
    loose = region.difference(support.buffer(0.02))
    if loose.area < 1:
        return None
    worst: Overhang | None = None
    pieces = getattr(loose, "geoms", [loose])
    for piece in pieces:
        if piece.area < 1:
            continue
        kind, reach = _span(piece, support.buffer(0.2))
        if kind is OverhangKind.CANTILEVER and reach <= FREE_CANTILEVER:
            continue
        if worst is None or (kind.value, reach) > (worst.kind.value, worst.reach):
            worst = Overhang(kind, reach, _inside(piece, low))
    return worst


def _inside(region: Any, height: float) -> tuple[float, float, float]:
    point = region.representative_point()
    return (float(point.x), float(point.y), height)


def _rectangle(region: Any) -> tuple[list[float], tuple[float, float]]:
    """El rectángulo girado más ajustado: las direcciones de sus lados y cuánto miden."""
    outline = region.minimum_rotated_rectangle
    ring = np.array(outline.exterior.coords)
    first, second = ring[1] - ring[0], ring[2] - ring[1]
    angles = [math.atan2(side[1], side[0]) for side in (first, second)]
    return angles, (float(np.linalg.norm(first)), float(np.linalg.norm(second)))


def _span(region: Any, support: Any) -> tuple[OverhangKind, float]:
    """Cómo se tendería mejor el techo: se prueba en varias direcciones y gana la que menos pide."""
    angles = [*_rectangle(region)[0], 0.0, math.pi / 4, math.pi / 2, 3 * math.pi / 4]
    options = [_span_along(region, support, angle) for angle in angles]
    # Un puente siempre es mejor que un voladizo; entre iguales, el más corto.
    return min(options, key=lambda item: (item[0] is OverhangKind.CANTILEVER, item[1]))


def _span_along(region: Any, support: Any, angle: float) -> tuple[OverhangKind, float]:
    from shapely.affinity import rotate
    from shapely.geometry import LineString, Point

    turned = rotate(region, -angle, origin=(0, 0), use_radians=True)
    ground = rotate(support, -angle, origin=(0, 0), use_radians=True)
    left, bottom, right, top = turned.bounds
    lines = max(5, min(60, int((top - bottom) / 1.0)))
    bridge = cantilever = 0.0
    for index in range(lines):
        y = bottom + (top - bottom) * (index + 0.5) / lines
        crossing = turned.intersection(LineString([(left - 1, y), (right + 1, y)]))
        for piece in getattr(crossing, "geoms", [crossing]):
            if piece.geom_type != "LineString" or piece.length < 0.05:
                continue
            ends = [ground.intersects(Point(end)) for end in (piece.coords[0], piece.coords[-1])]
            if all(ends):
                bridge = max(bridge, piece.length)
            elif any(ends):
                cantilever = max(cantilever, piece.length)
            else:
                # Sin apoyo en ninguna punta cuelga del aire: vuela en todo su largo.
                cantilever = max(cantilever, 2 * piece.length)
    if cantilever > FREE_CANTILEVER:
        return OverhangKind.CANTILEVER, cantilever
    return (OverhangKind.BRIDGE, bridge) if bridge > 0 else (OverhangKind.CANTILEVER, cantilever)


def section(mesh: Mesh, height: float) -> Any:
    """El corte horizontal de la malla a esa altura, como polígonos con sus huecos."""
    from shapely.geometry import MultiPolygon, Polygon

    z = mesh.corners[:, :, 2] - height
    # Un vértice justo en el plano daría un segmento de más: se aparta una pizca.
    z = np.where(np.abs(z) < 1e-9, 1e-9, z)
    crossed = np.flatnonzero((z.min(axis=1) < 0) & (z.max(axis=1) > 0))
    following: dict[tuple[float, float], list[tuple[float, float]]] = {}
    for index in crossed:
        ends: list[tuple[float, float]] = []
        for a, b in ((0, 1), (1, 2), (2, 0)):
            if (z[index, a] < 0) == (z[index, b] < 0):
                continue
            # Siempre en el mismo sentido, para que el triángulo vecino dé el mismo punto exacto.
            low, high = (a, b) if z[index, a] < 0 else (b, a)
            share = z[index, low] / (z[index, low] - z[index, high])
            point = mesh.corners[index, low] + share * (
                mesh.corners[index, high] - mesh.corners[index, low]
            )
            ends.append((round(float(point[0]), 4), round(float(point[1]), 4)))
        if len(ends) == 2 and ends[0] != ends[1]:
            following.setdefault(ends[0], []).append(ends[1])
            following.setdefault(ends[1], []).append(ends[0])
    result: Any = MultiPolygon()
    for ring in _rings(following):
        polygon = Polygon(ring)
        # Par o impar: un anillo dentro de otro es un hueco, y dentro de ese, otra vez material.
        result = result.symmetric_difference(polygon if polygon.is_valid else polygon.buffer(0))
    return result


def _rings(following: dict[tuple[float, float], list[tuple[float, float]]]) -> list[Any]:
    rings: list[Any] = []
    while following:
        start = next(iter(following))
        ring, current = [start], start
        while following.get(current):
            step = following[current].pop()
            back = following.get(step, [])
            if current in back:
                back.remove(current)
            if not following[current]:
                del following[current]
            if step == start:
                break
            ring.append(step)
            current = step
        if not following.get(start, [True]):
            del following[start]
        for point in [point for point in ring if point in following and not following[point]]:
            del following[point]
        if len(ring) >= 3:
            rings.append(ring)
    return rings
