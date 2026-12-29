# 0008. Current is followed through the wires as a network of resistors

## Context

The power stage of ADR 0003 has to say whether the supply covers the peak and each cable its current. The lines of ADR 0007 say what is joined, not which way the current goes. In a chain of servos the first wire carries the current of all of them, and two wires in parallel share it.

## Decision

**Each line is solved with Kirchhoff's laws.** Wires are resistors, components take their current where they are fed, and the ground wires bring it back. One method covers chains, stars, loops and parallel wires, and it also gives the voltage lost on the way.

**Motors are counted twice.** At their rated load everything has to fit: if it does not, that is an error. With every motor stuck at once it is a warning, because the firmware can limit them. If a datasheet only gives the stall current, going over with it is a warning too.

**A wire has two limits.** The current it stands comes from the table of a manufacturer, for a single conductor with 80 °C insulation in free air at 30 °C ([Remington Industries](https://www.remingtonindustries.com/content/Remington%20Copper%20Hook-Up%20Wire%20Ampacity%20Charts.pdf)). Above it, error. Above half of it, warning: heat goes with the square of the current, so half the current warms the wire about 12 °C instead of 50, and PLA softens at around 60 °C.

**Resistance is that of copper at 20 °C**, from the definition of the gauge. Voltage is lost on the way out and on the way back, and it is compared with what each component needs.

**A converter takes from its input what it gives.** With `efficiency`, by power. Without it, it is counted as a linear regulator, which takes the current it gives, and the report says so.

**Components with several supply pins say what each one takes** in `draws_ma`. Otherwise all of it is counted on every one.

**Nothing is calculated over wrong wires.** While the wiring stage has errors, this one is listed as not checked. So it is when there is no current to count.

## Alternatives

- **Add up everything that hangs from the supply.** It finds a small supply and misses the connector in the middle of a chain, which is what fails in a robot arm.
- **Walk the wires as a tree.** Simpler, and wrong as soon as two wires share the current. The tests use it to confirm the answers in random trees.

## Consequences

- Contacts, solder joints and the traces of a board have no resistance here, so the real loss is a little greater.
- Several wires together in one sleeve get warmer than one alone. The warning at half the limit leaves room for it, but it is not calculated.
- What a component takes through a signal pin is not counted.
- Each output of a supply is checked on its own: a limit shared by two outputs is not.
