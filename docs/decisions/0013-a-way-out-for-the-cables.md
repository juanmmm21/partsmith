# 0013. A cable needs a way out of the finished part

## Context

The brief listed the cables of a body, and nobody looked at whether the part let them out. A closed box with the USB cable inside passed every check. The brief also gave the copper of each wire, which is not what has to fit through a hole.

## Decision

**A wire says what it measures outside.** `outer_mm` is its diameter with insulation, with a source. Without it, partsmith counts what a common wire of that gauge measures (UL1007, from the datasheet of a manufacturer) and says so. If only the copper would fit, the result is a warning and not an error, because the real wire may be thinner.

**A plug counts when it is already on the cable.** `plugs` lists them with width, thickness and length, and each end of a wire can name one. `attached` marks an end that does not come off, such as the lead of a servo. A cable is threaded by an end that comes off, so one of those has to fit. If a free end is bare, only the wire does.

**A cable fits where a ball of its diameter fits.** The free space around the part and its components is divided into cubes, and the widest path is searched from where the wire leaves its component to the outside, or to the other component if it stays in the body. That path is then centred and measured again with exact distances, and only a path measured from end to end is accepted. If it fails, that spot is discarded and the next path is tried. A way is ruled out only when no cube of any path could hold the ball. When the search ends before that, the result is a warning that says it is not certain.

**A plug is a box, not a ball.** It is tried in the narrow places of the path, in any turn and slightly tilted, with the components out: it goes through before they are mounted. Several wires between the same two components must also fit together, as a round bundle or side by side; if not, warning.

**It is measured in the part.** The cables travel in `Requirements.mounting`, like the components and the screws. If they change later, the project says that the part has to be made again.

## Alternatives

- **Ask for the route of each cable.** One more thing to write by hand, and a wrong route would hide a good one.
- **Look for a round hole of the right size.** It misses slots, open tops and notches, which are the usual ways out.
- **Only cubes, without measuring again.** A hole that falls between two cubes looks narrower than it is, by up to a millimetre.

## Consequences

- Without the `place` of its pins, a wire may start anywhere on its component. A closed box is still an error, but a pin against a wall is not seen, and the report says so.
- It was compared with boxes, holes and slots at random, turned any way, where the answer is known by construction.
- Not checked: cables that cross a body without ending in it, different cables that share one hole, how tightly a cable bends, the room a plug takes in front of its connector, and a lid made as another body.
- The search takes from one to several seconds per part, only when the body has cables.
