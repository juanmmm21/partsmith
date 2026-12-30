import cadquery as cq

from partsmith.kit import screw

PARAMS = {
    "lift": {
        "value": 18.0,
        "min": 16.0,
        "max": 60.0,
        "step": 1.0,
        "label": "Sensor above the base",
    },
    "depth": {"value": 32.0, "min": 26.0, "max": 60.0, "step": 1.0, "label": "Base depth"},
    "clearance": {
        "value": 0.3,
        "min": 0.2,
        "max": 0.6,
        "step": 0.1,
        "label": "Gap around the sensor",
    },
}
WALL = 3.0
BOARD = (45.0, 20.0, 3.0)
EYE, APART = 16.2, 26.0


def half_width(p):
    return BOARD[0] / 2 + p.clearance + WALL


def back(p):
    # Where the back of the board ends up.
    return WALL + p.clearance + BOARD[2]


def build(p):
    # The board slides down behind the front wall and two lips stop it from leaning back.
    x, top = half_width(p), WALL + p.lift + BOARD[1]
    base = cq.Workplane().box(2 * x, p.depth, WALL, centered=(True, False, False))
    rails = cq.Workplane().box(
        2 * x, back(p) + p.clearance + WALL, top, centered=(True, False, False)
    )
    middle = cq.Workplane().box(38, 100, 3 * top, centered=(True, False, True))
    slot = cq.Workplane().box(
        BOARD[0] + 2 * p.clearance, BOARD[2] + 2 * p.clearance, 100, centered=(True, False, False)
    )
    mount = base.union(rails.cut(middle.translate((0, WALL, 0))))
    mount = mount.cut(slot.translate((0, WALL, WALL + p.lift)))
    eye = EYE + 2 * p.clearance
    height = WALL + p.lift + BOARD[1] / 2
    for side in (-1, 1):
        ring = cq.Workplane("XZ").center(side * APART / 2, height).circle(eye / 2)
        way_in = cq.Workplane().box(eye, 6 * WALL, 100, centered=(True, True, False))
        mount = mount.cut(ring.extrude(3 * WALL, both=True).intersect(front(p)))
        mount = mount.cut(way_in.translate((side * APART / 2, 0, height)).intersect(front(p)))
    holes = cq.Workplane().pushPoints([(-12, p.depth - 7), (12, p.depth - 7)])
    return mount.cut(holes.circle(screw("M3").clearance / 2).extrude(WALL))


def front(p):
    return cq.Workplane().box(200, WALL, 400, centered=(True, False, False))


def expect(p):
    middle = WALL + p.lift + BOARD[1] / 2
    return {
        "size": (2 * half_width(p), p.depth, WALL + p.lift + BOARD[1]),
        "fits": [{"component": "hc-sr04", "at": (0, back(p), middle), "rotate": (90, 0, 0)}],
    }
