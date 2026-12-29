# 0007. Wiring is checked line by line, with what the datasheets say

## Context

The wiring stage of ADR 0003 has to say whether pins and voltages match. Looking at each wire on its own is not enough: a servo at the end of a chain gets the voltage of a supply three wires away, and a board can hand its USB voltage straight to a sensor.

## Decision

**The unit of the check is the line**, everything that wires and components keep at the same voltage. A datasheet says which pins are joined inside a component (`through`), and all the grounds of one component count as the same.

**Pins say what they give or what they take.** `low_volts` and `high_volts` mean one or the other depending on the role. A pin that does both also has `drives_volts`. `pwm`, `analog` and `bus` say what a pin needs or can do.

**The nominal voltage decides between an error and a warning.** If it is out of range, the plan is wrong. If only the tolerance of the supply is, as with a 12 V ±3 % adaptor on a board rated for 12 V, it may work and the person has to know.

**What is not known is said.** A missing figure is never taken as good. A terminal that neither feeds nor sends, such as a resistor or a bare motor, is `passive`, and what lies behind it is reported as not checked.

**A pin with two uses is a warning, unless it is a bus.** Two servos on one pin work and move together, which is rarely what was meant. Two outputs on one line are an error.

**Without wires the stage is not done.** It is listed with what nobody has checked, so a plan without wires does not look approved.

## Alternatives

- **A circuit simulator such as SPICE.** It needs a model of each component, and bought modules do not come with one. The mistakes that ruin these projects are simpler.
- **The electrical rules of KiCad.** The idea is the same, a table of pins that may be joined, but they do not look at voltages and need a schematic drawn first.

## Consequences

- Voltage dividers and discrete transistors are not followed. A module that does the job, described as a component, is.
- Isolated converters do not fit: their grounds would be taken as one.
- Current and cable gauge are left to the next stage (ADR 0008). Slack at the joints is not checked yet, and the report says so.
