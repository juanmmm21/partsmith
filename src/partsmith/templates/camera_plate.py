import cadquery as cq

from partsmith.kit import component

PARAMS = {
    "border": {
        "value": 4.0,
        "min": 2.0,
        "max": 20.0,
        "step": 0.5,
        "label": "Border around the camera",
    },
    "thickness": {"value": 3.0, "min": 2.0, "max": 8.0, "step": 0.5, "label": "Plate"},
    "posts": {"value": 5.0, "min": 4.0, "max": 15.0, "step": 0.5, "label": "Post height"},
}
PILOT = 1.6


def build(p):
    camera = component("pi-camera-3")
    plate = cq.Workplane().box(
        25 + 2 * p.border, 24 + 2 * p.border, p.thickness, centered=(True, True, False)
    )
    plate = plate.edges("|Z").fillet(2)
    places = [(hole.x, hole.y) for hole in camera.holes]
    posts = cq.Workplane().pushPoints(places).circle(2.2).extrude(p.thickness + p.posts)
    pilots = cq.Workplane().pushPoints(places).circle(PILOT / 2).extrude(p.thickness + p.posts)
    return plate.union(posts).cut(pilots)


def expect(p):
    return {
        "size": (25 + 2 * p.border, 24 + 2 * p.border, p.thickness + p.posts),
        "holes": [{"diameter": PILOT, "count": 4}],
        "fits": [
            {
                "component": "pi-camera-3",
                "at": (0, 0, p.thickness + p.posts - 2.75),
                "fasten": True,
            }
        ],
    }
