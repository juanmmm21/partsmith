# 0016. Assembly steps are written by the assistant and checked in order

## Context

A project could list its steps, and nobody looked at them. A servo mounted before the part that holds it, or a board put in after the lid, looked as good as anything else.

## Decision

**The order is written, not worked out.** Whoever plans says what goes in at each step with `uses`. partsmith checks that order. It does not look for a better one.

**What cannot be done is an error**: a component before the body that holds it, or a wire before its two ends. The rest is a warning, because the check is simpler than a pair of hands.

**A thing gets in if it can come out in a straight line.** Each component is moved away in 26 directions, those of the faces, edges and corners of a cube, against its own part and what is already joined to it. The same is done with two bodies when a joint puts them together, each with what it already carries.

**The screwdriver needs its way.** From the head of each screw, a rod as wide as the head must not touch what is already mounted at that step.

**The drawings are made from the project.** What goes in is dark and what was there is faded. Something hidden inside is seen through the rest. Wires carry the same number as in the wiring diagram.

**What to measure before the first power comes from the wiring**: continuity of each wire, no short circuit between each supply and ground, and the voltage of each supply on its own.

## Alternatives

- **Search for paths with turns.** It finds more ways in, but it is slow, and a path nobody can follow by hand is not an instruction.
- **Work out the order.** Many orders are possible, and the good one depends on things the project does not say, such as what is easier to hold.
- **Photos or generated images.** They would not show this project.

## Consequences

- Something that goes in tilted gets a warning although it can be done.
- A body without a part does not block anything, and the report says so.
- Not checked: hands, the order of the screws, and where the cables lie while the rest goes in.
