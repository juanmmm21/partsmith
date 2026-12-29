# 0012. Screws say what they hold, and the part is measured with them

## Context

A body listed its screws by thread, length and number, and nothing compared them with anything. A part could pass with no holes for them. A component with nothing in front of its screw holes only got a warning. The holes in the horn of a motor, which is where a moving part is bolted, were not described at all.

## Decision

**A fastener names a unit of its body, or a joint.** With a joint, the screws go to the horn of its motor, and they are listed in the body bolted to that horn. Where the holes are is derived from the component and its placement. Naming nothing is allowed, and the report says those screws are not checked.

**A component can say more about its holes.** By default a hole is plain and as deep as the volumes of the component around it. It can also have a thread with its depth, a face of its own and a side it opens to. `horn` lists the holes that turn with the shaft.

**A screw is followed from the seat of its head.** Either it crosses the component and grips in the part (plastic, an insert, or a nut behind it), or it crosses the part and grips in the component. In each case the part is measured, never what the script says: a round hole on the same axis, its diameter, how much thread grips, whether the tip reaches the bottom, and room for the head and the nut. The screw must not run into another component of the body.

**A horn is matched at any angle.** It is fitted on its splines by hand, so the check looks for the angle at which its holes face those of the part. A servo with a horn on each side has two, and each is matched on its own.

**Errors and warnings.** Fewer good holes than screws is an error, so the part is not offered to the project. Little thread in plastic, or a part in the way of the screwdriver, is a warning.

**The limits.** Guides for screws in moulded plastic ask for 2 to 2.5 diameters of thread ([Plastite Screw Guide](https://www.jcfasteners.com/wp-content/uploads/2020/01/Plastite-Screw-Guide.pdf)), so less than 2 is a warning. The other limits are our own: an error under 1 diameter in plastic or an insert, and under half a diameter in the thread of a component. None has been tried on a printed part.

**`drill()` cuts what is measured.** The script can ask for the holes of a unit or a joint, with the way in for the head and the screwdriver. It is a help: the inspection does not use it.

## Alternatives

- **Write the position of each screw.** It would be a second copy of what the component and its placement already say.
- **Keep the hole pattern of common horns in the catalogue.** The drawing of the SG90 does not give it, and its bag brings several. The report asks to measure it.

## Consequences

- The arm used in the tests shows it is worth it: with a 4 mm plate, the heads of the screws in the turntable run into the shoulder servo.
- The axis of a measured hole is now kept with five decimals. With two, a slanted hole was off by tenths of a millimetre.
- Not checked: whether the pocket of a nut stops it from turning, screws between two printed parts, washers, strength, and the order in which things have to be screwed.
