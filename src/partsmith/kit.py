"""Lo que puede importar el script de una pieza: `from partsmith.kit import component, screw`.

Si la pieza es de un cuerpo de un proyecto, también `mounted`, `room` y `drill`: lo que el cuerpo
lleva, su sitio reservado y los huecos de sus tornillos, ya colocados en el sistema en que dibuja el
script. Son una ayuda para escribirlo.
Quien mide no pasa por aquí.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from partsmith import catalog
from partsmith.catalog import SCREWS, Component, Screw, screw
from partsmith.errors import NotFoundError
from partsmith.models import USUAL_GAP, Mounting, Screwing, Seat

__all__ = ["Component", "Placed", "Screw", "component", "drill", "mounted", "room", "screw"]

_mounting: Mounting | None = None


@dataclass(frozen=True, slots=True)
class Placed:
    """Una unidad en su sitio. `location` lleva del sistema del componente al del script."""

    component: Component
    location: Any
    #: El hueco que hay que dejarle a cada lado: el que se probó en la impresora o el de siempre.
    gap: float = USUAL_GAP

    def solid(self, clearance: float = 0.0) -> Any:
        """El volumen que ocupa, crecido `clearance` mm por cada lado, donde va."""
        import cadquery as cq

        return cq.Workplane(obj=self.component.solid(clearance).val().moved(self.location))


def use(mounting: Mounting | None) -> None:
    """De qué cuerpo es la pieza que se va a construir. Lo llama la primera fase, no el script."""
    global _mounting
    _mounting = mounting


def component(name: str) -> Component:
    """Un componente por su nombre: del catálogo o de los que lleva este cuerpo."""
    for unit in _mounting.units if _mounting is not None else ():
        if unit.component == name:
            return unit.as_component()
    return catalog.component(name)


def mounted(unit: str) -> Placed:
    """Una unidad del cuerpo, donde la pone el proyecto."""
    import cadquery as cq

    mounting = _of_a_project()
    for one in mounting.units:
        if one.unit == unit:
            return Placed(
                one.as_component(),
                mounting.to_script() * cq.Location(*one.at, *one.rotate),
                USUAL_GAP if one.gap is None else one.gap,
            )
    known = ", ".join(one.unit for one in mounting.units) or "nothing"
    raise NotFoundError(f"{mounting.body} does not hold {unit!r}; it holds: {known}")


def room(clearance: float = 0.0) -> Any:
    """El sitio reservado para la pieza, con lo que lleva dentro sin quitar."""
    import cadquery as cq

    mounting = _of_a_project()
    if not mounting.room:
        raise NotFoundError(f"{mounting.body} has no room reserved")
    solid = mounting.room_solid(clearance).moved(mounting.to_script())
    return cq.Workplane(obj=solid)


def drill(holds: str, *, above: bool = False, reach: float = 100.0) -> Any:
    """Lo que hay que quitar para los tornillos de una unidad, o del plato de una articulación.

    Lleva el agujero de su diámetro y el paso de la cabeza y el destornillador, de `reach` mm. La
    pieza queda debajo del componente, en el sistema de este, salvo que se diga `above`. Si la rosca
    está en el componente no hay que elegir: la pieza va delante de ella.
    """
    import cadquery as cq

    mounting = _of_a_project()
    jobs = [job for job in mounting.screws if job.holds == holds and job.seats]
    if not jobs:
        known = ", ".join(job.holds for job in mounting.screws if job.seats) or "nothing"
        raise NotFoundError(
            f"{mounting.body} has no screws with a known place for {holds!r}; it has for: {known}"
        )
    cuts = [_cut(job, seat, above, reach) for job in jobs for seat in job.seats]
    whole = cuts[0].fuse(*cuts[1:]) if len(cuts) > 1 else cuts[0]
    return cq.Workplane(obj=whole.moved(mounting.to_script()))


def _cut(job: Screwing, seat: Seat, above: bool, reach: float) -> Any:
    """El hueco de un tornillo, a lo largo del eje de su agujero, en el sistema del cuerpo."""
    import cadquery as cq

    from partsmith import screws

    size = SCREWS[job.screw]
    out = cq.Vector(*seat.axis)
    at = cq.Vector(*seat.at)

    def rod(start: cq.Vector, way: cq.Vector, diameter: float, length: float) -> Any:
        return cq.Solid.makeCylinder(diameter / 2, length, start, way)

    hole, cap = screws.drill(size, job.into) + job.looser, size.head_diameter + 0.5
    if seat.thread is not None:
        # Sin apurar el fondo de la rosca: lo que sobra de largo se queda en la pieza.
        bite = min(seat.depth - 0.3, 1.5 * screws.nominal(job.screw))
        grip = max(job.length - bite, 0.0)
        head = rod(at + out * grip, out, cap, reach)
        return rod(at, out, hole, grip).fuse(head) if grip > 0 else head
    # `at` es la cara que mira hacia `axis`. Con la pieza de ese lado, la cabeza va en la otra.
    way = out if above else out * -1
    start = at - out * seat.depth if above else at
    face, room = start + way * seat.depth, job.length - seat.depth
    head = rod(start, way * -1, cap, reach)
    if job.into != "nut":
        return head.fuse(rod(face, way, hole, room + 1))
    grip = max(room - size.nut_height - 0.5, 0.5)
    pocket = (
        cq.Workplane(cq.Plane(face + way * grip, normal=way))
        .polygon(6, (size.nut_width + 0.3) / math.cos(math.pi / 6))
        .extrude(reach)
        .val()
    )
    return head.fuse(rod(face, way, hole, grip), pocket)


def _of_a_project() -> Mounting:
    if _mounting is None:
        raise NotFoundError("this part is not being made for a body of a project")
    return _mounting
