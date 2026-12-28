import cadquery as cq

from partsmith.kit import component

PARAMS = {
    "clearance": {
        "value": 0.4,
        "min": 0.2,
        "max": 1.0,
        "step": 0.1,
        "label": "Gap around the board",
    },
    "wall": {"value": 2.0, "min": 1.2, "max": 4.0, "step": 0.2, "label": "Wall"},
    "floor": {"value": 2.0, "min": 1.2, "max": 5.0, "step": 0.2, "label": "Floor"},
    "rim": {"value": 2.0, "min": 0.0, "max": 10.0, "step": 0.5, "label": "Wall above the board"},
}


def outer(p):
    length, width, height = component("esp32-devkitc").size
    around = 2 * (p.clearance + p.wall)
    return length + around, width + around, p.floor + height + p.rim


def build(p):
    length, width, _ = component("esp32-devkitc").size
    x, y, z = outer(p)
    tray = cq.Workplane().box(x, y, z, centered=(True, True, False)).edges("|Z").fillet(p.wall)
    pocket = cq.Workplane().box(
        length + 2 * p.clearance, width + 2 * p.clearance, z, centered=(True, True, False)
    )
    tray = tray.cut(pocket.translate((0, 0, p.floor)))
    # The USB opening goes up to the rim, so it has no ceiling to support.
    usb = cq.Workplane().box(4 * p.wall + 2, 13, z, centered=(True, True, False))
    return tray.cut(usb.translate((-x / 2, 0, p.floor + 11.0)))


def expect(p):
    return {
        "size": outer(p),
        "fits": [{"component": "esp32-devkitc", "at": (0, 0, p.floor)}],
    }
