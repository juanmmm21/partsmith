"""La vista previa: un dibujo limpio de la pieza, hecho en la CPU y siempre igual.

Un trazador propio en vez de VTK porque la caja no tiene ni pantalla ni tarjeta gráfica, y porque
así el mismo sólido da los mismos píxeles en cualquier equipo.
"""

from __future__ import annotations

import io
import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from partsmith.mesh import Floats, Ints, Mesh

WIDTH, HEIGHT = 1200, 900
SUPERSAMPLE = 2
PAPER = (255, 255, 255)
INK = (23, 23, 23)
#: En un paso del montaje, las líneas y el tono de lo que ya estaba.
PENCIL = (176, 176, 172)
FADED = 0.35
#: Con menos de esto a la vista, lo nuevo se dibuja como si lo de delante fuera transparente.
HIDDEN = 0.25
BODY = np.array([236.0, 238.0, 240.0])
SHARP = math.cos(math.radians(25))

Bools = np.ndarray[tuple[int, ...], np.dtype[np.bool_]]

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


@dataclass(frozen=True)
class Strand:
    """Un cable dibujado encima, con su número."""

    start: Floats
    end: Floats
    colour: str
    number: int


def render_step(before: Mesh | None, new: Mesh | None, strands: Sequence[Strand] = ()) -> bytes:
    """Un paso del montaje: lo que ya estaba, apagado, y lo que se pone, con toda su tinta."""
    parts = [(mesh, fresh) for mesh, fresh in ((before, False), (new, True)) if mesh is not None]
    # Si en el paso no se pone nada con volumen, lo que hay se ve entero.
    if len(parts) == 1:
        parts = [(parts[0][0], True)]
    whole = Mesh(
        np.concatenate([mesh.vertices for mesh, _ in parts]),
        np.concatenate(
            [parts[0][0].triangles]
            + [mesh.triangles + len(parts[0][0].vertices) for mesh, _ in parts[1:]]
        ),
    )
    fresh = np.repeat([one for _, one in parts], [len(mesh.triangles) for mesh, _ in parts])
    azimuth, elevation, hidden = _best_look(whole, fresh)
    view = _project(
        whole, azimuth, (WIDTH * SUPERSAMPLE, HEIGHT * SUPERSAMPLE), elevation=elevation
    )
    colours = _shade(whole, view.right, view.up, view.towards)
    colours[~fresh] = 255 - (255 - colours[~fresh]) * FADED
    facing = whole.normals @ view.towards
    image, depth = _rasterize(view.screen, whole.triangles, facing, colours, view.size)
    ground = _shadow(whole, view) if elevation > 0 else Image.new("RGB", view.size, PAPER)
    picture = Image.composite(
        Image.fromarray(image),
        ground,
        Image.fromarray(np.where(np.isfinite(depth), 255, 0).astype(np.uint8)),
    )
    first = 0
    draw = ImageDraw.Draw(picture)
    for mesh, is_new in parts:
        own = replace(view, screen=view.screen[first : first + len(mesh.vertices)])
        first += len(mesh.vertices)
        seen = depth
        if is_new and hidden:
            # Queda detrás de lo que ya había: se dibuja como si fuera transparente.
            shades = _shade(mesh, view.right, view.up, view.towards)
            alone, seen = _rasterize(
                own.screen, mesh.triangles, mesh.normals @ view.towards, shades, view.size
            )
            there = np.where(np.isfinite(seen), 190, 0).astype(np.uint8)
            picture.paste(Image.fromarray(alone), (0, 0), Image.fromarray(there))
        for start, end, is_outline in _visible_edges(mesh, own, seen):
            draw.line([start, end], fill=INK if is_new else PENCIL, width=4 if is_outline else 3)
    _draw_strands(draw, view, strands)
    picture = picture.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _best_look(mesh: Mesh, fresh: Bools) -> tuple[float, float, bool]:
    """Desde dónde se ve más de lo nuevo, y si aun así queda casi todo tapado."""
    size = (240, 180)
    best, most = (_AZIMUTHS[0], _ELEVATION), -1.0
    share = 0.0
    colours = np.where(fresh[:, None], 255.0, 0.0) * np.ones(3)
    # Desde abajo, solo si por arriba no se ve: nadie monta algo mirándolo por debajo.
    for elevation, worth in ((_ELEVATION, 1.0), (-_ELEVATION, 0.5)):
        for azimuth in _AZIMUTHS:
            view = _project(mesh, azimuth, size, elevation=elevation)
            facing = mesh.normals @ view.towards
            image, depth = _rasterize(view.screen, mesh.triangles, facing, colours, size)
            seen = float(((image[:, :, 0] == 255) & np.isfinite(depth)).sum())
            if seen * worth > most * 1.05:
                _, alone = _rasterize(
                    view.screen, mesh.triangles[fresh], facing[fresh], colours[fresh], size
                )
                best, most = (azimuth, elevation), seen * worth
                share = seen / max(float(np.isfinite(alone).sum()), 1.0)
    return *best, share < HIDDEN


def _draw_strands(draw: ImageDraw.ImageDraw, view: _View, strands: Sequence[Strand]) -> None:
    font = ImageFont.load_default(size=36)
    ends = [(_spot(view, one.start), _spot(view, one.end)) for one in strands]
    for one, (start, end) in zip(strands, ends, strict=True):
        draw.line([start, end], fill=PAPER, width=18)
        draw.line([start, end], fill=INK, width=12)
        draw.line([start, end], fill=one.colour, width=8)
    taken: dict[tuple[Point, Point], int] = {}
    for one, (start, end) in zip(strands, ends, strict=True):
        # Los que van juntos comparten trazo: los números se reparten a lo largo.
        order = taken.setdefault((start, end), 0)
        taken[start, end] += 1
        along = ends.count((start, end))
        part = (order + 1) / (along + 1)
        x, y = (a + (b - a) * part for a, b in zip(start, end, strict=True))
        draw.ellipse([x - 27, y - 27, x + 27, y + 27], fill=PAPER, outline=INK, width=3)
        draw.text((x, y), str(one.number), font=font, fill=INK, anchor="mm")


def _spot(view: _View, point: Floats) -> Point:
    width, height = view.size
    return (
        float((point @ view.right - view.centre[0]) * view.scale + width / 2),
        float(height * 0.47 - (point @ view.up - view.centre[1]) * view.scale),
    )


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


def _project(
    mesh: Mesh, azimuth: float, size: tuple[int, int], *, elevation: float = _ELEVATION
) -> _View:
    width, height = size
    towards = np.array(
        [
            math.cos(elevation) * math.cos(azimuth),
            math.cos(elevation) * math.sin(azimuth),
            math.sin(elevation),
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
