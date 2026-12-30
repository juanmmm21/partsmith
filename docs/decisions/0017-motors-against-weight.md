# 0017. Motors are checked against weight, standing still

## Context

A servo is sold by its stall torque, which it gives for a moment before overheating. An arm chosen by that figure lifts its load once and then drops it.

## Decision

**What is compared is the weight in the worst pose.** For each joint with a motor, partsmith adds up what hangs from it and looks for the angles, of that joint and of all the others that matter, where the torque about its axis is greatest. With the rest still, that torque is a sinusoid of each angle, so its peak is known without going through it. With one joint the answer is exact. With several, the search starts from 27 poses.

**What a motor holds is its rated torque.** Going over it is an error, and so is going over the stall torque. If the datasheet gives only the stall torque, a third of it is counted, and going over that is a warning. The third is our own rule, not a standard. It matches what Waveshare documents for the ST3215: 10 of 30 kg·cm.

**A quarter more is asked for**, to have something left to start moving. Less than that is a warning. This is also our own figure.

**The weight comes from what is known.** A finished part weighs what its report says. A body without a part is weighed as if the room kept for it were the part, with the same walls and infill, and the report says so. A component weighs what its datasheet says, plus its spread. If something that moves has no known weight, the stage does not count as checked.

**The load is a goal** with `measure: payload`, and it hangs from `tip`. Each pose is tried with the load and without it, because a load can balance a counterweight.

**`up` says which way is up**, seen from the base. The same camera needs no torque on a shelf and some on a wall.

## Alternatives

- **Simulate the movement.** It needs speeds, accelerations and friction that nobody knows when choosing a motor.
- **Compare with the stall torque and a safety factor.** It hides the figure that matters when the datasheet does give it.

## Consequences

- A project without motors has nothing to check here, and the stage does not show up as pending.
- Not checked: acceleration, friction, pushes, screws and cables, the sideways load on the shaft, and whether the whole thing tips over (that is ADR 0019).
- The worst pose may be one the machine cannot reach without hitting itself. Then the figure is on the safe side.
