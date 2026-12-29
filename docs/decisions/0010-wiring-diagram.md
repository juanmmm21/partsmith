# 0010. The wiring diagram is laid out by partsmith, one line per wire

## Context

A list of wires can be checked and cannot be followed with a soldering iron in hand. The project needs a drawing that a person reads while connecting things, and that an assistant can look at. The reference arm has 17 wires, and nobody is there to move the boxes around.

## Decision

**Nothing new is written down.** The drawing comes from the wires and pins of the document, the same ones the checks use. A plan with wiring mistakes is drawn too: seeing them is the point.

**Components go in columns, by how many wires away from the supply they are.** A wire then joins two neighbouring columns or stays in its own, so it never has to go around a box. Each column is placed looking at the previous one, to keep wires straight.

**One wire is one line from end to end.** Several wires on one pin leave it side by side instead of sharing a stroke with a dot, as a schematic would do. They are different wires to cut and connect, often of different colours. Two wires may cross, and never run on top of each other.

**Every wire has a number**, in the order of the document, and a list says what it is. Written along the lines, colour, gauge and length would not fit.

**Grounds, and then supplies, are cut where the drawing is tangled**: when a gap between columns has more crossings than wires, and only if cutting removes some. Each end of a cut wire carries the number.

**One layout, two painters.** SVG for the page and for printing, and PNG for assistants, which cannot look at an SVG. The colour of a wire is chosen from a fixed table by its name, and every text is escaped, because names come from outside.

## Alternatives

- **Graphviz.** It would be one more program to install, and it does not know that a pin is a place on the side of a box or that a wire has its own colour.
- **Schematic symbols.** They say more to those who can read them. Most of these projects are bought modules, which have pins with names and no symbol.
- **A drawing of the real boards, as Fritzing does.** It needs a picture of every component.

## Consequences

- Wires are numbered in order, so taking one out changes the numbers after it. Labels go on the cables once the plan is settled.
- The drawing says what is joined, not where each cable goes in the machine.
- With dozens of components on one board it is long, and is read by scrolling.
- The font that comes with Pillow has few letters. In the PNG, accents it does not have are dropped and other alphabets become question marks. The SVG has no such limit.
