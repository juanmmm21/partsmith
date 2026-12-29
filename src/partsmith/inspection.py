"""Las comprobaciones de una pieza. Todas miden el sólido o su malla; ninguna lee el código.

Un `error` es algo que no se puede imprimir o que no es lo pedido. Un `warning` sale, pero con
soportes o con cuidado. Un `note` es un consejo.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from partsmith.cables import check_cables
from partsmith.catalog import COMPONENTS, Component
from partsmith.mesh import Floats, Mesh, bounds
from partsmith.models import (
    Expectation,
    Finding,
    FitSpec,
    HoleSpec,
    MeasuredHole,
    Mounting,
    Printer,
    Report,
    Requirements,
    Severity,
    Vec3,
)
from partsmith.overhangs import OverhangKind, find_overhangs, overhang_area
from partsmith.screws import check_screws

PLA_DENSITY = 1.24
INFILL = 0.15
HOLE_TOLERANCE = 0.15
# Menos volumen común que esto es ruido del núcleo de CAD, no un choque.
CLASH_MM3 = 0.5
# Un componente «puesto» toca la pieza o casi; más lejos está flotando y el encaje no dice nada.
FLOATING_MM = 1.5
FIT_PLAY = 0.1
# Lo que la pieza puede asomar del sitio reservado: el ensamblaje tampoco ve menos.
ROOM_PLAY = 0.1


def inspect(
    shape: Any,
    mesh: Mesh,
    expect: Expectation,
    requirements: Requirements,
    printer: Printer,
    *,
    z_offset: float = 0.0,
) -> Report:
    """El informe completo. `z_offset` es lo que se movió la pieza en Z para apoyarla."""
    low, high = bounds(shape)
    size = _point(high - low)
    holes = measure_holes(shape)
    findings = [*check_solid(shape, mesh)]
    findings += check_size(size, expect, requirements)
    findings += check_holes(holes, expect.holes, "the design")
    findings += check_holes(holes, requirements.holes, "the request")
    mounting = requirements.mounting
    known = dict(COMPONENTS)
    if mounting is not None:
        known = {unit.component: unit.as_component() for unit in mounting.units} | known
    findings += check_fits(shape, holes, expect.fits, requirements.must_fit, z_offset, known)
    if mounting is not None:
        findings += check_mounting(shape, mesh, holes, mounting, z_offset)
    findings += check_bed(size, printer)
    min_wall, wall_findings = check_walls(mesh, printer)
    findings += wall_findings
    needs_supports, overhang_findings = check_overhangs(mesh, printer)
    findings += overhang_findings
    findings += check_contact(mesh)
    return Report(
        size=size,
        volume_cm3=round(mesh.volume / 1000, 2),
        filament_g=round(estimate_filament(mesh, printer), 1),
        min_wall=min_wall,
        needs_supports=needs_supports,
        triangles=len(mesh.triangles),
        holes=tuple(holes),
        raised=round(z_offset, 4) + 0.0,
        findings=tuple(findings),
    )


def _round(value: float) -> float:
    return round(value, 2) + 0.0


def _point(values: Iterable[float]) -> Vec3:
    x, y, z = (round(float(value), 2) + 0.0 for value in values)
    return (x, y, z)


def _direction(values: Iterable[float]) -> Vec3:
    x, y, z = (round(float(value), 5) + 0.0 for value in values)
    return (x, y, z)


def _side(values: Sequence[float]) -> str:
    return " × ".join(f"{value:g}" for value in values)


# --- sólido, tamaño y cama -----------------------------------------------------------------------


def check_solid(shape: Any, mesh: Mesh) -> list[Finding]:
    solids = shape.Solids()
    if not solids:
        return [_error("solid", "the design has no solid, only loose surfaces or lines")]
    if len(solids) > 1:
        where = solids[-1].Center()
        return [
            _error(
                "solid",
                f"the part is in {len(solids)} separate pieces: join them or make one part of each",
                (where.x, where.y, where.z),
            )
        ]
    if not shape.isValid() or not mesh.watertight or mesh.volume <= 0:
        return [_error("solid", "the solid is not closed: a slicer would misread it")]
    return [_ok("solid", "one closed solid")]


def check_size(size: Vec3, expect: Expectation, requirements: Requirements) -> list[Finding]:
    findings: list[Finding] = []
    for wanted, tolerance, who in (
        (requirements.size, requirements.tolerance, "you asked for"),
        (expect.size, expect.tolerance, "the design says"),
    ):
        if wanted is None:
            continue
        if any(abs(a - b) > tolerance + 0.005 for a, b in zip(size, wanted, strict=True)):
            findings.append(
                _error("size", f"it measures {_side(size)} mm and {who} {_side(wanted)} mm")
            )
        else:
            findings.append(_ok("size", f"measures {_side(size)} mm, as {who}"))
    limit = requirements.max_size
    if limit is not None:
        if any(a > b + 0.005 for a, b in zip(size, limit, strict=True)):
            findings.append(
                _error("size", f"it measures {_side(size)} mm and the limit is {_side(limit)} mm")
            )
        else:
            findings.append(_ok("size", f"within the limit of {_side(limit)} mm"))
    return findings


def check_bed(size: Vec3, printer: Printer) -> list[Finding]:
    if all(side <= limit for side, limit in zip(size, printer.bed, strict=True)):
        return [_ok("bed", f"fits the {printer.name}")]
    message = f"{_side(size)} mm does not fit the {printer.name} ({_side(printer.bed)} mm)"
    if all(a <= b for a, b in zip(sorted(size), sorted(printer.bed), strict=True)):
        message += "; it would fit lying on another side"
    return [_error("bed", message)]


# --- agujeros ------------------------------------------------------------------------------------


def measure_holes(shape: Any) -> list[MeasuredHole]:
    """Los agujeros redondos completos: caras cilíndricas que miran a su propio eje."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.TopAbs import TopAbs_REVERSED

    # Un mismo agujero puede venir partido en dos medias cañas: se suman por eje, radio y altura.
    # La clave va redondeada para juntarlas; lo medido, no: en un agujero inclinado, un eje con dos
    # decimales se va décimas de su sitio a pocos centímetros.
    turned: dict[tuple[float, ...], float] = defaultdict(float)
    exact: dict[tuple[float, ...], Floats] = {}
    for face in shape.Faces():
        if face.geomType() != "CYLINDER":
            continue
        surface = BRepAdaptor_Surface(face.wrapped)
        cylinder = surface.Cylinder()
        reversed_face = face.wrapped.Orientation() == TopAbs_REVERSED
        if reversed_face != cylinder.Position().Direct():
            continue
        axis, origin = cylinder.Axis().Direction(), cylinder.Axis().Location()
        direction = np.array([axis.X(), axis.Y(), axis.Z()])
        start = np.array([origin.X(), origin.Y(), origin.Z()])
        low = float(start @ direction) + surface.FirstVParameter()
        high = float(start @ direction) + surface.LastVParameter()
        foot = start - (start @ direction) * direction
        if direction[int(np.argmax(np.abs(direction)))] < 0:
            direction, low, high = -direction, -high, -low
        measured = np.array([*foot, *direction, cylinder.Radius(), low, high])
        key = tuple(round(float(value), 2) + 0.0 for value in measured)
        turned[key] += surface.LastUParameter() - surface.FirstUParameter()
        exact.setdefault(key, measured)
    whole = [exact[key] for key, angle in turned.items() if angle >= 2 * math.pi * 0.97]
    return [
        MeasuredHole(
            diameter=_round(2 * radius),
            depth=_round(high - low),
            at=_point(foot + direction * (low + high) / 2),
            axis=_direction(direction),
        )
        for foot, direction, (radius, low, high) in (
            (key[:3], key[3:6], key[6:]) for key in _join(whole)
        )
    ]


def _join(segments: Iterable[Floats]) -> list[Floats]:
    """Un taladro hecho en dos tramos seguidos (`extrude(both=True)`) es un solo agujero.

    Si entre los tramos hay hueco, como en una bisagra, son dos.
    """
    joined: list[Floats] = []
    for segment in sorted(segments, key=lambda item: (*item[:7].tolist(), float(item[7]))):
        for other in joined:
            same_line = bool(np.allclose(other[:7], segment[:7], rtol=0, atol=0.02))
            if same_line and segment[7] <= other[8] + 0.05 and other[7] <= segment[8] + 0.05:
                other[7], other[8] = min(other[7], segment[7]), max(other[8], segment[8])
                break
        else:
            joined.append(segment.copy())
    return joined


def check_holes(
    holes: Sequence[MeasuredHole], wanted: Sequence[HoleSpec], who: str
) -> list[Finding]:
    findings: list[Finding] = []
    for spec in wanted:
        found = sum(abs(hole.diameter - spec.diameter) <= HOLE_TOLERANCE for hole in holes)
        text = f"{spec.count} × ⌀{spec.diameter:g} mm"
        if found == spec.count:
            findings.append(_ok("holes", f"{text}, as in {who}"))
        else:
            sizes = ", ".join(f"⌀{size:g}" for size in sorted({h.diameter for h in holes}))
            findings.append(
                _error(
                    "holes",
                    f"{who} has {text} and there {'is' if found == 1 else 'are'} {found}"
                    f" (round holes in the part: {sizes or 'none'})",
                )
            )
    return findings


# --- encajes -------------------------------------------------------------------------------------


def check_fits(
    shape: Any,
    holes: Sequence[MeasuredHole],
    fits: Sequence[FitSpec],
    must_fit: Sequence[str],
    z_offset: float,
    components: Mapping[str, Component] = COMPONENTS,
) -> list[Finding]:
    placed = {fit.component for fit in fits}
    findings = [
        _error("fit", f"the {name} was asked for and the design does not say where it goes")
        for name in must_fit
        if name not in placed
    ]
    for fit in fits:
        known = components.get(fit.component)
        if known is None:
            findings.append(_error("fit", f"there is no component called {fit.component!r}"))
        else:
            findings.append(_check_fit(shape, holes, fit, known, z_offset))
            if known.approximate:
                findings.append(_measure_first(known))
    return findings


def _measure_first(known: Component) -> Finding:
    return Finding(
        check="fit",
        severity=Severity.NOTE,
        message=f"measure your {known.title} before printing. "
        f"Its measurements are only approximate here: {known.approximate}",
    )


def _check_fit(
    shape: Any,
    holes: Sequence[MeasuredHole],
    fit: FitSpec,
    known: Component,
    z_offset: float,
) -> Finding:
    import cadquery as cq

    x, y, z = fit.at
    at = (x, y, z + z_offset)
    location = cq.Location(*at, *fit.rotate)
    solid = known.solid().val().moved(location)
    clash = _common_volume(shape, solid)
    if clash > CLASH_MM3:
        return _error("fit", f"the {known.title} hits the part ({clash:.0f} mm³ inside)", at)
    gap = float(shape.distance(solid))
    if gap > FLOATING_MM:
        return _error("fit", f"the {known.title} is left floating {gap:.1f} mm away", at)
    if fit.fasten:
        missing = _loose_holes(known, location, holes)
        if missing:
            return _error(
                "fit",
                f"{missing} of the {len(known.holes)} screw holes of the {known.title} "
                "have no hole facing them in the part",
                at,
            )
    tight = _too_tight(shape, solid, known.title, at)
    if tight is not None:
        return tight
    fastened = " and its screws line up" if fit.fasten and known.holes else ""
    return _ok("fit", f"the {known.title} fits{fastened}")


def _too_tight(
    shape: Any, solid: Any, what: str, at: Iterable[float], gap: float | None = None
) -> Finding | None:
    """`gap`, el hueco a cada lado que hizo falta en la impresora de la persona, si se sabe."""
    import cadquery as cq

    play = FIT_PLAY if gap is None else max(gap - 0.05, 0.02)
    advice = "leave 0.2 mm or more" if gap is None else f"it needed {gap:g} mm when it was tried"

    for axis, name in ((cq.Vector(play, 0, 0), "X"), (cq.Vector(0, play, 0), "Y")):
        if all(_common_volume(shape, solid.translate(axis * sign)) > CLASH_MM3 for sign in (1, -1)):
            return Finding(
                check="fit",
                severity=Severity.WARNING,
                message=f"the {what} fits too tightly along {name}: {advice} on each side",
                at=_point(at),
            )
    return None


def check_mounting(
    shape: Any,
    mesh: Mesh,
    holes: Sequence[MeasuredHole],
    mounting: Mounting,
    z_offset: float,
) -> list[Finding]:
    """Lo que lleva el cuerpo, donde lo pone el proyecto. Lo que declare el script no cuenta."""
    import cadquery as cq

    to_part = cq.Location(0, 0, z_offset) * mounting.to_script()
    components = [unit.as_component() for unit in mounting.units]
    locations = [to_part * cq.Location(*unit.at, *unit.rotate) for unit in mounting.units]
    solids = [
        known.solid().val().moved(location)
        for known, location in zip(components, locations, strict=True)
    ]
    gaps = [float(shape.distance(solid)) for solid in solids]
    held = [gap <= FLOATING_MM for gap in gaps]
    screwed = {job.holds for job in mounting.screws if job.shaft is None}
    findings: list[Finding] = []
    for index, (unit, known) in enumerate(zip(mounting.units, components, strict=True)):
        solid, name = solids[index], f"{unit.unit} ({known.title})"
        where = solid.Center().toTuple()
        clash = _common_volume(shape, solid)
        if clash > CLASH_MM3:
            findings.append(
                _error(
                    "fit",
                    f"{name} hits the part where the project puts it ({clash:.0f} mm³)",
                    where,
                )
            )
            continue
        if not held[index]:
            support = next(
                (
                    other.unit
                    for other, there, on in zip(mounting.units, solids, held, strict=True)
                    if on and float(there.distance(solid)) <= FLOATING_MM
                ),
                None,
            )
            message = f"{name} is left floating {gaps[index]:.1f} mm away from the part"
            findings.append(
                _error("fit", message, where)
                if support is None
                else _warning("fit", f"{message}: only {support} is next to it", where)
            )
            continue
        findings.append(
            _too_tight(shape, solid, name, where, unit.gap)
            or _ok("fit", f"{name} fits where the project puts it", where)
        )
        if unit.unit in screwed or mounting.trial:
            # De sus agujeros habla la comprobación de los tornillos, y una prueba no sujeta nada.
            continue
        missing = _loose_holes(known, locations[index], holes)
        if missing:
            findings.append(
                _warning(
                    "fit",
                    f"{missing} of the {len(known.holes)} screw holes of {name} have no hole "
                    "facing them in the part: something else has to hold it",
                    where,
                )
            )
        elif not known.holes:
            findings.append(
                Finding(
                    check="fit",
                    severity=Severity.NOTE,
                    message=f"{name} has no screw holes: look at what keeps it from falling out",
                )
            )
    placed = {unit.unit: solid for unit, solid in zip(mounting.units, solids, strict=True)}
    findings += check_screws(shape, holes, mounting.screws, placed, to_part)
    findings += check_cables(mesh, mounting, z_offset)
    for known in {known.name: known for known in components}.values():
        if known.approximate:
            findings.append(_measure_first(known))
    if mounting.room:
        findings.append(_check_room(shape, mounting, to_part))
    return findings


def _check_room(shape: Any, mounting: Mounting, to_part: Any) -> Finding:
    outside = shape.cut(mounting.room_solid(ROOM_PLAY).moved(to_part)).Solids()
    volume = sum(piece.Volume() for piece in outside)
    if volume <= CLASH_MM3:
        return _ok("fit", f"stays inside the room reserved for {mounting.body}")
    largest = max(outside, key=lambda piece: float(piece.Volume()))
    return _warning(
        "fit",
        f"{volume:.0f} mm³ stick out of the room reserved for {mounting.body}: "
        "put it in the project and see whether it hits anything",
        largest.Center().toTuple(),
    )


def _common_volume(shape: Any, solid: Any) -> float:
    return float(sum(piece.Volume() for piece in shape.intersect(solid).Solids()))


def _loose_holes(known: Component, location: Any, holes: Sequence[MeasuredHole]) -> int:
    """Cuántos agujeros del componente no tienen enfrente uno de la pieza en su mismo eje."""
    import cadquery as cq

    if not known.holes:
        return 0
    loose = 0
    for hole in known.holes:
        ends = [
            cq.Vertex.makeVertex(hole.x, hole.y, known.mount_z + dz).moved(location).Center()
            for dz in (0.0, 1.0)
        ]
        start = np.array(ends[0].toTuple())
        axis = np.array(ends[1].toTuple()) - start
        if not any(_coaxial(start, axis, hole.diameter, other) for other in holes):
            loose += 1
    return loose


def _coaxial(start: Floats, axis: Floats, diameter: float, other: MeasuredHole) -> bool:
    direction = np.array(other.axis)
    if abs(float(axis @ direction)) < 0.999 or other.diameter < 0.6 * diameter:
        return False
    between = start - np.array(other.at)
    apart = float(np.linalg.norm(between - (between @ direction) * direction))
    return apart <= 0.35 and other.diameter <= 3 * diameter


# --- paredes -------------------------------------------------------------------------------------


def check_walls(mesh: Mesh, printer: Printer) -> tuple[float | None, list[Finding]]:
    """La pared más fina, atravesando la pieza desde muchos puntos de su superficie."""
    thickness, points = wall_thickness(mesh)
    if len(thickness) == 0:
        return None, []
    thinnest = int(np.argmin(thickness))
    value, at = float(thickness[thinnest]), points[thinnest]
    least, good = 2 * printer.nozzle, 3 * printer.nozzle
    rounded = round(value, 2)
    if value < least - 0.02:
        finding = _error(
            "walls", f"a wall is {rounded:g} mm thick; below {least:g} mm it does not print", at
        )
    elif value < good - 0.02:
        finding = Finding(
            check="walls",
            severity=Severity.WARNING,
            message=f"the thinnest wall is {rounded:g} mm: it prints but it is weak, "
            f"{good:g} mm holds better",
            at=_point(at),
        )
    else:
        finding = _ok("walls", f"the thinnest wall is {rounded:g} mm", at)
    return rounded, [finding]


def wall_thickness(mesh: Mesh, samples: int = 3000) -> tuple[Floats, Floats]:
    """Grosor bajo cada punto de muestra: hasta la cara de enfrente, en línea recta.

    Solo cuenta si la cara de enfrente es casi paralela. Sin eso, cada esquina y cada chaflán
    pasarían por paredes de grosor cero.
    """
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    from vtkmodules.vtkCommonCore import mutable, vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData, vtkStaticCellLocator

    if len(mesh.triangles) == 0:
        return np.empty(0), np.empty((0, 3))
    points, owners = _sample(mesh, samples)
    vtk_points = vtkPoints()
    vtk_points.SetData(numpy_to_vtk(mesh.vertices, deep=True))
    cells = vtkCellArray()
    offsets = np.arange(0, 3 * len(mesh.triangles) + 1, 3, dtype=np.int64)
    cells.SetData(
        numpy_to_vtkIdTypeArray(offsets, deep=True),
        numpy_to_vtkIdTypeArray(mesh.triangles.reshape(-1).astype(np.int64), deep=True),
    )
    surface = vtkPolyData()
    surface.SetPoints(vtk_points)
    surface.SetPolys(cells)
    locator = vtkStaticCellLocator()
    locator.SetDataSet(surface)
    locator.BuildLocator()

    reach = float(np.linalg.norm(np.ptp(mesh.vertices, axis=0))) + 1.0
    found: list[float] = []
    where: list[Floats] = []
    hit, local = [0.0] * 3, [0.0] * 3
    for point, owner in zip(points, owners, strict=True):
        normal = mesh.normals[owner]
        start, end = point - normal * 1e-3, point - normal * reach
        distance, sub, cell = mutable(0.0), mutable(0), mutable(0)
        crossed = locator.IntersectWithLine(  # type: ignore[call-overload]  # pide `mutable`
            start, end, 0.0, distance, hit, local, sub, cell
        )
        if not crossed:
            continue
        if float(mesh.normals[int(cell)] @ normal) > -0.9:
            continue
        found.append(float(np.linalg.norm(np.array(hit) - point)))
        where.append(point)
    return np.array(found), np.array(where).reshape(-1, 3)


def _sample(mesh: Mesh, samples: int) -> tuple[Floats, Any]:
    """Puntos repartidos por área, siempre los mismos, más el centro de los triángulos grandes."""
    generator = np.random.default_rng(0)
    share = np.cumsum(mesh.areas) / mesh.area
    owners = np.searchsorted(share, (np.arange(samples) + 0.5) / samples)
    owners = np.minimum(owners, len(mesh.triangles) - 1)
    u, v = generator.random(samples), generator.random(samples)
    folded = u + v > 1
    u[folded], v[folded] = 1 - u[folded], 1 - v[folded]
    corners = mesh.corners[owners]
    points = (
        corners[:, 0]
        + u[:, None] * (corners[:, 1] - corners[:, 0])
        + v[:, None] * (corners[:, 2] - corners[:, 0])
    )
    # El reparto por área se salta una aleta pequeña en una pieza grande; su centro, no.
    largest = np.argsort(mesh.areas)[::-1][:samples]
    centres = mesh.corners[largest].mean(axis=1)
    return np.concatenate([points, centres]), np.concatenate([owners, largest])


# --- voladizos y apoyo ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Side:
    """Un giro de la pieza: qué dirección queda abajo y cómo se le dice a una persona."""

    down: tuple[int, int, int]
    label: str


_SIDES = (
    _Side((0, 0, 1), "upside down"),
    _Side((1, 0, 0), "on its +X side"),
    _Side((-1, 0, 0), "on its -X side"),
    _Side((0, 1, 0), "on its +Y side"),
    _Side((0, -1, 0), "on its -Y side"),
)


def check_overhangs(mesh: Mesh, printer: Printer) -> tuple[bool, list[Finding]]:
    overhangs = find_overhangs(mesh, printer.max_overhang)
    findings: list[Finding] = []
    needs_supports = False
    for overhang in sorted(overhangs, key=lambda item: -item.reach)[:6]:
        if overhang.kind is OverhangKind.BRIDGE and overhang.reach <= printer.max_bridge:
            continue
        needs_supports = True
        what = {
            OverhangKind.BRIDGE: f"a flat bridge of {overhang.reach:.0f} mm",
            OverhangKind.CANTILEVER: f"a ceiling that sticks out {overhang.reach:.1f} mm",
            OverhangKind.SLOPE: f"a slope steeper than {printer.max_overhang:g}°, "
            f"{overhang.reach:.0f} mm wide,",
        }[overhang.kind]
        findings.append(
            Finding(
                check="overhangs",
                severity=Severity.WARNING,
                message=f"{what} needs supports",
                at=_point(overhang.at),
            )
        )
    if not needs_supports:
        return False, [_ok("overhangs", "prints without supports")]
    better = _better_side(mesh, printer)
    if better is not None:
        findings.append(
            Finding(
                check="overhangs",
                severity=Severity.NOTE,
                message=f"printed {better} it would need almost no supports",
            )
        )
    return True, findings


def _better_side(mesh: Mesh, printer: Printer) -> str | None:
    now = overhang_area(mesh, np.array([0.0, 0.0, -1.0]), printer.max_overhang)
    options: list[tuple[float, str]] = []
    for side in _SIDES:
        down = np.array(side.down, dtype=np.float64)
        if _contact_area(mesh, down) < 40:
            continue
        options.append((overhang_area(mesh, down, printer.max_overhang), side.label))
    if not options:
        return None
    area, label = min(options)
    return label if area < 0.15 * now else None


def _contact_area(mesh: Mesh, down: Floats) -> float:
    heights = mesh.corners @ down
    flat = (mesh.normals @ down > 0.9999) & (heights.min(axis=1) > heights.max() - 0.02)
    return float(mesh.areas[flat].sum())


def check_contact(mesh: Mesh) -> list[Finding]:
    """Cuánto apoya en la cama y si se sostiene de pie sobre ese apoyo."""
    from shapely.geometry import MultiPoint, Point

    down = np.array([0.0, 0.0, -1.0])
    area = _contact_area(mesh, down)
    if area < 1:
        return [
            _error("contact", "it has no flat base: it touches the bed at a point or along a line")
        ]
    floor = mesh.corners[
        (mesh.normals[:, 2] < -0.9999) & (mesh.corners[:, :, 2].max(axis=1) < 0.02)
    ]
    footprint = MultiPoint(floor.reshape(-1, 3)[:, :2]).convex_hull
    if not footprint.buffer(0.01).contains(Point(mesh.centroid[:2])):
        return [
            Finding(
                check="contact",
                severity=Severity.WARNING,
                message="its weight falls outside its base: print it with a brim or lay it down",
            )
        ]
    if area < 25:
        return [
            Finding(
                check="contact",
                severity=Severity.WARNING,
                message=f"only {area:.0f} mm² touch the bed: use a brim",
            )
        ]
    return [_ok("contact", f"{area / 100:.1f} cm² on the bed")]


def estimate_filament(mesh: Mesh, printer: Printer) -> float:
    """Gramos de PLA con dos perímetros y un relleno del 15 %. Orientativo: manda el laminador."""
    shell = min(mesh.volume, mesh.area * 2 * printer.nozzle * 1.05)
    return (shell + (mesh.volume - shell) * INFILL) / 1000 * PLA_DENSITY


def _ok(check: Any, message: str, at: Iterable[float] | None = None) -> Finding:
    return Finding(
        check=check, severity=Severity.OK, message=message, at=None if at is None else _point(at)
    )


def _warning(check: Any, message: str, at: Iterable[float]) -> Finding:
    return Finding(check=check, severity=Severity.WARNING, message=message, at=_point(at))


def _error(check: Any, message: str, at: Iterable[float] | None = None) -> Finding:
    return Finding(
        check=check,
        severity=Severity.ERROR,
        message=message,
        at=None if at is None else _point(at),
    )
