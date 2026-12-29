"""El programa de la placa, ejecutado de verdad en la caja contra una placa simulada."""

from __future__ import annotations

import copy
import shutil
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import needs_sandbox
from partsmith.errors import ProjectError
from partsmith.models import Severity
from partsmith.project.firmware import Behaviour, _poses, check_firmware, firmware_files
from partsmith.project.models import Project, Stage
from partsmith.project.planner import Planner, read_project
from partsmith.workshop import Workshop
from test_api import client
from test_building import arm
from test_mcp import call
from test_planner import camera, figure, planner, wired_meter

__all__ = ["planner"]
ERROR, WARNING, NOTE = Severity.ERROR, Severity.WARNING, Severity.NOTE
needs_compiler = pytest.mark.skipif(shutil.which("g++") is None, reason="there is no g++ here")

PAN = """\
#include <ESP32Servo.h>
#include <WebServer.h>
#include "project.h"

Servo pan;
WebServer server(80);

void setup() {
  Serial.begin(115200);
  WiFi.begin("house", "secret");
  while (WiFi.status() != WL_CONNECTED) delay(100);
  pan.attach(PAN_SERVO_SIGNAL, 500, 2400);
  look(0);
  server.on("/pan", []() {
    look(server.arg("to").toFloat());
    server.send(200, "text/plain", "ok");
  });
  server.begin();
}

void look(float angle) { pan.writeMicroseconds(panCommand(angle)); }

void loop() {
  server.handleClient();
  delay(2);
}
"""

PAN_PYTHON = """\
from machine import Pin, PWM
import time
import project

pan = PWM(Pin(project.PAN_SERVO_SIGNAL), freq=50)
while True:
    for angle in range(-90, 91, 10):
        pan.duty_ns(project.pan_command(angle) * 1000)
        time.sleep_ms(50)
"""

SONAR = """\
from machine import Pin, time_pulse_us
import time
from project import SONAR_TRIG, SHIFTER_OUT

trig, echo = Pin(SONAR_TRIG, Pin.OUT), Pin(SHIFTER_OUT, Pin.IN)
while True:
    trig.on()
    time.sleep_us(10)
    trig.off()
    wide = time_pulse_us(echo, 1, 30000)
    print(None if wide < 0 else wide / 58)
    time.sleep(1)
"""

ARM = """\
#include <SCServo.h>
#include "project.h"

SMS_STS bus;

void go(int id, int steps) { bus.WritePosEx(id, steps, 1500, 50); }

void setup() {
  Serial.begin(115200);
  Serial1.begin(1000000, SERIAL_8N1, S1_DATA_RX, S1_DATA_TX);
  bus.pSerial = &Serial1;
  go(BASE_TURN_ID, baseTurnCommand(0));
  go(SHOULDER_ID, shoulderCommand(90));
  go(ELBOW_ID, elbowCommand(-45));
  go(WRIST_ID, wristCommand(-45));
  go(GRIPPER_ID, gripperCommand(30));
}

void loop() {
  if (Serial.available()) {
    String line = Serial.readStringUntil('\\n');
    float angle = line.substring(2).toFloat();
    if (line.startsWith("b ")) go(BASE_TURN_ID, baseTurnCommand(angle));
    if (line.startsWith("s ")) go(SHOULDER_ID, shoulderCommand(angle));
    if (line.startsWith("e ")) go(ELBOW_ID, elbowCommand(angle));
  }
  delay(10);
}
"""


def turning(source: str = PAN, *asked: str, language: str = "arduino") -> dict[str, Any]:
    """La cámara, con su servo a 1450 µs en el centro y 10 µs por grado, y visitas a su página."""
    document = camera()
    document["joints"][0]["drive"] = {"at_zero": 1450, "per_degree": figure(10)}
    visits = [
        {"at": second, "kind": "http", "value": f"/pan?to={angle}"}
        for second, angle in enumerate(asked, 1)
    ]
    document["firmware"] = {
        "board": "camera",
        "language": language,
        "source": source,
        "inputs": visits,
    }
    return document


def lifting(*lines: str) -> dict[str, Any]:
    document = arm()
    for number, joint in enumerate(document["joints"], 1):
        joint["drive"] = {"at_zero": 2048, "per_degree": figure(4096 / 360), "bus_id": number}
    for sheet in document["datasheets"]:
        if sheet["component"] == "servo-driver-esp32":
            for pin in sheet["pins"]:
                if pin["name"].endswith("DATA"):
                    pin["gpio"] = [18, 19]
    inputs = [{"at": at, "kind": "serial", "value": line} for at, line in enumerate(lines, 1)]
    document["firmware"] = {
        "board": "board",
        "language": "arduino",
        "source": ARM,
        "inputs": inputs,
    }
    return document


def measuring(source: str = SONAR) -> dict[str, Any]:
    return wired_meter() | {
        "firmware": {"board": "board", "language": "micropython", "source": source}
    }


def tried(document: dict[str, Any]) -> Behaviour:
    behaviour = check_firmware(Project.model_validate(document), lambda _: None)
    assert all(issue.stage is Stage.FIRMWARE for issue in behaviour.issues)
    return behaviour


def said(document: dict[str, Any], *severities: Severity) -> list[str]:
    wanted = severities or (ERROR, WARNING)
    return [issue.message for issue in tried(document).issues if issue.severity in wanted]


# --- lo que sale del proyecto --------------------------------------------------------------------


def test_pins_and_travels_come_from_the_project() -> None:
    sketch, header = firmware_files(Project.model_validate(turning()))
    assert (sketch.name, header.name) == ("sketch.ino", "project.h")
    assert "constexpr int PAN_SERVO_SIGNAL = 14;  // camera IO14" in header.text
    assert "constexpr float PAN_LOW = -90;" in header.text
    _, header = firmware_files(Project.model_validate(lifting()))
    for line in ("int S1_DATA_RX = 18;", "int S1_DATA_TX = 19;", "int SHOULDER_ID = 2;"):
        assert line in header.text
    main, module = firmware_files(Project.model_validate(measuring()))
    assert (main.name, module.name) == ("main.py", "project.py")
    space: dict[str, Any] = {}
    exec(module.text, space)
    assert (space["SONAR_TRIG"], space["SHIFTER_OUT"]) == (2, 3)


def test_a_command_never_leaves_the_travel() -> None:
    document = turning(PAN_PYTHON, language="micropython")
    space: dict[str, Any] = {}
    exec(firmware_files(Project.model_validate(document))[1].text, space)
    assert [space["pan_command"](a) for a in (-500, -90, 0, 45, 500)] == [
        550,
        550,
        1450,
        1900,
        2350,
    ]
    document["joints"][0]["drive"]["reversed"] = True
    exec(firmware_files(Project.model_validate(document))[1].text, space)
    assert [space["pan_command"](a) for a in (-90, 0, 90)] == [2350, 1450, 550]


def test_what_does_not_make_sense_is_refused() -> None:
    for change, text in (
        ({"at": 1, "kind": "level", "value": "1"}, "need the pin they are read on"),
        ({"at": 1, "kind": "http", "value": "/", "pin": "IO14"}, "the rest, none"),
        ({"at": 1, "kind": "level", "value": "on", "pin": "IO14"}, "is a number"),
        ({"at": 1, "kind": "analog", "value": "3.3", "pin": "IO14"}, "goes from 0 to 1"),
    ):
        document = turning()
        document["firmware"]["inputs"] = [change]
        with pytest.raises(ProjectError, match=text):
            read_project(document)
    loose = turning()
    loose["joints"][0]["drive"]["per_degree"] = figure(-10)
    with pytest.raises(ProjectError, match="use `reversed`"):
        read_project(loose)
    twins = lifting()
    twins["joints"][1]["drive"]["bus_id"] = 1
    ghost = turning()
    ghost["firmware"]["inputs"] = [{"at": 1, "kind": "level", "value": "1", "pin": "IO99"}]
    # Lo que hizo una IA de verdad: el nombre del componente en vez del de su unidad.
    named = turning()
    named["firmware"]["board"] = "esp32-cam"
    with pytest.raises(ProjectError, match=r"of its component: camera\. Fix that before"):
        firmware_files(Project.model_validate(named))
    named["firmware"]["board"] = "nothing"
    named["firmware"]["inputs"] = [{"at": 1, "kind": "level", "value": "1", "pin": "IO99"}]
    named["joints"][0]["actuator"] = "ghost"
    with pytest.raises(ProjectError, match=r"in the project \(and 1 more\)"):
        firmware_files(Project.model_validate(named))
    for document in (twins, ghost):
        with pytest.raises(ProjectError, match="contradicts itself"):
            firmware_files(Project.model_validate(document))
    with pytest.raises(ProjectError, match="no firmware yet"):
        firmware_files(Project.model_validate(camera()))


# --- los tres proyectos --------------------------------------------------------------------------


@needs_sandbox
@needs_compiler
def test_a_page_turns_the_camera() -> None:
    behaviour = tried(turning(PAN, "-120", "45", "300"))
    assert behaviour.counted
    assert [issue.severity for issue in behaviour.issues] == [NOTE]
    (pan,) = behaviour.moves
    assert (pan.lowest, pan.highest) == (-90, 90)


@needs_sandbox
def test_a_tank_meter_in_micropython() -> None:
    behaviour = tried(measuring())
    assert behaviour.counted
    assert [issue.severity for issue in behaviour.issues] == [NOTE]


@needs_sandbox
@needs_compiler
def test_an_arm_on_a_serial_bus() -> None:
    behaviour = tried(lifting("b 90", "s 45", "e 30"))
    assert behaviour.counted, behaviour.issues
    assert [issue.severity for issue in behaviour.issues] == [NOTE]
    moves = {one.joint: (one.lowest, one.highest) for one in behaviour.moves}
    assert moves["base-turn"] == (0, pytest.approx(90, abs=0.1))
    assert moves["shoulder"] == (pytest.approx(45, abs=0.1), pytest.approx(90, abs=0.1))


@needs_sandbox
@needs_compiler
def test_a_pose_where_the_arm_hits_itself() -> None:
    """Cada ángulo es bueno por separado: lo malo es la postura."""
    behaviour = tried(lifting("b 148", "s -18"))
    (issue,) = [one for one in behaviour.issues if one.severity is ERROR]
    assert "sends it to a pose where" in issue.message
    assert "hit each other" in issue.message
    assert issue.angles["shoulder"] == pytest.approx(-18, abs=0.1)


# --- lo que está mal -----------------------------------------------------------------------------


@needs_sandbox
def test_an_angle_past_the_travel() -> None:
    source = PAN_PYTHON.replace("91", "131").replace(
        "project.pan_command(angle)", "(1450 + angle * 10)"
    )
    document = turning(source, language="micropython")
    (message,) = said(document, ERROR)
    assert "takes pan to 130°" in message
    assert "it only goes to 90°" in message
    document["joints"][0]["drive"]["reversed"] = True
    (message,) = said(document, ERROR)
    assert "takes pan to -130°" in message
    assert "it only goes to -90°" in message


@needs_sandbox
@pytest.mark.parametrize(
    ("change", "severity", "text"),
    [
        (("project.PAN_SERVO_SIGNAL", "12"), WARNING, "uses GPIO 12, and no wire goes there"),
        (("range(", "rang("), ERROR, "the firmware fails at line 7: NameError"),
        (("import time", "import time, numpy"), WARNING, "does not imitate numpy (line 2)"),
        (("time.sleep_ms", "time.nap"), WARNING, "is not checked: partsmith does not imitate"),
        (("while True:", "while True"), ERROR, "fails at line 6"),
        (("time.sleep_ms(50)", "\n        while True: pass"), ERROR, "gets stuck in a loop"),
        (("pan.duty_ns", "print"), WARNING, "never moves pan"),
    ],
)
def test_a_program_that_is_wrong(change: tuple[str, str], severity: Severity, text: str) -> None:
    behaviour = tried(turning(PAN_PYTHON.replace(*change), language="micropython"))
    assert not behaviour.counted
    assert any(text in one.message for one in behaviour.issues if one.severity is severity), (
        behaviour.issues
    )


@needs_sandbox
@needs_compiler
@pytest.mark.parametrize(
    ("change", "severity", "text"),
    [
        (("look(0);", "look(0)"), ERROR, "the firmware fails at line 13: expected"),
        (("ESP32Servo.h", "Stepper.h"), WARNING, "Stepper.h: No such file or directory (line 1)"),
        (("delay(2);", "touchRead(4);"), WARNING, "'touchRead' was not declared"),
        (("delay(2);", "while (true) {}"), ERROR, "gets stuck in a loop"),
        (("delay(2);", "*(int *)0 = 1;"), ERROR, "stops halfway"),
        (
            ("Servo pan;", "Servo pan;\nvoid extra();\nstruct T { T() { extra(); } } t;"),
            ERROR,
            "extra is used but never written",
        ),
        (("void look(float", "void lok(float"), WARNING, "'look' was not declared in this scope"),
        (("/pan", "/turn"), WARNING, "has nothing at /pan"),
    ],
)
def test_a_sketch_that_is_wrong(change: tuple[str, str], severity: Severity, text: str) -> None:
    behaviour = tried(turning(PAN.replace(*change), "30"))
    found = [one.message for one in behaviour.issues if one.severity is severity]
    assert any(text in message.replace("‘", "'").replace("’", "'") for message in found), (
        behaviour.issues
    )


@needs_sandbox
def test_sending_where_another_already_sends() -> None:
    (message,) = said(measuring(SONAR.replace("Pin.IN", "Pin.OUT")), ERROR)
    assert "sends on board GP3, where shifter out already sends: that is a short circuit" in message
    document = measuring(SONAR.replace("Pin.IN", "Pin.OUT"))
    pico = next(s for s in document["datasheets"] if s["component"] == "raspberry-pi-pico")
    next(pin for pin in pico["pins"] if pin["name"] == "GP3")["role"] = "input"
    assert any("which can only read" in message for message in said(document, ERROR))


@needs_sandbox
@needs_compiler
def test_a_servo_nobody_has() -> None:
    document = lifting()
    document["firmware"]["source"] = ARM.replace("go(WRIST_ID", "go(9")
    messages = said(document)
    assert any("no joint has as its `bus_id`: 9" in message for message in messages)
    assert any("never moves wrist" in message for message in messages)


@needs_sandbox
def test_what_cannot_be_judged_is_said() -> None:
    document = turning(
        PAN_PYTHON.replace("project.pan_command(angle)", "1500"), language="micropython"
    )
    document["joints"][0].pop("drive")
    behaviour = tried(document)
    assert not behaviour.counted
    assert any("limits are not checked: pan. Put it in `drive`" in m for m in said(document))
    document = measuring()
    pico = next(s for s in document["datasheets"] if s["component"] == "raspberry-pi-pico")
    next(pin for pin in pico["pins"] if pin["name"] == "GP2")["name"] = "TRIGGER"
    next(wire for wire in document["wires"] if wire["id"] == "trigger")["start"]["pin"] = "TRIGGER"
    document["firmware"]["source"] = SONAR.replace("SONAR_TRIG, ", "").replace("SONAR_TRIG", "2")
    assert not tried(document).counted
    assert any("board TRIGGER. Put it in `gpio`" in message for message in said(document))


@needs_sandbox
def test_the_extremes_of_what_it_reads_are_tried() -> None:
    """Con la entrada a medias va bien; en un extremo, se sale."""
    source = (
        "from machine import ADC, Pin, PWM\nimport time, project\n"
        "pan, knob = PWM(Pin(project.PAN_SERVO_SIGNAL), freq=50), ADC(Pin(33))\n"
        "while True:\n    pan.duty_ns(int(450 + knob.read_u16() / 65535 * 2000) * 1000)\n"
        "    time.sleep(1)\n"
    )
    messages = said(turning(source, language="micropython"), ERROR)
    assert len(messages) == 2
    assert (
        "takes pan to -100°, 0.0 s after starting and with everything it reads at its lowest"
        in (messages[0])
    )
    assert "at its highest" in messages[1]


@needs_sandbox
def test_time_inputs_and_interrupts_are_simulated() -> None:
    """Un temporizador y un botón mueven la cámara sin que el programa haga nada más."""
    source = (
        "from machine import Pin, PWM, Timer\nimport project\n"
        "pan = PWM(Pin(project.PAN_SERVO_SIGNAL), freq=50)\n"
        "def look(angle): pan.duty_ns(project.pan_command(angle) * 1000)\n"
        "Timer(0).init(mode=Timer.ONE_SHOT, period=3000, callback=lambda t: look(20))\n"
        "Pin(33, Pin.IN, Pin.PULL_UP).irq(lambda pin: look(-40), Pin.IRQ_FALLING)\n"
    )
    document = turning(source, language="micropython")
    board = next(sheet for sheet in document["datasheets"] if sheet["component"] == "esp32-cam")
    board["pins"].append({"name": "IO33", "role": "bidirectional"})
    document["firmware"]["inputs"] = [
        {"at": 1, "kind": "level", "value": "1", "pin": "IO33"},
        {"at": 2, "kind": "level", "value": "0", "pin": "IO33"},
    ]
    (pan,) = tried(document).moves
    assert (pan.lowest, pan.highest) == (-40, 20)


@needs_sandbox
@needs_compiler
def test_the_program_is_in_the_box(tmp_path: Any) -> None:
    """Un programa que intenta leer el equipo no encuentra nada, compilado o no."""
    secret = tmp_path / "secret.txt"
    secret.write_text("keys")
    peek = f'  if (FILE *f = fopen("{secret}", "r")) pan.writeMicroseconds(100);\n'
    behaviour = tried(turning(PAN.replace("  look(0);\n", "  look(0);\n" + peek)))
    assert [(one.lowest, one.highest) for one in behaviour.moves] == [(0, 0)]
    # Ni al compilar: incluir un fichero de fuera falla porque no está.
    messages = said(turning(f'#include "{secret}"\n' + PAN))
    assert "No such file" in messages[0]
    source = f"open({str(secret)!r})\n" + PAN_PYTHON
    assert "FileNotFoundError" in said(turning(source, language="micropython"), ERROR)[0]


@needs_sandbox
def test_a_servo_without_pulses_is_not_at_an_angle() -> None:
    """Dejar de mandarle no es mandarlo a un extremo."""
    source = PAN_PYTHON.replace("while True:", "for _ in range(2):") + "pan.deinit()\n"
    assert said(turning(source, language="micropython")) == []


@needs_sandbox
@needs_compiler
def test_orders_of_one_movement_are_one_pose() -> None:
    """Pasar por una postura mala mientras se dicen los cinco ángulos no es quedarse en ella."""
    document = lifting()
    # Con la base a 148° y el hombro a -18° se tocan; aquí nunca están así a la vez.
    document["firmware"]["source"] = ARM.replace("baseTurnCommand(0)", "baseTurnCommand(148)")
    source = document["firmware"]["source"]
    turn = "go(SHOULDER_ID, shoulderCommand(-18)); go(BASE_TURN_ID, baseTurnCommand(0));"
    document["firmware"]["source"] = source.replace("void loop() {", "void loop() { " + turn)
    assert said(document, ERROR) == []
    slow = turn.replace("; go(BASE", "; delay(200); go(BASE")
    document["firmware"]["source"] = source.replace("void loop() {", "void loop() { " + slow)
    assert "sends it to a pose where" in said(document, ERROR)[0]


def test_which_poses_an_order_is() -> None:
    """Órdenes seguidas son una postura; con una pausa, dos; y en cada mundo se empieza de cero."""
    asked = {
        "a": [(10.0, 0, "low"), (-20.0, 0, "low"), (30.0, 500, "low"), (5.0, 0, "high")],
        "b": [(1.0, 40, "low")],
    }
    assert _poses(asked) == [{"a": 5.0}, {"a": -20.0, "b": 1.0}, {"a": 30.0, "b": 1.0}]
    # Y el mundo que va después no hereda lo del anterior.
    assert _poses({"a": [(1.0, 0, "x")], "b": [(2.0, 0, "y")]}) == [{"a": 1.0}, {"b": 2.0}]


@needs_sandbox
@needs_compiler
def test_the_two_numbers_of_a_shared_line() -> None:
    """La placa recibe por un número y envía por otro: que los servos contesten no es un choque."""
    document = lifting()
    servo = next(sheet for sheet in document["datasheets"] if sheet["component"] == "st3215")
    next(pin for pin in servo["pins"] if pin["name"] == "A DATA")["role"] = "output"
    assert not any("short circuit" in message for message in said(document, ERROR))


@needs_sandbox
def test_a_wire_the_program_forgets() -> None:
    source = "from project import SONAR_TRIG\nfrom machine import Pin\nPin(SONAR_TRIG, Pin.OUT)\n"
    (message,) = said(measuring(source))
    assert "wired and in the test the firmware never uses them: board GP3" in message


@needs_sandbox
@needs_compiler
def test_when_an_input_arrives() -> None:
    document = turning(PAN.replace("panCommand(angle)", "1450 + angle * 10"), "10", "95")
    (message,) = said(document, ERROR)
    assert "takes pan to 95°, 2.0 s after starting and with the inputs of the project" in message


# --- por las tres puertas ------------------------------------------------------------------------


@needs_sandbox
def test_it_is_part_of_the_review(planner: Planner, workshop: Workshop) -> None:
    good = turning(PAN_PYTHON, language="micropython")
    assert Stage.FIRMWARE in planner.start(good).review.checked
    bad = copy.deepcopy(good)
    bad["firmware"]["source"] = PAN_PYTHON.replace("range(", "rang(")
    failed = planner.start(bad).review
    assert not failed.ok
    assert Stage.FIRMWARE in failed.not_checked
    (started,) = call(workshop, ("partsmith_project_start", {"document": good}))
    identifier = started.structured_content["id"]
    (board,) = call(workshop, ("partsmith_project_firmware", {"project_id": identifier}))
    assert [one["name"] for one in board.structured_content["files"]] == ["main.py", "project.py"]
    assert board.structured_content["moves"] == [{"joint": "pan", "lowest": -90, "highest": 90}]
    web: TestClient = client(workshop)
    assert web.get(f"/api/projects/{identifier}").json()["programmed"]
    module = web.get(f"/api/projects/{identifier}/firmware/project.py")
    assert "PAN_SERVO_SIGNAL = 14" in module.text
    assert 'filename="project.py"' in module.headers["content-disposition"]
    assert web.get(f"/api/projects/{identifier}/firmware/other.py").status_code == 404
    assert web.get(f"/api/projects/{identifier}/firmware").json()["files"][0]["name"] == "main.py"
