import cadquery as cq

from partsmith.kit import component, screw

PARAMS = {
    "thickness": {"value": 4.0, "min": 3.0, "max": 6.0, "step": 0.5, "label": "Thickness"},
    "length": {"value": 42.0, "min": 30.0, "max": 80.0, "step": 1.0, "label": "Wall length"},
    "room": {
        "value": 6.0,
        "min": 5.0,
        "max": 20.0,
        "step": 0.5,
        "label": "From the motor to the wall",
    },
}
MOTOR = 42.0
RIB = 3.0
WIDTH = MOTOR + 2 * (0.5 + RIB)


def build(p):
    # Printed on the face of the motor. The wall is the side that gets screwed to something.
    motor, bolt, m3 = component("nema17"), screw("M4"), screw("M3")
    reach = MOTOR / 2 + p.room + p.thickness
    face = cq.Workplane().box(WIDTH, MOTOR / 2 + reach, p.thickness, centered=(True, False, False))
    face = face.translate((0, -MOTOR / 2, 0))
    wall = cq.Workplane().box(WIDTH, p.thickness, p.length, centered=(True, False, False))
    bracket = face.union(wall.translate((0, reach - p.thickness, 0)))
    rib = (
        cq.Workplane("YZ")
        .polyline(
            [
                (-MOTOR / 2, 0),
                (reach, 0),
                (reach, p.length),
                (reach - p.thickness, p.length),
                (-MOTOR / 2, p.thickness),
            ]
        )
        .close()
        .extrude(RIB)
    )
    bracket = bracket.union(rib.translate((WIDTH / 2 - RIB, 0, 0)))
    bracket = bracket.union(rib.translate((-WIDTH / 2, 0, 0)))
    bracket = bracket.cut(cq.Workplane().circle(11.3).extrude(p.thickness))
    places = cq.Workplane().pushPoints([(hole.x, hole.y) for hole in motor.holes])
    bracket = bracket.cut(places.circle(m3.clearance / 2).extrude(p.thickness))
    rows = [(x, z) for x in (-13, 13) for z in (p.thickness + 7, p.length - 7)]
    screws = cq.Workplane("XZ").pushPoints(rows).circle(bolt.clearance / 2)
    return bracket.cut(screws.extrude(-reach))


def expect(p):
    return {
        "size": (WIDTH, MOTOR + p.room + p.thickness, p.length),
        "holes": [
            {"diameter": 22.6, "count": 1},
            {"diameter": 3.4, "count": 4},
            {"diameter": 4.5, "count": 4},
        ],
        "fits": [
            {
                "component": "nema17",
                "at": (0, 0, p.thickness + 40),
                "rotate": (180, 0, 0),
                "fasten": True,
            }
        ],
    }
