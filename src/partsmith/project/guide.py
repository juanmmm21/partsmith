"""Cómo se planifica un proyecto, contado para el asistente que lo hace.

Los campos salen de los tipos y el ejemplo es un proyecto que pasa los tests: no se quedan viejos.
"""

from __future__ import annotations

from importlib.resources import files
from typing import Any

from partsmith.guide import catalogue
from partsmith.project.models import Project

_PLANNING = """\
# Planning a project with partsmith

A project is one document with every decision: what the person wants, the components, how they are
mounted, wired and put together. You decide and look things up; partsmith keeps every version and
checks what can be calculated. It works for anything made of printed parts and bought components,
with or without motors.

## In this order
1. **Ask only what the person alone knows**, four questions at most and in one go: what it is for and
   where it will be, a size or load that matters, what they already have, a budget. Do not ask
   about things you can decide, such as a pin or a screw. Put them in `questions`, with the
   answer you will assume in `fallback`. Leave `fallback` empty only if going on makes no sense.
2. **Start the project** with title, `request` (their words), goals and questions. Goals carry a
   number. Set `assumed` when the number is yours.
3. **Choose the components.** Use the catalogue below when it fits. Otherwise describe your own in
   `components`, from its drawing. Look for the datasheet: `source` says where each figure comes
   from. `trust` is `datasheet` only if you read it there, `measured` if the person measured it, and
   `typical` for anything else. Never invent a figure. Draw a component centred in X and Y,
   with its lowest point at z = 0, pins included. Measurements that are `typical` also need `approximate`: what may differ, for the person to measure.
4. **Mount it.** Each body is what moves together. Before a part exists, reserve its room with boxes
   and cylinders in `space`. Fix every error, then look at the preview.
   Everything printed is a body of the project, also what stands apart from the rest: then it gets
   into the filament, the steps and the checks. Join it with a `fixed` joint, where it would be.
   A lid or a tray stays on because of something: say its screws, or in its step how it is held.
   If it has motors, `motors` says what the weight asks of each one in its worst pose, and what it can
   keep up. Do it again once the parts exist: until then their plastic is a guess.
   `standing` says how far it can lean before it tips over, in its worst pose, standing on its lowest
   points. If something holds it to a table, a wall or a ceiling, say what in `anchored` of that body:
   without it, it has to stand by itself.
5. **Make the parts** one body at a time. First decide how it will be printed: `part_rotate` is the
   turn that takes the printed part to its place in the body. List its screws in `fasteners`, each
   with the `unit` it holds, or the `joint` whose horn it goes to. Then read partsmith_project_brief,
   which has the room, the components, the screws, the shafts and the cables in the frame your script
   draws in. In the script, `mounted("unit-id")`, `room()` and `drill("unit-or-joint-id")` from
   partsmith.kit are already in that frame.
   Call partsmith_make with `project_id` and `body_id`: the part is measured against what the body
   holds, where the project puts it, whatever the script says. It also needs a way out for each cable,
   so wire the body (step 6) before making its part. Send its `put_in_project` as the
   `put` of partsmith_project_change. If you move a component, or change its
   screws or cables later, make the part again.
6. **Wire it.** List in the datasheets every pin you use, with its voltages, and then one wire per
   conductor, including the supply and every ground. Nothing is checked until there is one wire.
   Give `max_ma` for the supply and each connector, and `peak_ma` for whatever takes current: the
   supply and the gauge of each wire are checked against them once no wire is wrong.
   `length` is compared with how far apart its ends get along the travel of the joints. Wires that
   cross a joint need slack: when a warning says one may be short, look up where its pins are and
   put it in `place`, or make the wire longer. Give every wire its `colour`: it is drawn with it.
   Then look at partsmith_project_wiring and show it: each wire has a number, to label them with.
7. **Shop.** Read partsmith_project_shopping: it counts components, screws, nuts, wire, filament and
   tools from the project, so never count them yourself. Ask what the person already has and put it
   in `owned`. For the rest, add `offers` from pages you have opened, with the price and date you saw
   there: never a remembered price or a made-up address. `covers` says what one pack brings, by the
   `id` of each need. Show the list with its links, the total and what it leaves out.
8. **Put it together.** Write the `steps` in the order somebody would follow with the parts on the
   table. `uses` names the bodies, units and wires that go in at that step, each one only once; the
   screws are worked out. `text` says how, for a person who has never done it, and `tools` what they
   need. partsmith checks that nothing goes in before what holds it, that there is a way in past what
   is already there, and that the screwdriver reaches the screws. Look at each
   partsmith_project_step. Then write the `trials`, the first ones without power: start from the
   `first_checks` of partsmith_project_manual.
9. **Program the board**, if there is one. Put the program in `firmware`, for `arduino` (it also covers
   the ESP32) or `micropython`; `board` is the `id` of the unit, not of its component. Never write a pin or an angle limit in it: include `project.h`, or
   `import project`, which partsmith makes from the wiring and the joints. It has a constant per
   wired pin (`PAN_SERVO_SIGNAL`), the travel of each joint (`PAN_LOW`, `PAN_HIGH`) and, for each
   joint with `drive`, a function that turns an angle into what its servo is sent and never leaves
   the travel: `panCommand(30)` in Arduino, `project.pan_command(30)` in MicroPython.
   partsmith runs it on a simulated board for ten seconds after the last of its `inputs`: write
   there what the person would do, so that every joint moves and every pin is used. The value of an
   `analog` input goes from 0 to 1, the one of a `pulse` is in microseconds, and `temperature` and
   `humidity` are the degrees and the percentage that the probe on that pin measures. Then read
   partsmith_project_firmware, which has the files to give the person and what the screen says:
   read it as they would.
   In Arduino it imitates Servo, ESP32Servo, SCServo, Wire, SPI, WiFi, WebServer, OneWire,
   DallasTemperature, DHT (the one by Adafruit), Adafruit_GFX, Adafruit_SSD1306 and
   LiquidCrystal_I2C; in MicroPython, `machine`, `time`, `onewire`, `ds18x20`, `dht`, `ssd1306` and
   `i2c_lcd`. Another library is not an error, but
   then nothing is checked, and neither are two probes on one pin. Tell the person which ones to
   install: Arduino brings none of the probes or screens, and MicroPython lacks `ssd1306` and
   `i2c_lcd` with its `lcd_api`. An LCD writes its degree sign with the character 223.
   With a probe it also runs with none answering, as when a wire comes loose. Say so on the screen, and
   decide what is left on: a heater that takes -127 °C for a reading never turns off.

Send small changes with partsmith_project_change instead of the whole document.

## What to tell the person
- `not_checked` lists what partsmith does not check yet. Say so: nobody has verified it.
- Say which goals and answers were assumed, and what they have to measure before printing.
- Never say that it will work. Say what was checked.

## Limits
Low voltage only, from a bought power supply. No mains wiring and no home-made lithium packs.

## Conventions
- Millimetres, grams, degrees, N·m, volts and mA. Identifiers are short, in lower case with hyphens.
- `rotate` turns about X, then Y, then Z, around fixed axes through the origin of the thing, which is
  then moved to `at`. `holds` places a component this way inside its body.
- Boxes and cylinders are centred in X and Y on `at` and start at its z. They are not rotated.
- A joint puts the origin of the child at `at`, in the frame of the parent, and turns it around `axis`
  through that point. At 0° both frames are parallel. Angles follow the right-hand rule.
- Bodies form one tree with a single base. A `fixed` joint has no range and no actuator.
- The motor of a joint is held by either body. Its `shaft` has to lie on the axis, and it has to
  touch the other body.
- `into` is where the screw grips: `plastic` (straight into the part), an `insert` or a `nut` in the
  part, or `component` when the thread is in the component. `length` is without the head.
- The screws of a horn go in the body that is screwed to it, not in the one that carries the motor.
  A horn can be put on at any angle: its holes are matched to the part turned as needed.
- A hole of a component is plain unless it has a `thread`, with its `depth`. `z` is the height of the
  face where the screw goes in (`mount_z` without it) and `side`, where that face looks. `horn` has
  the holes that turn with the shaft. Horns that come loose in a bag differ: measure them.
- Touching is fine. Overlapping is not, except a component inside the `space` of its own body.
- `tip` is the point the machine works with. With `"measure": "reach"`, a goal is compared with the
  distance from the axis of `measured_from` to that point. With `"measure": "payload"` and `least` in
  g or kg, that weight hangs from the tip when the motors are checked.
- `up` is the way up seen from the base body, `[0, 0, 1]` unless it hangs on a wall or a ceiling.
- `anchored` says what holds a body where it is, such as "two screws into the wall". Whether that is
  strong enough is not checked: tell the person.
- `drive` says what the servo of a joint is sent: `at_zero` for 0°, which depends on how the horn is put
  on, and `per_degree` more for each degree. They are microseconds for a servo with pulses. On a
  serial bus they are steps, and `bus_id` is its number.
- `gpio` is the number a program knows a pin by, when its name does not have it (`IO14`, `GP2` and `A0`
  do). With two, the first one receives and the second one sends.
- `rated_torque` is what a motor can keep up; `stall_torque`, what it gives for a moment. If the
  datasheet has only the second, leave the first out: a third of it is counted.
- `low_volts` and `high_volts` are what a `power-out` or `output` pin gives, and what any other pin
  takes: for an input, what it reads as high and the most it stands. `drives_volts` is what a
  `bidirectional` pin gives when it sends.
- `pwm` on an input means it needs PWM; on other pins, that they can give it. `analog` on an output
  means its signal is analog; on other pins, that they can read one.
- `max_ma` is the most that can pass through a pin: what a supply gives or its connector stands.
- `peak_ma` is the most a component takes by itself, without what hangs from its outputs; for a motor,
  stalled. `rated_ma` is what it takes at its rated torque. If a component has several supply pins,
  such as logic and motors, say what each one takes in `draws_ma`.
- `efficiency` goes on the output of a switching converter, from 0 to 1. Without it, it is counted as
  a linear regulator.
- `place` is where the wire leaves the component, in the frame of its measurements, with its source.
  Without it, the pin may be anywhere in the component.
- `outer_mm` is the diameter of a wire with its insulation. Without it, a common wire of that gauge is
  counted.
- `plugs` are the plugs a cable already has when it is threaded: `size` is width, thickness and length,
  the last one along the cable. An end names its `plug`, and `attached` means that the cable does not
  come off that component, like the lead of a servo. Leave `plug` out if you crimp or solder that end
  after threading it: then only the wire has to fit through the part.
- `tried` is how a bought component fits on the person's printer: `gap` is the room to leave on each
  side, and `holes` how much wider its screw holes had to be. It only holds what they say after trying
  the part of `partsmith_project_fit_test`, never a guess. Offer that part before a long print.
- `covers` counts in the unit of the need: pieces, metres of wire or grams of filament. Without `buy`,
  partsmith orders as many as needed. If two offers cover the same, the first one is bought and the
  other stays as the alternative; to split between both, set `buy`.
- A goal with `"measure": "cost"` is a budget: `most`, with the currency as its `unit`.
- `bus` marks a pin made to share its line, as in I2C, SPI or a servo chain.
- `through` names another pin of the same component joined to it inside, with nothing in between: the
  output of a servo chain, a 5 V pin that comes straight from the USB port, or a switch.
- `passive` is a terminal that neither feeds nor sends: resistors, buttons, a bare motor or pump. What
  is behind one without `through` is not checked.
- `loose` units, such as a power brick on the floor, are held by nothing.
"""


def planning_guide() -> str:
    example = files("partsmith.project").joinpath("example.json").read_text(encoding="utf-8")
    return (
        f"{_PLANNING}\n## Fields\n`*` is required.\n\n{_fields()}\n\n"
        f"## Catalogue\n{catalogue()}\n\n## A complete example\n```json\n{example}```\n"
    )


def _fields() -> str:
    schema = Project.model_json_schema()
    models = {"Project": schema, **schema["$defs"]}
    return "\n".join(_describe(name, model) for name, model in models.items())


def _describe(name: str, model: dict[str, Any]) -> str:
    if "enum" in model:
        return f"- {name}: {' | '.join(map(str, model['enum']))}"
    required = model.get("required", [])
    fields = (
        f"{field}{'*' if field in required else ''} {_type(spec)}"
        for field, spec in model["properties"].items()
    )
    return f"- {name}: {', '.join(fields)}"


def _type(spec: dict[str, Any]) -> str:
    if "$ref" in spec:
        return str(spec["$ref"]).rsplit("/", 1)[-1]
    if "const" in spec:
        return f'"{spec["const"]}"'
    if "enum" in spec:
        return " | ".join(f'"{value}"' for value in spec["enum"])
    options = spec.get("anyOf") or spec.get("oneOf")
    if options:
        return " or ".join(dict.fromkeys(_type(option) for option in options))
    if spec.get("type") == "array":
        if "prefixItems" in spec:
            return f"[{', '.join(_type(item) for item in spec['prefixItems'])}]"
        return f"list of ({_type(spec['items'])})"
    return str(spec.get("type", "any"))
