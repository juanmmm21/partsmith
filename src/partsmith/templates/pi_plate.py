import cadquery as cq

from partsmith.kit import component, screw

PARAMS = {
    "border": {"value": 4.0, "min": 2.0, "max": 20.0, "step": 0.5, "label": "Border"},
    "thickness": {"value": 3.0, "min": 2.0, "max": 8.0, "step": 0.5, "label": "Plate"},
    "posts": {"value": 5.0, "min": 4.0, "max": 20.0, "step": 0.5, "label": "Post height"},
}
LENGTH, WIDTH = 85.0, 56.0


def build(p):
    board = component("raspberry-pi-4")
    plate = cq.Workplane().box(
        LENGTH + 2 * p.border, WIDTH + 2 * p.border, p.thickness, centered=(True, True, False)
    )
    plate = plate.edges("|Z").fillet(2)
    places = cq.Workplane().pushPoints([(hole.x, hole.y) for hole in board.holes])
    posts = places.circle(3).extrude(p.thickness + p.posts)
    pilots = places.circle(screw("M2.5").pilot / 2).extrude(p.thickness + p.posts)
    return plate.union(posts).cut(pilots)


def expect(p):
    # The Pi 4 and the Pi 5 share their holes, so the plate is checked with both.
    top = p.thickness + p.posts
    boards = ("raspberry-pi-4", "raspberry-pi-5")
    return {
        "size": (LENGTH + 2 * p.border, WIDTH + 2 * p.border, top),
        "holes": [{"diameter": 2.05, "count": 4}],
        "fits": [{"component": name, "at": (0, 0, top - 2.5), "fasten": True} for name in boards],
    }
