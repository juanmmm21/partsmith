# 0009. Wires are measured in a straight line, in the worst pose

## Context

A wire that reaches with everything at rest can come out the first time a joint turns. The document gives the length of each wire and where the components are. It does not say which way a cable goes, and until now it did not say where the pins of a component are either.

## Decision

**A wire is compared with the farthest its ends can get.** With the other joints still, the square of the distance between two points is a sinusoid of the angle of each joint, so its highest point is calculated and not sampled. With one joint between them the result is exact. With several, each is taken to its best angle in turn, from 27 different poses, and the best is kept.

**A straight line can only prove that a wire is short.** If it is longer than the wire, error. The advice is that distance plus 10 % and 20 mm, and below it there is a warning. Those two figures are a rule of partsmith, not of any standard.

**A pin can say where it is, and does not have to.** `place` is a point in the frame of the component, with its source. Without it the pin may be anywhere in the box around the component, which gives two distances. The wire is an error only if it is too short for the smallest. If it is too short for the largest, the report says that it may be short: a warning when a joint moves it, and a note when nothing moves, because that shows while putting it together.

**Wide turns are named.** Around a joint that turns 180° or more, a cable away from the axis winds up instead of stretching. The distance does not show it, so the report asks to lead the cable close to the axis.

**It belongs to the wiring stage but does not hold back the current.** A short wire takes the same current to the same places, so the power stage still runs.

## Alternatives

- **Work out the path of each cable around the parts.** It needs the parts, their holes and the clips, which most plans do not have when the wires are chosen.
- **Ask for the place of every pin.** Many datasheets do not have it, and an assistant that has to fill a field makes the figure up.

## Consequences

- The report says that going round a part takes more. A wire without errors may still be short.
- Wires to a `loose` unit are listed as not measured: nobody knows where it will stand.
- The worst pose may be one where the parts hit each other. The advice is then longer than needed.
- With several joints a higher point could be missed. In the tests, thousands of random poses never beat the result.
