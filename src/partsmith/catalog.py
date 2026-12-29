"""Componentes habituales con sus medidas, para no tener que medir lo que ya está medido.

Las cotas salen del plano que cita cada uno. Lo que el plano no acota va en `approximate`: el
informe lo recuerda, porque entre fabricantes (sobre todo en los clones) cambia.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from partsmith.errors import NotFoundError

if TYPE_CHECKING:
    from collections.abc import Sequence


Kind = Literal["board", "servo", "camera", "sensor", "supply", "other"]
ScrewName = Literal["M2", "M2.5", "M3", "M4", "M5"]


@dataclass(frozen=True, slots=True)
class Box:
    """Caja centrada en (x, y) que arranca en z."""

    x: float
    y: float
    z: float
    dx: float
    dy: float
    dz: float


@dataclass(frozen=True, slots=True)
class Cylinder:
    """Cilindro vertical centrado en (x, y) que arranca en z."""

    x: float
    y: float
    z: float
    diameter: float
    height: float


@dataclass(frozen=True, slots=True)
class MountHole:
    """Un agujero para un tornillo, paralelo a Z. Sin más datos, uno liso que lo atraviesa."""

    x: float
    y: float
    diameter: float
    #: La cara por la que se entra. Sin ella, la de `mount_z`.
    z: float | None = None
    #: Hacia dónde mira esa cara.
    side: Literal["+z", "-z"] = "+z"
    #: La rosca que coge el tornillo en el propio componente.
    thread: ScrewName | None = None
    #: Lo que se puede entrar; en uno liso, el grosor. Sin él se saca de los volúmenes.
    depth: float | None = None


@dataclass(frozen=True, slots=True)
class Shaft:
    """La recta alrededor de la que gira la salida de un motor, en el sistema del componente."""

    at: tuple[float, float, float]
    axis: tuple[float, float, float] = (0.0, 0.0, 1.0)


@dataclass(frozen=True, slots=True)
class Component:
    """Un componente en su propio sistema: centrado en XY, con su punto más bajo en z = 0."""

    name: str
    title: str
    kind: Kind
    frame: str
    solids: tuple[Box | Cylinder, ...]
    holes: tuple[MountHole, ...]
    source: str
    approximate: str = ""
    #: Altura a la que está la cara que se atornilla (la placa, las orejas del servo).
    mount_z: float = 0.0
    #: Solo en lo que hace girar algo.
    shaft: Shaft | None = None
    #: Los agujeros del plato, que giran con el eje.
    horn: tuple[MountHole, ...] = ()

    @property
    def size(self) -> tuple[float, float, float]:
        low, high = self.bounds
        return (high[0] - low[0], high[1] - low[1], high[2] - low[2])

    @property
    def bounds(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        xs: list[float] = []
        ys: list[float] = []
        zs: list[float] = []
        for solid in self.solids:
            if isinstance(solid, Box):
                half_x, half_y, height = solid.dx / 2, solid.dy / 2, solid.dz
            else:
                half_x = half_y = solid.diameter / 2
                height = solid.height
            xs += [solid.x - half_x, solid.x + half_x]
            ys += [solid.y - half_y, solid.y + half_y]
            zs += [solid.z, solid.z + height]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def solid(self, clearance: float = 0.0) -> Any:
        """El volumen que ocupa, crecido `clearance` mm por cada lado, como Workplane."""
        import cadquery as cq

        result: Any = None
        for solid in self.solids:
            grow = 2 * clearance
            if isinstance(solid, Box):
                shape = cq.Workplane().box(
                    solid.dx + grow, solid.dy + grow, solid.dz + grow, centered=(True, True, False)
                )
            else:
                shape = cq.Workplane().circle(solid.diameter / 2 + clearance)
                shape = shape.extrude(solid.height + grow)
            shape = shape.translate((solid.x, solid.y, solid.z - clearance))
            result = shape if result is None else result.union(shape)
        return result


@dataclass(frozen=True, slots=True)
class Screw:
    """Tornillo métrico y los huecos que pide. Diámetros en milímetros."""

    name: str
    clearance: float
    pilot: float
    head_diameter: float
    head_height: float
    nut_width: float
    nut_height: float
    insert: float


_PICO = "Raspberry Pi Pico datasheet, figure 3"
COMPONENTS: dict[str, Component] = {
    component.name: component
    for component in (
        Component(
            name="esp32-devkitc",
            title="ESP32-DevKitC V4",
            kind="board",
            frame="length along X, USB connector towards -X, antenna towards +X, pins down",
            solids=(
                Box(-3.1, 12.7, 0, 48.2, 2.5, 11.0),
                Box(-3.1, -12.7, 0, 48.2, 2.5, 11.0),
                Box(-3.1, 0, 11.0, 48.2, 27.9, 1.6),
                Box(14.45, 0, 12.6, 25.5, 18.0, 3.2),
                Box(-23.7, 0, 12.6, 7.0, 8.0, 2.8),
            ),
            holes=(),
            source="Espressif ESP32-DevKitC V4 getting started guide, board dimensions",
            approximate="heights and the USB and antenna widths. Boards sold as 'ESP32 dev board' "
            "come in other sizes",
            mount_z=11.0,
        ),
        Component(
            name="esp32-cam",
            title="ESP32-CAM",
            kind="camera",
            frame="length along X, components up, no pins soldered",
            solids=(Box(0, 0, 0, 40.5, 27.0, 4.5),),
            holes=(),
            source="DFRobot ESP32-CAM product page, 27 × 40.5 × 4.5 mm (±0.2)",
            approximate="the lens is not included: how far it sticks out depends on the camera",
        ),
        Component(
            name="raspberry-pi-pico",
            title="Raspberry Pi Pico",
            kind="board",
            frame="length along X, USB connector towards -X, components up, no pins soldered",
            solids=(
                Box(0, 0, 0, 51.0, 21.0, 1.0),
                Box(-23.8, 0, 1.0, 6.0, 8.0, 2.9),
                Box(2, 0, 1.0, 40.0, 14.0, 1.2),
            ),
            holes=tuple(MountHole(x, y, 2.1) for x in (-23.5, 23.5) for y in (-5.7, 5.7)),
            source=_PICO,
            approximate="component heights",
        ),
        Component(
            name="pi-camera-3",
            title="Raspberry Pi Camera Module 3",
            kind="camera",
            frame="lens towards +Z, ribbon connector behind at +Y; width along X",
            solids=(
                Box(0, 9.076, 0, 19.61, 5.71, 2.75),
                Box(0, 0, 2.75, 25.0, 23.862, 1.12),
                Box(0, 2.469, 3.87, 10.8, 10.8, 4.33),
                Cylinder(0, 2.469, 8.2, 5.75, 3.1),
            ),
            holes=tuple(MountHole(x, y, 2.2) for x in (-10.5, 10.5) for y in (-9.931, 2.569)),
            source="Raspberry Pi Camera Module 3 (standard) mechanical drawing",
            mount_z=2.75,
        ),
        Component(
            name="sg90",
            title="SG90 micro servo",
            kind="servo",
            frame="length along X, shaft up and towards -X, body centred",
            solids=(
                Box(0, 0, 0, 22.8, 12.4, 22.7),
                Box(0, 0, 15.6, 32.0, 12.4, 2.5),
                Cylinder(-5.4, 0, 22.7, 11.8, 4.0),
                Cylinder(-5.4, 0, 26.7, 4.8, 3.2),
            ),
            holes=(MountHole(-14.0, 0, 2.0), MountHole(14.0, 0, 2.0)),
            source="Luxorparts SG90 datasheet, dimensioned drawing",
            approximate="screw spacing, ear thickness and shaft position: they change between "
            "manufacturers",
            mount_z=15.6,
            shaft=Shaft((-5.4, 0, 0)),
        ),
        Component(
            name="hc-sr04",
            title="HC-SR04 ultrasonic sensor",
            kind="sensor",
            frame="length along X, transducers towards +Z",
            solids=(
                Box(0, 0, 0, 45.0, 20.0, 3.0),
                Cylinder(-13.0, 0, 3.0, 16.2, 12.0),
                Cylinder(13.0, 0, 3.0, 16.2, 12.0),
            ),
            holes=(),
            source="HC-SR04 user guide (overall size, 45 × 20 × 15 mm)",
            approximate="transducer diameter and spacing; its corner holes are left out because "
            "every maker drills them somewhere else",
        ),
    )
}

SCREWS: dict[str, Screw] = {
    screw.name: screw
    for screw in (
        Screw("M2", 2.4, 1.6, 3.8, 2.0, 4.0, 1.6, 3.2),
        Screw("M2.5", 2.9, 2.05, 4.5, 2.5, 5.0, 2.0, 4.0),
        Screw("M3", 3.4, 2.5, 5.5, 3.0, 5.5, 2.4, 4.0),
        Screw("M4", 4.5, 3.3, 7.0, 4.0, 7.0, 3.2, 5.6),
        Screw("M5", 5.5, 4.2, 8.5, 5.0, 8.0, 4.7, 6.4),
    )
}
#: La llave Allen de cada uno, entre caras.
HEX_KEYS = {"M2": 1.5, "M2.5": 2.0, "M3": 2.5, "M4": 3.0, "M5": 4.0}
SCREW_SOURCE = (
    "ISO 4762 (heads and hex keys), ISO 4032 (nuts), ISO 273 medium (clearance holes); "
    "insert holes are the usual ones for brass heat-set inserts, check yours"
)


#: Diámetro por fuera, con su aislante, de un cable de conexiones corriente, por calibre AWG.
HOOK_UP_WIRE = {10: 4.0, 12: 3.2, 14: 2.7, 16: 2.4, 18: 2.0, 20: 1.8, 22: 1.6, 24: 1.4, 26: 1.3}
HOOK_UP_SOURCE = "Remington UL1007/1569 hook-up wire datasheet"


def insulated_mm(awg: int) -> float:
    """Lo que mide por fuera un cable corriente. Un calibre que no está, como el más grueso
    que le sigue."""
    return HOOK_UP_WIRE[max(gauge for gauge in HOOK_UP_WIRE if gauge <= max(awg, 10))]


def component(name: str) -> Component:
    """Un componente por su nombre."""
    try:
        return COMPONENTS[name]
    except KeyError:
        raise NotFoundError(_unknown("component", name, list(COMPONENTS))) from None


def screw(name: str) -> Screw:
    """Un tornillo métrico por su nombre (M2, M2.5, M3, M4, M5)."""
    try:
        return SCREWS[name.upper()]
    except KeyError:
        raise NotFoundError(_unknown("screw", name, list(SCREWS))) from None


def _unknown(what: str, name: str, known: Sequence[str]) -> str:
    return f"there is no {what} called {name!r}; there are: {', '.join(known)}"
