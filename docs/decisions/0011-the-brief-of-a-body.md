# 0011. The part of a body is written and measured from what the project says

## Context

A project says where each component goes in a body, which joints it has and which cables cross it. Whoever wrote the part had to type all that again, and the check looked at each component where the script said it was. A part could pass and still not match the project. Components described by the project itself could not be checked at all.

## Decision

**The project hands out a brief.** For one body it gives the reserved room, the components with their screw holes and shafts, the joints, and the cables that stay, leave or pass through. All of it is derived, so nothing new is stored.

**Everything is in the frame the script draws in:** the origin of the body, turned by `part_rotate`, which is how the part will be printed. The script does not have to start at z = 0. The part is laid on the bed afterwards, and how far it moved is measured.

**The placement travels with the part, apart from the script.** `Requirements.mounting` carries the body with the measurements of what it holds. The build stage gives it to the script as `mounted()` and `room()`, to save typing. The inspection receives its own copy and measures against that, so what the script declares changes nothing (ADR 0002).

**What each result means.** A component that hits the part, or floats away from everything, is an error. These are warnings: only another component is next to it, its screw holes have nothing in front, or the part leaves its reserved room. A component without screw holes gets a note, because geometry alone does not say what keeps it from falling out.

**The part comes back with its place.** A part without errors brings the change that puts it in its body. After that, the assembly stage compares it with the project. If the body carries something else now, or the part is not where it was measured, the report says so.

## Alternatives

- **Give the script the numbers and trust its `fits`.** It is what there was: a wrong copy passes.
- **Put the part in the project as soon as it is made.** One step less, but trying a shape would leave versions nobody asked for.
- **Use `part_at` in the frame as well.** It changes when a part is laid on the bed, so writing the same part again would move everything.

## Consequences

- A script that uses `mounted()` or `room()` only works for a body of a project.
- Parts made before this have no placement to compare. The report says that nobody checked it.
- Not checked: whether a component can be slid into its place, whether cables have a way through, whether the screws of the body match the holes, and strength. The brief lists them.
- Cables are given by the diameter of their copper. The insulation depends on the cable that is bought.
