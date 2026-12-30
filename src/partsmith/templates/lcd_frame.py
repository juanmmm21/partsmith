import cadquery as cq

from partsmith.kit import component, screw

PARAMS = {
    "border": {"value": 6.0, "min": 3.0, "max": 40.0, "step": 0.5, "label": "Border"},
    "thickness": {"value": 3.0, "min": 2.0, "max": 5.0, "step": 0.5, "label": "Front panel"},
    "sunk": {"value": 0.0, "min": 0.0, "max": 3.0, "step": 0.5, "label": "Screen sunk by"},
    "clearance": {
        "value": 0.4,
        "min": 0.2,
        "max": 0.6,
        "step": 0.1,
        "label": "Gap around the screen",
    },
}
LENGTH, WIDTH = 80.0, 36.0
# From the front of the screen to the face of its board.
SCREEN = 8.5


def build(p):
    # Printed face down: the front of the panel is the side on the bed.
    lcd = component("lcd-1602")
    top = SCREEN + p.sunk
    panel = cq.Workplane().box(
        LENGTH + 2 * p.border, WIDTH + 2 * p.border, p.thickness, centered=(True, True, False)
    )
    panel = panel.edges("|Z").fillet(2)
    window = cq.Workplane().box(71 + 2 * p.clearance, 24.5 + 2 * p.clearance, 3 * top)
    places = cq.Workplane().pushPoints([(hole.x, hole.y) for hole in lcd.holes])
    posts = places.circle(2.5).extrude(top)
    pilots = places.circle(screw("M2").pilot / 2).extrude(top)
    # The screws stop inside the panel, so the front stays clean.
    pilots = pilots.translate((0, 0, 1.2))
    return panel.union(posts).cut(window).cut(pilots)


def expect(p):
    top = SCREEN + p.sunk
    return {
        "size": (LENGTH + 2 * p.border, WIDTH + 2 * p.border, top),
        "holes": [{"diameter": 1.6, "count": 4}],
        "fits": [
            {
                "component": "lcd-1602",
                "at": (0, 0, top + 6.5),
                "rotate": (180, 0, 0),
                "fasten": True,
            }
        ],
    }
