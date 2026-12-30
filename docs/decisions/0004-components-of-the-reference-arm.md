# 0004. Bus servos for the reference arm, and components described as data

> The arm is a test case (`tests/projects/robot-arm.json`), not what partsmith is for. The decision that reaches every project is that it can bring its own components.

## Context

The robot arm of ADR 0003 needs real components before anything about it can be calculated. The catalogue has none of them, and a catalogue will never have everything a project asks for.

Nobody has fixed the size of the arm, so it is assumed: 250 mm from the shoulder to the tip and 100 g of payload. Stretched out, with 55 g servos and 115 g of plastic, the shoulder holds about 0.69 N·m.

## Decision

**A project can bring its own components.** They are boxes, cylinders and holes with a source, the same measurements the catalogue uses, but as data: nothing runs to read them. If a name is in both, the project goes on with its own measurements and the report says so: the catalogue grows with each version, and that cannot change a project somebody already has.

**The servo is the ST3215 at 12 V, in all five joints.** It is rated for 0.98 N·m and stalls at 2.94. The usual hobby servos (MG996R, DS3218, MG90S) only publish the stall torque, which a motor cannot hold, and the copies in circulation disagree on the rest. The ST3215 also reports its position and its load, and the servos are chained with one cable instead of three wires each to the board.

**The board is the Waveshare Servo Driver with ESP32.** Controller and servo driver in one, with a jack for the supply.

**The supply is a Mean Well GST60A12**, 12 V and 5 A, closed and with its plug fitted. Five servos at rated load and the board need 4.7 A.

## Consequences

- Five servos stalled at once would ask for 13.5 A. The supply cuts out before that, so the firmware has to limit the torque of each servo.
- The connectors of the servos are rated at about 3 A. The five of them cannot hang from one chain at full load; the board has two connectors.
- The maker of the board states 12 V as its maximum and the supply may give 12.36 V. The power stage has to say so.
- The mass of the 12 V servo and what the board draws come from other sources than their datasheets. They are marked as usual values, to be weighed and measured.
- It costs more than an arm of hobby servos.
