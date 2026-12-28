"""La vista previa: un dibujo limpio de la pieza, hecho en la CPU y siempre igual.

Un trazador propio en vez de VTK porque la caja no tiene ni pantalla ni tarjeta gráfica, y porque
así el mismo sólido da los mismos píxeles en cualquier equipo.
"""

from __future__ import annotations

import io
import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from partsmith.mesh import Floats, Ints, Mesh

WIDTH, HEIGHT = 1200, 900
SUPERSAMPLE = 2
PAPER = (255, 255, 255)
INK = (23, 23, 23)
BODY = np.array([236.0, 238.0, 240.0])
SHARP = math.cos(math.radians(25))

_AZIMUTHS = tuple(math.radians(angle) for angle in (-52, 38, 128, -142))
_ELEVATION = math.radians(32)


@dataclass(frozen=True)
class _View:
    """La pieza proyectada: dónde cae cada vértice en la imagen y hacia dónde mira la cámara."""

    screen: Floats
    right: Floats
    up: Floats
    towards: Floats
    centre: Floats
    scale: float
    size: tuple[int, int]


def render_png(mesh: Mesh, *, caption: str = "") -> bytes:
    view = _project(mesh, _best_azimuth(mesh), (WIDTH * SUPERSAMPLE, HEIGHT * SUPERSAMPLE))
    colours = _shade(mesh, view.right, view.up, view.towards)
    facing = mesh.normals @ view.towards
    image, depth = _rasterize(view.screen, mesh.triangles, facing, colours, view.size)
    picture = Image.composite(
        Image.fromarray(image),
        _shadow(mesh, view),
        Image.fromarray(np.where(np.isfinite(depth), 255, 0).astype(np.uint8)),
    )
    draw = ImageDraw.Draw(picture)
    for start, end, is_outline in _visible_edges(mesh, view, depth):
        draw.line([start, end], fill=INK, width=4 if is_outline else 3)
    picture = picture.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    if caption:
        font = ImageFont.load_default(size=30)
        ImageDraw.Draw(picture).text(
            (WIDTH / 2, HEIGHT - 52), caption, font=font, fill=INK, anchor="mm"
        )
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _best_azimuth(mesh: Mesh) -> float:
    """De las cuatro esquinas, la que más detalle enseña: una escuadra por detrás es una pared."""
    size = (240, 180)
    best, most = _AZIMUTHS[0], -1.0
    for azimuth in _AZIMUTHS:
        view = _project(mesh, azimuth, size)
        colours = np.zeros((len(mesh.triangles), 3))
        _, depth = _rasterize(
            view.screen, mesh.triangles, mesh.normals @ view.towards, colours, size
        )
        detail = sum(
            math.dist(start, end) for start, end, _ in _visible_edges(mesh, view, depth, step=2)
        )
        # Un margen del 5 %: entre vistas casi iguales gana siempre la primera.
        if detail > most * 1.05:
            best, most = azimuth, detail
    return best


def _project(mesh: Mesh, azimuth: float, size: tuple[int, int]) -> _View:
    width, height = size
    towards = np.array(
        [
            math.cos(_ELEVATION) * math.cos(azimuth),
            math.cos(_ELEVATION) * math.sin(azimuth),
            math.sin(_ELEVATION),
        ]
    )
    right = np.array([-math.sin(azimuth), math.cos(azimuth), 0.0])
    up = np.asarray(np.cross(towards, right))
    flat = np.stack([mesh.vertices @ right, mesh.vertices @ up], axis=1)
    low, high = flat.min(axis=0), flat.max(axis=0)
    room = np.array([0.76 * width, 0.70 * height])
    scale = float((room / np.maximum(high - low, 1e-6)).min())
    centre = (low + high) / 2
    screen = np.empty((len(flat), 3))
    screen[:, 0] = (flat[:, 0] - centre[0]) * scale + width / 2
    screen[:, 1] = height * 0.47 - (flat[:, 1] - centre[1]) * scale
    screen[:, 2] = (mesh.vertices @ towards) * scale
    return _View(screen, right, up, towards, centre, scale, size)


def _shade(mesh: Mesh, right: Floats, up: Floats, towards: Floats) -> Floats:
    light = 0.55 * up + 0.45 * towards - 0.35 * right
    light = light / np.linalg.norm(light)
    diffuse = np.clip(mesh.normals @ light, 0, 1)
    facing = np.clip(mesh.normals @ towards, 0, 1)
    level = 0.56 + 0.38 * diffuse + 0.12 * facing
    return np.asarray(np.clip(BODY * level[:, None], 0, 255))


def _rasterize(
    screen: Floats, triangles: Ints, facing: Floats, colours: Floats, size: tuple[int, int]
) -> tuple[np.ndarray[tuple[int, ...], np.dtype[np.uint8]], Floats]:
    width, height = size
    depth = np.full((height, width), -np.inf)
    image = np.full((height, width, 3), 255, dtype=np.uint8)
    for index in np.flatnonzero(facing > 1e-6):
        a, b, c = screen[triangles[index]]
        x0, x1 = int(max(0, min(a[0], b[0], c[0]))), int(min(width - 1, max(a[0], b[0], c[0]))) + 1
        y0, y1 = int(max(0, min(a[1], b[1], c[1]))), int(min(height - 1, max(a[1], b[1], c[1]))) + 1
        determinant = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if x0 >= x1 or y0 >= y1 or abs(determinant) < 1e-9:
            continue
        xs = np.arange(x0, x1) + 0.5
        ys = (np.arange(y0, y1) + 0.5)[:, None]
        u = ((b[1] - c[1]) * (xs - c[0]) + (c[0] - b[0]) * (ys - c[1])) / determinant
        v = ((c[1] - a[1]) * (xs - c[0]) + (a[0] - c[0]) * (ys - c[1])) / determinant
        w = 1 - u - v
        z = u * a[2] + v * b[2] + w * c[2]
        window = depth[y0:y1, x0:x1]
        seen = (u >= -1e-6) & (v >= -1e-6) & (w >= -1e-6) & (z > window)
        window[seen] = z[seen]
        image[y0:y1, x0:x1][seen] = colours[index]
    return image, depth


def _shadow(mesh: Mesh, view: _View) -> Image.Image:
    """Sombra suave en la cama: la pieza proyectada en vertical sobre z = 0."""
    width, height = view.size
    mask = Image.new("L", (width // 4, height // 4), 0)
    draw = ImageDraw.Draw(mask)
    ground = mesh.vertices * np.array([1.0, 1.0, 0.0])
    x = ((ground @ view.right - view.centre[0]) * view.scale + width / 2) / 4
    y = (height * 0.47 - (ground @ view.up - view.centre[1]) * view.scale) / 4
    points = np.stack([x, y], axis=1)
    for triangle in mesh.triangles[mesh.normals[:, 2] > 0.05]:
        draw.polygon([(float(px), float(py)) for px, py in points[triangle]], fill=46)
    mask = mask.filter(ImageFilter.GaussianBlur(9)).resize((width, height))
    return Image.composite(
        Image.new("RGB", view.size, INK), Image.new("RGB", view.size, PAPER), mask
    )


Point = tuple[float, float]


def _visible_edges(
    mesh: Mesh, view: _View, depth: Floats, *, step: int = 6
) -> Iterator[tuple[Point, Point, bool]]:
    """Tramos de arista viva y de contorno que nada tapa, en píxeles."""
    pairs, owners = mesh.edges
    facing = mesh.normals @ view.towards
    bend = np.einsum("ij,ij->i", mesh.normals[owners[:, 0]], mesh.normals[owners[:, 1]])
    front = facing[owners] > 1e-6
    outline = front[:, 0] != front[:, 1]
    chosen = (outline | (bend < SHARP)) & front.any(axis=1)
    height, width = depth.shape
    for (first, second), is_outline in zip(pairs[chosen], outline[chosen], strict=True):
        a, b = view.screen[first], view.screen[second]
        steps = max(1, int(np.hypot(*(b - a)[:2]) / step))
        at = a + (b - a) * np.linspace(0, 1, steps + 1)[:, None]
        middle = (at[1:] + at[:-1]) / 2
        columns = np.clip(middle[:, 0].astype(int), 1, width - 2)
        rows = np.clip(middle[:, 1].astype(int), 1, height - 2)
        # El hueco mínimo alrededor evita que la propia cara de la arista la tape a trozos.
        around = np.min(
            [depth[rows + dy, columns + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)], axis=0
        )
        for index in np.flatnonzero(middle[:, 2] >= around - 4):
            start, end = at[index], at[index + 1]
            yield (float(start[0]), float(start[1])), (float(end[0]), float(end[1])), is_outline
