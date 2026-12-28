import cadquery as cq

from partsmith.kit import component, screw

PARAMS = {
    "thickness": {"value": 4.0, "min": 3.0, "max": 8.0, "step": 0.5, "label": "Thickness"},
    "depth": {"value": 34.0, "min": 26.0, "max": 60.0, "step": 1.0, "label": "Base depth"},
    "lift": {"value": 6.0, "min": 3.0, "max": 40.0, "step": 1.0, "label": "Servo above the base"},
    "clearance": {
        "value": 0.3,
        "min": 0.2,
        "max": 0.6,
        "step": 0.1,
        "label": "Gap around the servo",
    },
}
WIDTH = 44.0


def height(p):
    return p.thickness + p.lift + 12.4 + 8.0


def servo_z(p):
    return p.thickness + p.lift + 6.2


def build(p):
    servo = component("sg90")
    bolt = screw("M3")
    base = cq.Workplane().box(WIDTH, p.depth, p.thickness, centered=(True, False, False))
    base = (
        base.faces(">Z")
        .workplane(origin=(0, 0, 0))
        .pushPoints([(-15, p.depth - 7), (15, p.depth - 7)])
        .hole(bolt.clearance)
    )
    plate = cq.Workplane().box(WIDTH, p.thickness, height(p), centered=(True, False, False))
    window = cq.Workplane().box(22.8 + 2 * p.clearance, 3 * p.thickness, 12.4 + 2 * p.clearance)
    plate = plate.cut(window.translate((0, 0, servo_z(p))))
    pilots = cq.Workplane("XZ").pushPoints([(hole.x, servo_z(p)) for hole in servo.holes])
    plate = plate.cut(pilots.circle(0.8).extrude(3 * p.thickness, both=True))
    side = min(p.depth, height(p)) - p.thickness - 1
    gusset = (
        cq.Workplane("YZ")
        .polyline([(0, 0), (p.thickness + side, 0), (p.thickness, side), (0, side)])
        .close()
        .extrude(3)
    )
    gussets = gusset.translate((WIDTH / 2 - 3, 0, 0)).union(gusset.translate((-WIDTH / 2, 0, 0)))
    return base.union(plate).union(gussets)


def expect(p):
    # The ears rest on the front of the plate, so the shaft looks away from the base.
    return {
        "size": (WIDTH, p.depth, height(p)),
        "holes": [{"diameter": 3.4, "count": 2}, {"diameter": 1.6, "count": 2}],
        "fits": [
            {
                "component": "sg90",
                "at": (0, 15.6, servo_z(p)),
                "rotate": (90, 0, 0),
                "fasten": True,
            }
        ],
    }
