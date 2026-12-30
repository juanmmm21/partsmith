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


Kind = Literal[
    "board", "servo", "motor", "camera", "sensor", "display", "driver", "supply", "other"
]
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
        Component(
            name="arduino-uno",
            title="Arduino Uno R3",
            kind="board",
            frame="length along X, USB and power connectors towards -X, components up",
            solids=(
                Box(6.5, 0, 0, 43.0, 52.0, 2.0),
                Box(-25.0, 0, 0, 18.0, 40.0, 2.0),
                Box(0, 0, 2.0, 68.58, 53.34, 1.6),
                Box(-32.3, 11.4, 3.6, 16.6, 12.0, 11.0),
                Box(-28.8, -19.4, 3.6, 14.6, 9.0, 11.0),
                Box(5.5, 24.13, 3.6, 46.0, 2.5, 8.5),
                Box(11.4, -24.13, 3.6, 38.0, 2.5, 8.5),
            ),
            holes=(
                MountHole(-19.05, 24.13, 3.2),
                MountHole(-20.32, -24.13, 3.2),
                MountHole(31.75, 8.89, 3.2),
                MountHole(31.75, -19.05, 3.2),
            ),
            source="Arduino UNO R3 datasheet A000066, board outline and mounting holes",
            approximate="heights and connectors, which the drawing does not give. The hole next to "
            "the power connector is 1.27 mm off the line of the other one",
            mount_z=2.0,
        ),
        Component(
            name="arduino-nano",
            title="Arduino Nano",
            kind="board",
            frame="length along X, USB connector towards -X, pins down",
            solids=(
                Box(0, 7.62, 0, 38.1, 2.5, 9.0),
                Box(0, -7.62, 0, 38.1, 2.5, 9.0),
                Box(0, 0, 9.0, 43.2, 18.0, 1.6),
                Box(0, 0, 10.6, 26.0, 16.0, 1.6),
                Box(-19.0, 0, 10.6, 9.0, 7.7, 3.9),
                Box(18.6, 0, 10.6, 5.1, 7.62, 8.0),
            ),
            holes=tuple(MountHole(x, y, 1.8) for x in (-20.32, 20.32) for y in (-7.62, 7.62)),
            source="Arduino Nano datasheet A000005, mechanical dimensions",
            approximate="how far the pins and the USB connector stick out. Compatible boards come "
            "with other USB connectors",
            mount_z=9.0,
        ),
        Component(
            name="d1-mini",
            title="LOLIN D1 mini (ESP8266)",
            kind="board",
            frame="length along X, USB connector towards -X, components up, no pins soldered",
            solids=(
                Box(0, 0, 0, 34.3, 25.4, 1.6),
                Box(-13.4, 0, 1.6, 7.5, 9.0, 3.2),
                Box(4, 0, 1.6, 20.0, 16.0, 1.4),
            ),
            holes=(MountHole(13.85, -10.2, 2.0), MountHole(13.85, 10.2, 2.0)),
            source="LOLIN D1 mini V4.0.0 dimension drawing",
            approximate="heights, and how far the holes are from the antenna end. Older versions "
            "and copies have a micro USB connector, and some have a metal can on the chip",
        ),
        Component(
            name="raspberry-pi-4",
            title="Raspberry Pi 4 Model B",
            kind="board",
            frame="length along X, USB and network ports towards +X, power and HDMI towards -Y, "
            "components up",
            solids=(
                Box(-10.0, 0, 0, 50.0, 54.0, 2.5),
                Box(32.7, 0, 0, 19.0, 54.0, 2.5),
                Box(0, 0, 2.5, 85.0, 56.0, 1.5),
                Box(-10.0, 24.5, 4.0, 50.8, 5.1, 8.5),
                Box(34.9, 17.75, 4.0, 21.5, 15.7, 13.5),
                Box(36.8, -1.0, 4.0, 17.7, 14.4, 16.0),
                Box(36.8, -19.0, 4.0, 17.7, 14.4, 16.0),
                Box(-31.3, -25.5, 4.0, 8.7, 7.5, 3.2),
                Box(-16.5, -25.4, 4.0, 6.4, 8.0, 3.0),
                Box(-3.0, -25.4, 4.0, 6.4, 8.0, 3.0),
                Box(11.5, -23.0, 4.0, 7.0, 15.0, 6.0),
                Box(-38.5, -3.5, 4.0, 4.0, 22.5, 5.5),
                Box(4.0, -16.5, 4.0, 4.0, 22.5, 5.5),
                Box(-13.25, 4.5, 4.0, 15.0, 15.0, 2.4),
            ),
            holes=tuple(MountHole(x, y, 2.7) for x in (-39.0, 19.0) for y in (-24.5, 24.5)),
            source="Raspberry Pi 4 Model B mechanical drawing",
            approximate="the board thickness and what sticks out below it. The microSD card also "
            "comes out about 2.5 mm at the -X end, and a heatsink or a fan is not included",
            mount_z=2.5,
        ),
        Component(
            name="raspberry-pi-5",
            title="Raspberry Pi 5",
            kind="board",
            frame="length along X, USB and network ports towards +X, power and HDMI towards -Y, "
            "components up",
            solids=(
                Box(-10.0, 0, 0, 50.0, 54.0, 2.5),
                Box(32.7, 0, 0, 19.0, 54.0, 2.5),
                Box(0, 0, 2.5, 85.0, 56.0, 1.5),
                Box(-10.0, 24.5, 4.0, 50.8, 5.1, 8.5),
                Box(34.9, -17.8, 4.0, 21.5, 16.1, 13.8),
                Box(37.1, 1.1, 4.0, 17.6, 14.4, 16.4),
                Box(37.1, 19.0, 4.0, 17.6, 14.4, 16.4),
                Box(-31.3, -25.5, 4.0, 8.9, 7.5, 3.4),
                Box(-16.7, -25.4, 4.0, 6.6, 8.0, 3.4),
                Box(-3.3, -25.4, 4.0, 6.6, 8.0, 3.4),
                Box(9.4, -19.8, 4.0, 9.5, 15.6, 5.5),
                Box(-39.8, 2.2, 4.0, 3.0, 10.5, 3.0),
                Box(-9.4, -5.3, 4.0, 17.0, 17.0, 2.4),
            ),
            holes=tuple(MountHole(x, y, 2.7) for x in (-39.0, 19.0) for y in (-24.5, 24.5)),
            source="Raspberry Pi 5 mechanical drawing",
            approximate="heights and what sticks out below, which the drawing only gives in part. "
            "The active cooler is not included",
            mount_z=2.5,
        ),
        Component(
            name="raspberry-pi-zero-2-w",
            title="Raspberry Pi Zero 2 W",
            kind="board",
            frame="length along X, HDMI and USB connectors towards -Y, components up, no header "
            "soldered",
            solids=(
                Box(0, 0, 0, 65.0, 30.0, 1.4),
                Box(-20.1, -11.9, 1.4, 11.2, 7.4, 3.3),
                Box(8.9, -12.9, 1.4, 7.8, 5.6, 2.8),
                Box(21.5, -12.9, 1.4, 7.8, 5.6, 2.8),
                Box(-24.7, 2.0, 1.4, 11.5, 12.0, 1.6),
                Box(2.3, -1.0, 1.4, 30.2, 15.0, 1.4),
            ),
            holes=tuple(MountHole(x, y, 2.7) for x in (-29.0, 29.0) for y in (-11.5, 11.5)),
            source="Raspberry Pi Zero 2 W mechanical drawing",
            approximate="heights and the hole diameter, which the drawing does not give. With a "
            "header soldered it is about 10 mm taller",
        ),
        Component(
            name="mg996r",
            title="MG996R servo",
            kind="servo",
            frame="length along X, shaft up and towards -X, body centred",
            solids=(
                Box(0, 0, 0, 40.7, 20.0, 36.6),
                Box(0, 0, 26.6, 53.6, 20.0, 2.6),
                Cylinder(-10.0, 0, 36.6, 13.0, 2.0),
                Cylinder(-10.0, 0, 38.6, 6.0, 4.3),
            ),
            holes=tuple(MountHole(x, y, 4.4) for x in (-24.75, 24.75) for y in (-5.0, 5.0)),
            source="TowerPro MG996R datasheet, dimensioned drawing",
            approximate="screw spacing, ear thickness and shaft position, which the drawing does "
            "not give. The ears have open slots instead of round holes",
            mount_z=26.6,
            shaft=Shaft((-10.0, 0, 0)),
        ),
        Component(
            name="28byj-48",
            title="28BYJ-48 geared stepper",
            kind="motor",
            frame="shaft up and towards +Y, cables towards -Y, ears along X; the end of the shaft "
            "has two flats 3 mm apart",
            solids=(
                Cylinder(0, 0, 0, 28.0, 19.0),
                Box(0, -12.0, 2.7, 14.6, 11.0, 16.3),
                Box(0, 0, 18.2, 35.0, 7.0, 0.8),
                Cylinder(-17.5, 0, 18.2, 7.0, 0.8),
                Cylinder(17.5, 0, 18.2, 7.0, 0.8),
                Cylinder(0, 8.0, 19.0, 9.0, 1.5),
                Cylinder(0, 8.0, 20.5, 5.0, 8.5),
            ),
            holes=(MountHole(-17.5, 0, 4.2), MountHole(17.5, 0, 4.2)),
            source="Kiatronics 28BYJ-48 datasheet, dimensioned drawing",
            approximate="the thickness of the ears and the height of the cable cover",
            mount_z=18.2,
            shaft=Shaft((0, 8.0, 0)),
        ),
        Component(
            name="nema17",
            title="NEMA 17 stepper, 40 mm",
            kind="motor",
            frame="shaft up, its four threaded holes in the top face",
            solids=(
                Box(0, 0, 0, 42.0, 42.0, 40.0),
                Cylinder(0, 0, 40.0, 22.0, 2.0),
                Cylinder(0, 0, 42.0, 5.0, 21.0),
            ),
            holes=tuple(
                MountHole(x, y, 2.5, thread="M3", depth=4.5)
                for x in (-15.5, 15.5)
                for y in (-15.5, 15.5)
            ),
            source="Handson Technology 17HS4401S datasheet, mechanical dimensions",
            approximate="body length and shaft length: the same frame is sold from 20 to 60 mm "
            "long. Where the cables come out is not included",
            mount_z=40.0,
            shaft=Shaft((0, 0, 0)),
        ),
        Component(
            name="tt-motor",
            title="TT gear motor",
            kind="motor",
            frame="length along X, motor towards -X, shaft along Z on both sides; its ends have "
            "two flats 3.7 mm apart",
            solids=(
                Box(11.7, 0, 9.3, 37.0, 22.44, 18.6),
                Box(-9.0, 0, 9.3, 5.0, 22.44, 18.6),
                Box(-21.5, 0, 7.4, 21.0, 22.44, 22.4),
                Box(-33.5, 0, 12.2, 3.0, 12.73, 12.73),
                Box(32.6, 0, 17.2, 4.8, 5.0, 2.8),
                Cylinder(7.35, 0, 27.9, 4.0, 1.92),
                Cylinder(18.6, 0, 0, 5.4, 36.6),
            ),
            holes=(MountHole(-3.95, -8.8, 3.0), MountHole(-3.95, 8.8, 3.0)),
            source="Adafruit 3777 dimensioned drawing",
            approximate="the motor end and its strap. The hole in the front tab is left out, and "
            "so are the solder tabs of the cables",
            mount_z=9.3,
            shaft=Shaft((18.6, 0, 0)),
        ),
        Component(
            name="dht11",
            title="DHT11 temperature and humidity sensor",
            kind="sensor",
            frame="lying on its back, grille up, pins towards -Y",
            solids=(Box(0, 0, 0, 12.0, 15.5, 5.5), Box(0, -11.75, 1.5, 8.1, 8.0, 0.5)),
            holes=(),
            source="Sunrom DHT11 datasheet, dimensions",
            approximate="the height of the pins. Sold on a small board, it measures more",
        ),
        Component(
            name="dht22",
            title="DHT22 temperature and humidity sensor",
            kind="sensor",
            frame="lying on its back, grille up, screw tab towards +Y, pins towards -Y",
            solids=(
                Box(0, -2.55, 0, 15.1, 20.0, 7.7),
                Box(0, 10.0, 0, 15.1, 5.1, 1.3),
                Box(0, -16.8, 2.2, 6.5, 8.5, 0.5),
            ),
            holes=(MountHole(0, 9.5, 3.0),),
            source="Aosong DHT22 (AM2302) datasheet, dimensioned drawing",
            approximate="the thickness of the tab and how far up its hole is",
        ),
        Component(
            name="hc-sr501",
            title="HC-SR501 motion sensor",
            kind="sensor",
            frame="length along X, lens towards +Z, components and pins behind",
            solids=(
                Box(0, 0, 0, 24.0, 22.0, 9.0),
                Box(0, 0, 9.0, 32.0, 24.0, 1.6),
                Cylinder(0, 0, 10.6, 23.0, 12.4),
            ),
            holes=(MountHole(-14.0, 0, 2.0), MountHole(14.0, 0, 2.0)),
            source="HC-SR501 datasheet (32 × 24 mm board, screws 28 mm apart, ⌀23 mm lens)",
            approximate="all the heights: there is no drawing with them",
            mount_z=9.0,
        ),
        Component(
            name="oled-096",
            title="0.96 inch OLED screen, 4 pins",
            kind="display",
            frame="screen towards +Z, its pins behind and at +Y; lit area 21.7 × 10.9 mm, a little "
            "above the middle",
            solids=(
                Box(0, 12.4, 0, 10.2, 2.5, 8.6),
                Box(0, 0, 8.6, 27.3, 27.8, 1.2),
                Box(0, 0, 9.8, 26.7, 19.27, 1.5),
            ),
            holes=tuple(MountHole(x, y, 2.0) for x in (-11.65, 11.65) for y in (-11.9, 11.9)),
            source="LCDWiki MC096GX dimensioned drawing (SSD1306, I2C)",
            approximate="everything if yours comes from another maker: boards that look the same "
            "differ by 1 mm and in the place of their holes",
            mount_z=8.6,
        ),
        Component(
            name="lcd-1602",
            title="LCD 1602, 16 × 2 characters",
            kind="display",
            frame="length along X, screen towards +Z, pin holes along +Y; visible area "
            "64 × 13.8 mm in the middle",
            solids=(
                Box(0, 0, 0, 71.0, 24.5, 4.9),
                Box(0, 0, 4.9, 80.0, 36.0, 1.6),
                Box(0, 0, 6.5, 71.0, 24.5, 8.5),
            ),
            holes=tuple(MountHole(x, y, 2.5) for x in (-37.5, 37.5) for y in (-15.5, 15.5)),
            source="Xiamen Ocular GDM1602A datasheet, outline with LED backlight",
            approximate="the height of the frame: some are 2 mm lower. The I2C board that many "
            "have soldered behind is not included and needs about 15 mm more",
            mount_z=4.9,
        ),
        Component(
            name="l298n",
            title="L298N motor driver",
            kind="driver",
            frame="components up, heatsink towards +X",
            solids=(
                Box(0, 0, 0, 43.0, 30.0, 2.5),
                Box(0, 0, 2.5, 43.0, 43.0, 1.6),
                Box(0, 0, 4.1, 43.0, 29.0, 22.9),
                Box(0, 0, 4.1, 29.0, 43.0, 22.9),
            ),
            holes=tuple(MountHole(x, y, 3.0) for x in (-18.5, 18.5) for y in (-18.5, 18.5)),
            source="Handson Technology L298N motor driver datasheet, 43 × 43 mm board",
            approximate="the holes and all the heights: the drawing only gives the outline",
            mount_z=2.5,
        ),
        Component(
            name="pca9685",
            title="PCA9685 16-channel servo driver",
            kind="driver",
            frame="length along X, components up, control pins at both ends",
            solids=(
                Box(0, 0, 0, 48.0, 25.4, 2.0),
                Box(-29.8, 0, 0, 2.5, 13.0, 2.0),
                Box(29.8, 0, 0, 2.5, 13.0, 2.0),
                Box(0, 0, 2.0, 62.23, 25.4, 1.6),
                Box(0, 0, 3.6, 48.0, 25.4, 11.0),
                Box(-29.8, 0, 3.6, 2.5, 13.0, 8.5),
                Box(29.8, 0, 3.6, 2.5, 13.0, 8.5),
            ),
            holes=tuple(MountHole(x, y, 2.5) for x in (-27.94, 27.94) for y in (-9.525, 9.525)),
            source="Adafruit PCA9685 rev C board file (outline and holes)",
            approximate="all the heights, which depend on the headers you solder",
            mount_z=2.0,
        ),
        Component(
            name="relay-2ch",
            title="Two-relay board, 5 V",
            kind="driver",
            frame="length along X, screw terminals towards +X, control pins towards -X, "
            "components up",
            solids=(
                Box(0, 0, 0, 36.0, 40.0, 2.0),
                Box(0, 0, 2.0, 50.0, 41.0, 1.6),
                Box(3.4, 8.2, 3.6, 19.0, 16.0, 15.5),
                Box(3.4, -8.8, 3.6, 19.0, 16.0, 15.5),
                Box(17.8, -0.3, 3.6, 7.6, 30.0, 10.0),
                Box(-17.1, 9.2, 3.6, 7.9, 10.3, 8.5),
            ),
            holes=tuple(MountHole(x, y, 3.1) for x in (-21.5, 21.5) for y in (-17.5, 17.5)),
            source="Handson Technology 2-channel relay module guide, dimensioned drawing",
            approximate="the hole diameter and all the heights",
            mount_z=2.0,
        ),
        Component(
            name="breadboard-400",
            title="Breadboard, 400 points",
            kind="other",
            frame="length along X, holes up",
            solids=(Box(0, 0, 0, 84.0, 54.3, 8.5),),
            holes=(),
            source="BusBoard BB400 datasheet",
            approximate="the small tongues on the sides that join it to another one",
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
