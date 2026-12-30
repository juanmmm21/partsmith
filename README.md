# partsmith

A workshop for 3D-printable parts that you talk to. Ask for a part, get it measured, previewed and ready to slice.

![The workshop with an ESP32 tray open: its measurements, the 3D view on the print bed and the checks it passed](docs/screenshots/workshop-light.png)

## What it is

You describe a part, or say which component has to go inside it, and an AI writes it as parametric [CadQuery](https://github.com/CadQuery/cadquery) code. partsmith builds that code in a sandbox, measures the solid that comes out and compares it with what was asked for. If a wall is too thin to print or the servo hits the frame, the report goes back to the AI and it tries again, up to three times. What you see at the end is a part with its report, a preview image, an STL and a STEP file.

A language model is good at writing a bracket and bad at knowing whether the bracket is right. So the model never judges its own work: a separate process measures the finished solid.

Because the part is code with named measurements, changing the width later is a slider. It does not need the AI at all.

There are three ways in, over the same engine:

- **A web page** to ask for parts, turn them around in 3D and adjust them, and to look over whole projects.
- **An MCP server**, so an assistant you already use can design parts for you, or plan a project made of several.
- **A command line** for ready-made parts and for scripts you write yourself.

You bring the AI: a Claude or OpenAI key, a model running on your computer, or your own assistant through MCP. Without any of them, the fifteen ready-made parts still work.

## How it works

```text
 request ──► your AI ──► script ──► build ──► solid ──► inspect ──► report ──► part
                ▲                  (sandbox)           (sandbox)      │
                └───────────────── what has to change ────────────────┘
```

A script has three pieces: `PARAMS`, the measurements someone may want to move; `build(p)`, which returns one solid; and `expect(p)`, which says what that solid must measure.

```python
import cadquery as cq

from partsmith.kit import screw

PARAMS = {
    "reach": {"value": 30.0, "min": 15.0, "max": 60.0, "step": 1.0, "label": "Reach"},
    "width": {"value": 16.0, "min": 12.0, "max": 40.0, "step": 1.0, "label": "Width"},
}


def build(p):
    bolt = screw("M4")
    side = [
        (0, 0),
        (p.reach, 0),
        (p.reach, 12),
        (p.reach - 5, 12),
        (p.reach - 5, 5),
        (5, 5),
        (5, 40),
        (0, 40),
    ]
    hook = cq.Workplane("XY").polyline(side).close().extrude(p.width)
    hole = cq.Workplane("YZ").center(28, p.width / 2).circle(bolt.clearance / 2).extrude(5)
    return hook.cut(hole)


def expect(p):
    return {"size": (p.reach, 40, p.width), "holes": [{"diameter": 4.5, "count": 1}]}
```

### What is checked

| Check | How |
| --- | --- |
| One closed solid | The shape is valid and is a single body |
| Size and holes | Measured on the solid and compared with `expect` |
| Components | The real volume of the component is placed in the part: it must not collide or float, and its screw holes must line up |
| Cables | In the part of a project: each cable, and the plug it already has, finds a way out from where it leaves its component |
| Screws | In the part of a project: each screw has its hole, with the right diameter, grips without hitting the bottom, and there is room for its head and a screwdriver |
| Print volume | Fits a Bambu Lab A1, 256 × 256 × 256 mm |
| Wall thickness | Rays cast through the mesh. Under 0.8 mm is an error |
| Overhangs | Faces past 45° and bridges over 25 mm are flagged as needing supports |
| Bed contact | Enough area on the bed to stay put |

Each problem carries the point where it happens, so the web page can pin it on the part.

These checks are geometry. They do not simulate loads, and they do not replace looking at the part in your slicer.

### The catalogue

The AI does not have to remember what an SG90 measures. Components and metric screws come with their dimensions and where each figure was taken from:

- **Boards:** Arduino Uno R3 and Nano, Raspberry Pi 4, 5, Zero 2 W and Pico, ESP32-DevKitC V4, D1 mini
- **Cameras:** ESP32-CAM, Raspberry Pi Camera Module 3
- **Sensors:** HC-SR04 (distance), HC-SR501 (motion), DHT11 and DHT22 (temperature and humidity)
- **Motors:** SG90 and MG996R servos, 28BYJ-48 and NEMA 17 steppers, TT gear motor
- **Screens:** 0.96 inch OLED, LCD 1602
- **Drivers:** L298N, PCA9685, a board with two relays
- **Other:** 400-point breadboard
- **Screws:** M2, M2.5, M3, M4 and M5, with clearance, pilot, insert, head and nut sizes

Some figures are not in any official drawing, or change between manufacturers. Those are marked as approximate, and the report tells you to measure your own unit before printing. A project can also bring its own components, and its measurements are the ones used if the catalogue has another with the same name.

### The sandbox

Code written by an AI is code from a stranger. Each script runs under [bubblewrap](https://github.com/containers/bubblewrap) with no network, none of your folders, no environment variables and no way to start other processes, and with limits on time, memory and output. A second process measures the result, so a script cannot write its own report.

If the sandbox is not available, partsmith refuses to run scripts and only the ready-made parts work. The reasoning is in [ADR 0002](docs/decisions/0002-sandbox-and-two-stages.md).

## Install

Linux on x86-64 or arm64, Python 3.12 or later, Node 22 or later to build the web page, and bubblewrap. To try Arduino sketches, also g++.

```bash
sudo apt install bubblewrap g++    # or your distribution's package

git clone https://github.com/juanmmm21/partsmith.git && cd partsmith
(cd web && npm ci && npm run build)
python3 -m venv .venv && .venv/bin/pip install .
.venv/bin/partsmith doctor
```

It takes about 2 GB, almost all of it the CAD library. `doctor` says whether the sandbox works on your computer and whether the web page is built. The commands below assume the environment is active (`source .venv/bin/activate`).

## Use

### Web

```bash
partsmith serve
```

It prints the address to open, `http://127.0.0.1:8760` unless you choose another.

Press **Connect your AI** to choose the service and paste a key. The key stays in that browser and travels with each design request. The server uses it and forgets it: it is never written to disk or to a log.

For a local model, any server with an OpenAI-compatible API works. Ollama's address is the default; set `PARTSMITH_LOCAL_URL` for another one.

To open it from other devices, listen on another address and name the computer: `partsmith serve --host 0.0.0.0 --allow-host my-computer`. There are no accounts, so anyone who can reach the page can see and delete parts and projects. Keep it on a network you trust.

<p>
  <img src="docs/screenshots/workshop-dark.png" alt="The same part in the dark theme" width="68%">
  <img src="docs/screenshots/workshop-phone.png" alt="The workshop on a phone" width="22%">
</p>

### From an assistant, over MCP

```bash
claude mcp add partsmith -- /path/to/partsmith/.venv/bin/partsmith mcp
```

Any MCP client that starts a local server works the same way. The assistant reads `partsmith_guide`, writes the script and sends it to `partsmith_make`, which answers with the report. Here the assistant is the AI, so no key is needed.

| Tool | What it does |
| --- | --- |
| `partsmith_guide` | How to write a part, with the catalogue |
| `partsmith_templates`, `partsmith_from_template` | The ready-made parts |
| `partsmith_make` | Build and measure a script, on its own or for a body of a project |
| `partsmith_adjust` | Change measurements of a part |
| `partsmith_parts`, `partsmith_part` | Parts made so far |
| `partsmith_preview` | The preview image |
| `partsmith_delete` | Delete a part and all its versions |

#### Planning a whole project

Ask your assistant for something with several parts and bought components, such as a camera that turns, a tank level sensor or a robot. It asks what only you know, chooses the components and keeps every decision in partsmith as one document with all its versions. You can change your mind later and see what that affects.

partsmith checks six things:

- **The document does not contradict itself.** Every name exists, every component is mounted somewhere, a wire goes to a pin that is there and a motor can turn as far as its joint needs.
- **It fits and it moves.** Components, parts and the room reserved for parts still to be designed are placed and moved through the travel of each joint, looking for collisions. The axis of each motor has to match its joint. If the project states a reach, it is measured.
- **It does not tip over.** With the weight of every part and component, it looks for the pose where the whole thing is closest to falling, with and without the load it lifts, and says how many degrees it can lean. Falling by itself is an error, and falling within 10° is a warning. What is clamped or screwed to something says so, and is not checked.
- **The wires join pins that go together.** Everything joined by wires, or inside a component, is looked at as one line. It finds short circuits, a 5 V signal on a 3.3 V pin, two supplies joined, components that get no power or do not share ground, and pins used twice by mistake. The voltages come from the datasheets in the project, and what they do not say is reported as not checked.
- **The wires are long enough.** For each wire between two mounted components, it finds the pose of the joints that takes its ends farthest apart. A wire that cannot reach is an error, and one that would be left tight is a warning. If nothing says where a pin is, it can be anywhere in its component, and the report says when that matters. The distance is a straight line, so a cable that goes round a part needs more.
- **The supply, the connectors and the wires carry the current.** What each component takes is followed back to its supply, so the first wire of a chain counts everything behind it. It finds a supply that is too small, a connector or a wire that is too thin, and long wires that leave too little voltage at the end. Motors are counted twice, at their rated load and stuck: the first has to fit, and the second is a warning.

Once there are wires, the project has a wiring diagram, drawn from the same pins and wires that are checked. Each component is a box with its pins, and each wire is one line with its own number, its colour and a thickness that follows its gauge. A list says where each number goes, and what to cut: colour, gauge and length. Where grounds or supplies would cover the drawing, they are cut short and carry the same number at both ends.

When it is time to make the part of a body, partsmith gives the assistant a brief: the room it has, each component with its screw holes and shaft, the screws, the joints and the cables, all in the frame the part is drawn in. The part is then measured against what the project says, wherever the script claims things are. If a component moves, or its screws or cables change later, the project says that its part has to be made again.

Screws say what they hold: a component, or the horn of the motor that moves the part. Before there is a part, partsmith checks that they suit the holes of the component. On the finished part it checks that each one finds its hole and that its length works out: enough thread in the plastic, the insert, the nut or the component, without reaching the bottom. A horn can be put on at any angle, so its holes are matched to the part turned as needed.

Cables need a way out. partsmith knows what each wire measures with its insulation, and which plug has to go through because it is already on the cable. In the finished part it searches for the widest path from the component to the outside, or to the other component, and measures it from end to end. A closed box, a hole that is too narrow for the wire, or one that lets the wire through but not its plug is an error. What it does not see is cables of different components sharing a hole, or how tightly they bend.

How tightly a component fits depends on the printer. Before a long print, partsmith can make a small part with the seat of one component three times, leaving 0.2, 0.3 and 0.4 mm on each side, with the holes of its screws and slots for its plugs. Marks on the edge tell them apart. You try the real component, say which one fits, and from then on the project uses that figure for that component.

The shopping list is counted from the project: components, screws with their nuts and hex keys, metres of each wire, grams of filament and the tools of each step. Your assistant looks for where to buy them and writes down the shop, the price and the day it saw it, because partsmith does not go online. From that it says how many packs to order, what they cost, what nobody has found yet, which prices are more than 30 days old, and what the total leaves out, such as shipping. What you already have is taken off, and a budget can be a goal.

The assembly steps are written by your assistant and checked by partsmith: nothing goes in before what holds it, each component has a straight way in past what is already there, and the screwdriver reaches the screws. Each step gets a drawing with the new things dark and the rest faded, its screws and its numbered wires. Before you plug anything in, there is a list of what to measure with a multimeter, worked out from the wiring. What it does not see is a component that has to be tilted or turned on its way in, whether your fingers fit, and where the cables go meanwhile.

If something moves with motors, partsmith weighs what hangs from each joint: the parts as they were measured, the components by their datasheets and the load you want to lift. It looks for the pose where that weight costs the motor most and compares it with what the motor can keep up, not with the figure it only reaches for a moment. Only weight standing still is counted, so speed, friction and pushes are not.

If there is a board to program, partsmith gives the program its pins and the travel of each joint in a file made from the wiring, so that moving a wire never means hunting for a number. Then it runs the program in the sandbox, on a simulated board where time does not have to be waited for, and watches it: which pins it drives, the angle it takes each joint to and whether it sends the machine to a pose where it hits itself. It works with Arduino sketches, the ESP32 included, and with MicroPython. The person's part, such as visiting its page or pressing a button, is written down in the project, and so is what each probe measures. The usual temperature and humidity probes (DS18B20, DHT11 and DHT22) and the usual screens (SSD1306, and the 1602 and 2004 LCD on I2C) are imitated too: you can read what the screen says before buying it, and you are told when a text does not fit, when it is never sent or when it has letters the screen cannot write. If it reads a probe, it also runs with none answering, as when a wire comes loose, and you are told if the program stops there or shows a false temperature. What does not happen in that test is not checked, and neither are the real libraries, the radio or the timing.

The **Projects** section of the web page shows the result: everything mounted, a slider for each joint with what its motor carries, the checks and the versions. Bought components are drawn dark, and the room kept for a part that does not exist yet is see-through. Choosing a collision puts the project in the pose where it happens. **Wiring** changes to the diagram, where choosing a problem lights up the wires it is about, and which can be saved as an SVG to print. **Shopping** is the list with its links and its total, and **Steps** is how to put it together. The files for the board are there to download. From there you can go back to an earlier version; for any other change, ask your assistant.

![A camera that turns, with its joint moved 35 degrees, the checks it passed and what nobody has checked](docs/screenshots/project-light.png)

![The wiring diagram of a robot arm with 17 numbered wires, and the ones a warning is about lit up](docs/screenshots/project-wiring.png)

![The shopping list of a robot arm: what to order from each shop, the total so far and two wires still to find](docs/screenshots/project-shopping.png)

![The step where the servo of a camera goes into its foot, drawn dark over the faded foot](docs/screenshots/project-steps.png)

| Tool | What it does |
| --- | --- |
| `partsmith_project_guide` | How to plan a project, with every field and an example |
| `partsmith_project_start`, `partsmith_project_change` | Start a project, or change it and check it again |
| `partsmith_projects`, `partsmith_project` | Projects kept so far, and one of them in any version |
| `partsmith_project_brief` | What the project has decided about the part of one body, before writing it |
| `partsmith_project_fit_test` | A small part to try how a component fits before printing the real one |
| `partsmith_project_restore` | Go back to an earlier version |
| `partsmith_project_preview` | A drawing of everything mounted, with the joints where you want them |
| `partsmith_project_wiring` | The wiring diagram, with the list of wires |
| `partsmith_project_shopping` | What to buy, how many of each, the total and what is still missing |
| `partsmith_project_manual` | How to put it together, step by step, and what to measure before plugging it in |
| `partsmith_project_step` | The drawing of one step |
| `partsmith_project_firmware` | The files for the board, and what the program did when it was tried |
| `partsmith_project_delete` | Delete a project and all its versions |

### Command line

```console
$ partsmith make standoff height=25
Standoff  7.4 × 7.4 × 25 mm  1 g
  ok    one closed solid
  ok    measures 7.4 × 7.4 × 25 mm, as the design says
  ok    1 × ⌀3.4 mm, as in the design
  ok    fits the Bambu Lab A1
  ok    the thinnest wall is 2 mm
  ok    prints without supports
  ok    0.3 cm² on the bed
```

It then prints the paths of the STL, the STEP file and the preview. `partsmith check hook.py reach=40` does the same with your own script, such as the hook above.

| Ready-made part | |
| --- | --- |
| `project-box`, `box-lid` | A box with a cable hole, and the lid that screws onto it. Give both the same length, width and wall |
| `esp32-tray`, `uno-plate`, `pi-plate` | An open case for an ESP32-DevKitC, and bases for an Arduino Uno and a Raspberry Pi 4 or 5 |
| `servo-bracket`, `stepper-bracket` | Hold an SG90 or a NEMA 17 |
| `camera-plate`, `lcd-frame`, `ultrasonic-mount` | Hold a Raspberry Pi camera, a 16 × 2 LCD or an HC-SR04 |
| `corner-bracket`, `standoff`, `cable-comb` | Join, separate and keep cables in order |
| `wall-hook`, `phone-stand` | For the house |

![Preview image of the servo bracket](docs/screenshots/preview-servo-bracket.png)

### From Python

```python
from partsmith.workshop import Workshop

workshop = Workshop()
part = workshop.make_from_template("servo-bracket", {})
print(part.report.printable, part.report.size)  # True (44.0, 34.0, 30.4)
stl = workshop.store.file(part.id, "stl")
```

### HTTP

| Route | |
| --- | --- |
| `GET /api/workshop` | Printer, templates, components and AI services |
| `GET /api/parts` · `POST /api/parts` | List parts · make a ready-made one |
| `GET /api/parts/{id}` · `DELETE /api/parts/{id}` | One part · delete it |
| `POST /api/parts/{id}/adjust` | Change measurements |
| `GET /api/parts/{id}/{stl,step,png,py}` | Its files |
| `GET /api/projects` | List projects |
| `GET /api/projects/{id}` · `DELETE /api/projects/{id}` | One project and its history · delete it |
| `GET /api/projects/{id}/{scene,review,png}` | What to draw, its checks and a drawing |
| `GET /api/projects/{id}/{wiring,svg}` | The wiring diagram with its list of wires · the same as a sheet to print |
| `POST /api/projects/{id}/restore` | Go back to a version |
| `POST /api/design` | Design with an AI. The key goes in the `X-Provider-Key` header |

The `GET` routes of one project take `?version=`; without it they use the latest.

`/api/design` answers with one JSON object per line, as things happen:

```json
{"step": "designing", "attempt": 1, "problems": [], "part": null}
{"step": "building", "attempt": 1, "problems": [], "part": null}
{"step": "fixing", "attempt": 1, "problems": ["a wall is 0.3 mm thick; below 0.8 mm it does not print"], "part": null}
{"step": "designing", "attempt": 2, "problems": [], "part": null}
```

The last line has the finished part in `part`, or an `error`.

## Where parts and projects are kept

In your user data folder, `~/.local/share/partsmith` on most systems, or wherever `PARTSMITH_HOME` points. Each part is a folder with its script, report and files, named after its content: asking twice for the same thing builds it once. Each project is a folder with one file per version.

## Layout

```text
src/partsmith/
  contract.py       reads PARAMS without running the script
  sandbox.py        the bubblewrap box
  stages/           what runs inside it: build, inspect, and the programs for boards
  inspection.py     the checks, with mesh.py, overhangs.py, screws.py and cables.py
  render.py         the preview image
  catalog.py        components and screws, with their sources
  kit.py            what a script may import
  templates/        the ready-made parts
  workshop.py       the engine: make, adjust, keep
  store.py          parts on disk
  guide.py          the instructions given to the AI
  project/          whole projects: the document, its versions and its checks
  arduino/          the simulated Arduino that sketches are compiled against
  designer.py       ask, build, correct
  providers.py      Claude, OpenAI-compatible and local models
  api.py  mcp.py  __main__.py
web/                the page: React and three.js
docs/decisions/     why it is built this way
```

## Development

```bash
pip install -e ".[dev]"
pytest -n auto
ruff check . && ruff format --check .
mypy --strict src/

cd web
npm test
npm run dev        # expects `partsmith serve` running next to it
```

No printer, AI key or network is needed to run the tests.

## Troubleshooting

- **`doctor` says bubblewrap cannot create user namespaces.** Ubuntu 24.04 and later block them for programs without an AppArmor profile. Add a profile for `/usr/bin/bwrap` with the `userns` permission, or set `kernel.apparmor_restrict_unprivileged_userns=0` if you accept that for the whole system. Inside a container, namespaces have to be allowed from outside.
- **"Port 8760 is already in use".** Another program has it, or partsmith is already running. Choose another one: `partsmith serve --port 8761`.
- **The page answers "Invalid host header".** It was opened with a name the server does not know. Start it with `--allow-host` and that name.
- **The local model does not appear in the list.** partsmith asks for `/models` at the address in `PARTSMITH_LOCAL_URL`. Check that the model server is running and that the address ends in `/v1`.
- **"The model ran out of room before finishing".** The instructions, the script, its corrections and any reasoning share one context, and Ollama may start with 4,096 tokens. Raise it, for example with `OLLAMA_CONTEXT_LENGTH=16384`.
- **A small local model does not get the part right.** Three attempts are often not enough for a model of around 4 billion parameters. Start from a ready-made part and move its sliders, or use a larger model.

## License

[MIT](LICENSE)
