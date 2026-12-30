# 0019. What is not held down has to stand by itself

## Context

A lamp with a long arm, or a robot that reaches out, can pass every other check and fall on its face the first time it moves. An assistant planning a lamp warned about it, and partsmith could not say whether it was right.

## Decision

**The centre of mass is compared with what touches the table**, in the pose where it comes closest to falling. How far it goes past each edge of the support is a sinusoid of the angle of each joint, also with the table tilted, so the search is the one used for motors (ADR 0017): exact with one joint, from 27 poses with several. It is done with the load and without it, because a load can also be the counterweight.

**The answer is how far it can lean.** Tipping over on a level table is an error, and so is standing less than 1°, because no table is that level. Under 10° is a warning. The 10° are those of the stability test for household appliances (IEC 60335-1, clause 20.1). The 1° is our own.

**Standing free is what is assumed.** A body held to something says what holds it in `anchored`, and then nothing is calculated: whether a clamp or a screw in a wall is strong enough is not known here, and the report says so. The opposite default would let a forgotten clamp pass in silence.

**What stands apart does not help.** A console on its own cable is written as a body with a fixed joint. If its feet counted, nothing would ever fall. Bodies count together when they touch, when a joint turns between them, or when one would hang in the air above the other. The report lists what it took as separate.

**It rests on what does not move**, if that reaches the table. If only moving bodies do, they are turned: a wheel keeps touching in the same place and counts, and a leg does not, so the stage is left unchecked.

**All the weights are needed.** Weight in the wrong place helps as often as it hurts, so with one missing nothing is concluded.

## Alternatives

- **A physics engine.** It would also see fast moves, but it needs speeds and friction that nobody knows at this point.
- **Checking only the starting pose.** It is the one where things are usually folded.

## Consequences

- Not checked: pushes, fast moves, what cables weigh or pull, soft or slippery surfaces, and whatever holds an `anchored` body.
- Components count with their usual weight, without its spread, and as if it were even inside them.
- Until a part exists its plastic is guessed from the room kept for it, and the report says so.
- An arm that reaches below the table is not seen to hit it.
