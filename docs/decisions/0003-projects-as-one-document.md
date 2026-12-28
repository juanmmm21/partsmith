# 0003. A project is one document of decisions, and everything else is derived

## Context

Asking for a part is not enough for someone who wants to build a robot arm. They need motors that can lift the arm, parts with room for those exact motors, a power supply that holds, wiring, firmware, a shopping list and assembly steps. All of it depends on the rest: another servo changes the pocket, the screws, the current, the supply and the total.

A language model can write each of those pieces and will contradict itself between them. The same rule as for parts applies here: the model decides, and something else checks.

## Decision

**One document.** A project (`partsmith.project.models.Project`) holds the goals, the open questions, the chosen components, the bodies and joints, the wires, the firmware, the offers and the steps. The person's assistant writes it. Parts stay in the workshop and the project refers to them by identifier, so nothing already made changes.

**Only decisions are written down.** Torque, current, the pin map and the shopping total have no field, because they can be calculated. The firmware gets its pins from the wires and does not declare them again. A fact is written in one place, so a change cannot leave two versions of it.

**Stages with a fingerprint.** Each stage declares what it reads and which stages it builds on:

| Stage | Answers |
| --- | --- |
| Coherence | Does every name exist, and is the arm one tree of bodies? |
| Assembly | Do the parts and components fit, and collide nowhere along their travel? |
| Loads | Can each motor hold its worst pose, with a margin? |
| Wiring | Do pins, voltages and lengths match, with slack where a joint bends the cable? |
| Power | Does the supply cover the peak, and each cable its current? |
| Firmware | Does it compile, use the wired pins and stay inside the travel of each joint? |
| Shopping | Is everything in the list, down to screws, cable and tools? |
| Build | Is everything put in at some step, and tested before it gets power? |

When the document changes, the stages whose fingerprint changed run again and the others keep their result.

**Every figure says where it comes from.** A `Fact` carries its source, how much it varies and whether it was measured, taken from a datasheet or is just the usual value. A result that rests on the last kind is reported as unverified. Clones differ, so each pocket gets a small test piece to print before the large part.

**Questions are few and visible.** A question carries the answer that will be assumed. Without one, the project stops there. What was assumed is marked as such.

**The engine has no network.** Prices and links come from whoever does have it, usually the person's assistant, with the date they were seen.

**Generated firmware is code from a stranger**, like a part script, so it is only compiled and simulated inside the sandbox of ADR 0002.

**Low voltage only.** Projects run from a bought power supply. Mains wiring and home-made lithium packs are out: a mistake there is not a part to reprint.

## Alternatives

- **Let the assistant keep the project in the conversation.** Nothing would notice when the wiring still refers to the previous board.
- **One script that builds everything.** Flexible, but the engine could not tell which figure is torque and which is a colour, so it could not check any of it.
- **An existing robot format such as URDF.** It describes bodies and joints well and nothing about wires, screws or shopping. It can be exported from this document for a simulator.

## Consequences

The checks cannot promise that something works the first time. Friction, a weak clone or a bad solder joint are not in the document. What they can do is leave only that kind of surprise, and the bring-up tests are there to find it one step at a time.

The planner is for any project: a robot arm is one example of what someone may ask for. A stage counts as done when it works for projects that have little in common, such as one that moves and one that does not. ADR 0006 says how a person's assistant uses it.
