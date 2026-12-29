# 0014. A small part to try the fit first

## Context

partsmith checks that a component fits the part as drawn. Whether it fits the printed part also depends on the printer, the filament and the unit that was bought, and nothing here can measure that. Finding out with the final part costs hours of printing.

## Decision

**The seat is repeated three times.** For one component of a body, partsmith draws a part with its seat leaving 0.2, 0.3 and 0.4 mm on each side. The holes of its screws are as the catalogue says, 0.1 mm wider and 0.2 mm wider, and there are slots for the plugs of its cables. One, two or three notches on the edge tell them apart.

**It comes from the project.** The shape, the screws, what they go into and the plugs are the ones already decided. The floor is as thick as those screws need to grip. If the thread or the round eyes of a sensor face up, the component is tried upside down.

**It is measured like any other part.** partsmith writes the script, but it runs in the sandbox and is checked by the same process as the rest, with each component in its seat and each screw in its hole. It never goes back to the project as the part of a body.

**What the person finds is written down.** `tried` keeps the gap and the extra width of the holes for a component, and who found it. From then on the brief, the kit and the checks use those figures for every unit of that component, and parts made with other figures are marked to be made again.

## Alternatives

- **A general calibration part.** It measures the printer, but not the component, which is what varies most in cheap modules.
- **Trying gap and holes separately.** Nine seats instead of three. The holes only change with the gap, but each figure is written down on its own, so they can come from different seats.

## Consequences

- On a small bed only the seats that fit are made: two, or just the middle one.
- Not covered: the horn of a motor, how the part bends or shrinks at its real size, and holes printed on their side, which come out different from these.
- partsmith cannot know whether the person really tried it: `source` says so.
