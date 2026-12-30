import cadquery as cq

from partsmith.kit import component, screw

PARAMS = {
    "border": {"value": 4.0, "min": 2.0, "max": 20.0, "step": 0.5, "label": "Border"},
    "thickness": {"value": 3.0, "min": 2.0, "max": 8.0, "step": 0.5, "label": "Plate"},
    "posts": {"value": 5.0, "min": 4.0, "max": 20.0, "step": 0.5, "label": "Post height"},
}
LENGTH, WIDTH = 68.58, 53.34


def build(p):
    board = component("arduino-uno")
    plate = cq.Workplane().box(
        LENGTH + 2 * p.border, WIDTH + 2 * p.border, p.thickness, centered=(True, True, False)
    )
    plate = plate.edges("|Z").fillet(2)
    places = cq.Workplane().pushPoints([(hole.x, hole.y) for hole in board.holes])
    posts = places.circle(3.4).extrude(p.thickness + p.posts)
    pilots = places.circle(screw("M3").pilot / 2).extrude(p.thickness + p.posts)
    return plate.union(posts).cut(pilots)


def expect(p):
    top = p.thickness + p.posts
    return {
        "size": (LENGTH + 2 * p.border, WIDTH + 2 * p.border, top),
        "holes": [{"diameter": 2.5, "count": 4}],
        "fits": [{"component": "arduino-uno", "at": (0, 0, top - 2.0), "fasten": True}],
    }
