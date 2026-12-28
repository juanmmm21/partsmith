# 0005. The assembly is checked as volumes in motion

## Context

The assembly stage of ADR 0003 has to say whether anything collides along the travel of every joint. The arm has five joints, so its poses cannot be tried one by one: at one degree apart there are more than 10¹¹. And the first time the question is asked there are no printed parts yet, only the components and an idea of what goes around them.

## Decision

**A body without a part reserves its space.** `Body.space` is a list of boxes and cylinders. When the part exists it replaces the space, and a body cannot have both. The report says which bodies were checked with reserved space only.

**Everything is measured as triangles, with FCL.** Components, reserved spaces and the STL of each part go through the same code. Every face is moved 0.1 mm inwards first: a plate screwed onto a servo touches it, and that is not a collision. Overlaps under 0.2 mm go unseen.

**Blocks of poses are ruled out, not sampled.** For two bodies with several joints between them, the distance is measured in the middle of a block of angles. If it is greater than anything can move inside that block, the whole block is clear. If not, it is split. So "they never touch" is a result and not a lack of evidence. When it cannot be settled, the report says how close they pass.

**One joint is swept degree by degree.** The bodies on either side of a joint touch by design, so distance cannot rule anything out there. Something that only grazes within a single degree could be missed.

**A blocked joint is an error; a folded arm is a warning.** Each joint has to be able to make all the travel it declares. An arm that can hit its own base by combining several joints is normal, and the firmware has to avoid it. The report gives one pose as an example.

**The motor is part of the check.** A component can say where its shaft is. It has to lie on the axis of the joint it moves, and the motor has to touch the body it drives.

## Alternatives

- **The CAD kernel.** Exact, but far slower for each pair, which rules out thousands of poses. It is used in the tests to confirm the answers of FCL.
- **Random poses.** Simple, and they miss narrow collisions without saying so.

## Consequences

- Reach is measured from the axis of one joint to the tip, in a pose where nothing collides. The reference arm, with 100, 75 and 80 mm between axes and tip, reaches 255 mm.
- The desk is not in the document, so an arm that lowers itself into it is not reported.
- Cables, plugs and screws have no volume yet.
- The arm fits as reserved space. It says nothing about whether the parts can be printed or screwed together.
