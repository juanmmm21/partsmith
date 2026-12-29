"""Lo que puede importar el script de una pieza: `from partsmith.kit import component, screw`.

Si la pieza es de un cuerpo de un proyecto, también `mounted` y `room`: lo que el cuerpo lleva y su
sitio reservado, ya colocados en el sistema en que dibuja el script. Son una ayuda para escribirlo.
Quien mide no pasa por aquí.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from partsmith import catalog
from partsmith.catalog import Component, Screw, screw
from partsmith.errors import NotFoundError
from partsmith.models import Mounting

__all__ = ["Component", "Placed", "Screw", "component", "mounted", "room", "screw"]

_mounting: Mounting | None = None


@dataclass(frozen=True, slots=True)
class Placed:
    """Una unidad en su sitio. `location` lleva del sistema del componente al del script."""

    component: Component
    location: Any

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
                one.as_component(), mounting.to_script() * cq.Location(*one.at, *one.rotate)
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


def _of_a_project() -> Mounting:
    if _mounting is None:
        raise NotFoundError("this part is not being made for a body of a project")
    return _mounting
