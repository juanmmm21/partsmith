"""La lista de la compra: que cuente bien, que diga lo que falta y que no se invente nada."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from partsmith.catalog import HEX_KEYS, SCREWS
from partsmith.models import Severity
from partsmith.project.models import Project, Stage
from partsmith.project.planner import Planner
from partsmith.project.shopping import OLD_DAYS, ShoppingList, shopping
from partsmith.workshop import Workshop
from test_mcp import call
from test_planner import camera, wired_meter
from test_robot_arm import ARM

TODAY = date(2026, 12, 29)
SAID = "nobody has said where these come from"


def arm() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(ARM.read_text(encoding="utf-8"))
    return document


def offer(name: str, price: str, **covers: float) -> dict[str, Any]:
    """`covers` usa `__` por los dos puntos y `_` por el guion: `wire__16_red=5`."""
    return {
        "item": name,
        "shop": "A shop",
        "url": f"https://example.com/{name}",
        "price": price,
        "currency": "EUR",
        "covers": [
            {"need": need.replace("__", ":").replace("_", "-"), "amount": amount}
            for need, amount in covers.items()
        ],
        "seen": "2026-12-28",
    }


def listed(document: dict[str, Any], **more: Any) -> ShoppingList:
    return shopping(Project.model_validate(document | more), lambda _: None, TODAY)


def amounts(found: ShoppingList) -> dict[str, float]:
    return {need.id: need.amount for need in found.needs}


def packs(found: ShoppingList) -> dict[str, int]:
    return {buy.item: buy.packs for buy in found.buys}


def told(found: ShoppingList, severity: Severity = Severity.WARNING) -> list[str]:
    return [issue.message for issue in found.issues if issue.severity is severity]


# --- lo que hace falta ---------------------------------------------------------------------------


def test_the_arm_is_counted_whole() -> None:
    # Contado a mano sobre el documento del brazo.
    found = amounts(listed(arm()))
    assert found["st3215"] == 5
    assert (found["screw:m2x5"], found["screw:m2.5x8"], found["screw:m3x6"]) == (20, 4, 32)
    assert found["wire:16-red"] == found["wire:16-black"] == 1
    assert found["wire:22-yellow"] == pytest.approx(1.15)
    assert [need for need in found if need.startswith("tool:")] == [
        "tool:hex-key-1-5-mm",
        "tool:hex-key-2-mm",
        "tool:hex-key-2-5-mm",
    ]


@pytest.mark.parametrize("plan", [camera, wired_meter, arm])
def test_every_wire_is_counted_or_comes_with_its_component(
    plan: Callable[[], dict[str, Any]],
) -> None:
    project = Project.model_validate(plan())
    found = listed(plan())
    bought = {use for need in found.needs if need.kind == "wire" for use in need.uses}
    loose = {w.id for w in project.wires if not (w.start.attached or w.end.attached)}
    assert bought == loose
    metres = sum(need.amount for need in found.needs if need.kind == "wire")
    assert metres == pytest.approx(sum(w.length for w in project.wires if w.id in loose) / 1000)


def test_nuts_inserts_and_what_they_ask_for() -> None:
    document = camera()
    base = {"screw": "M3", "length": 10, "count": 4}
    document["bodies"][0]["fasteners"] = [base | {"into": "nut"}, base | {"into": "insert"}]
    found = amounts(listed(document))
    assert (found["screw:m3x10"], found["nut:m3"], found["insert:m3"]) == (8, 4, 4)
    assert (found["tool:hex-key-2-5-mm"], found["tool:soldering-iron"]) == (1, 1)
    assert set(HEX_KEYS) == set(SCREWS)


def test_wires_together_share_a_plug() -> None:
    document = wired_meter()
    document["plugs"] = [
        {"id": "jst", "title": "JST", "size": [8, 5, 10], "trust": "measured", "source": "calliper"}
    ]
    for wire in document["wires"]:
        for end, other in (("start", "end"), ("end", "start")):
            if {wire[end]["unit"], wire[other]["unit"]} == {"board", "shifter"}:
                wire[end]["plug"] = "jst"
    project = Project.model_validate(document)
    between = [w for w in project.wires if {w.start.unit, w.end.unit} == {"board", "shifter"}]
    assert len(between) > 1
    found = listed(document)
    assert amounts(found)["plug:jst"] == 2
    ((uses),) = [need.uses for need in found.needs if need.kind == "plug"]
    assert set(uses) == {wire.id for wire in between}


def test_the_plastic_of_the_parts_there_are(workshop: Workshop) -> None:
    part = workshop.make_from_template("standoff")
    document = camera()
    document["bodies"][0] |= {"part": part.id, "space": []}
    found = shopping(Project.model_validate(document), workshop.store.find, TODAY)
    assert amounts(found)["filament"] == part.report.filament_g
    assert "the plastic of head is not counted: there is no part yet" in told(found, Severity.NOTE)
    assert not found.complete


def test_tools_of_the_steps_are_counted_once() -> None:
    step = {"title": "x", "text": "x", "tools": ["Wire stripper", "wire  stripper"]}
    found = listed(camera(), steps=[step | {"id": "a"}, step | {"id": "b"}])
    (tool,) = [need for need in found.needs if need.id == "tool:wire-stripper"]
    assert (tool.amount, tool.uses) == (1, ("a", "b"))
    assert not any("assembly steps" in line for line in found.left_out)


# --- lo que se compra ----------------------------------------------------------------------------


def test_as_many_packs_as_needed_and_the_total() -> None:
    offers = [
        offer("servos", "14.50", st3215=2),
        offer("box", "6.00", screw__m2x5=50, screw__m2_5x8=1, screw__m3x6=20),
        offer("cable", "3.10", wire__22_red=1, wire__22_black=1, wire__22_yellow=1),
    ]
    offers[1]["covers"][1]["need"] = "screw:m2.5x8"
    found = listed(arm(), offers=offers)
    # Los tornillos de M2,5 vienen de uno en uno: son ellos los que mandan.
    assert packs(found) == {"servos": 3, "box": 4, "cable": 2}
    (total,) = found.totals
    assert (total.currency, total.cost) == ("EUR", Decimal("73.70"))
    assert not found.complete
    (missing,) = [line for line in told(found) if line.startswith(SAID)]
    assert "ST3215" not in missing
    assert "Red wire, 16 AWG: 1 m" in missing


def test_the_second_offer_is_the_alternative_unless_split() -> None:
    first, second = offer("one", "4.00", st3215=1), offer("other", "3.00", st3215=1)
    found = listed(arm(), offers=[first, second])
    assert packs(found) == {"one": 5, "other": 0}
    assert found.totals[0].cost == Decimal("20.00")
    split = listed(arm(), offers=[first | {"buy": 2}, second])
    assert packs(split) == {"one": 2, "other": 3}
    short = listed(arm(), offers=[first | {"buy": 2}])
    (servo,) = [need for need in short.needs if need.id == "st3215"]
    assert servo.missing == 3


def test_an_exact_amount_does_not_ask_for_another_pack() -> None:
    # En coma flotante, 1,15 entre 0,23 da un poco más de 5, y al restarlos queda una miga.
    reel = offer("reel", "1.00", wire__22_red=0.23)
    found = listed(arm(), offers=[reel, offer("other", "1.00", wire__22_red=1)])
    assert packs(found) == {"reel": 5, "other": 0}
    two = listed(arm(), offers=[reel | {"buy": 5}, offer("other", "1.00", wire__22_red=1)])
    assert packs(two) == {"reel": 5, "other": 0}
    crumb = listed(arm(), owned=[{"need": "wire:22-red", "amount": 1.1497}])
    assert next(need.missing for need in crumb.needs if need.id == "wire:22-red") == 0
    thirds = listed(
        arm(),
        owned=[{"need": "wire:22-red", "amount": 0.2497}],
        offers=[offer("metre", "1.00", wire__22_red=0.3)],
    )
    assert packs(thirds) == {"metre": 3}


def test_everything_covered_but_the_plastic_nobody_knows() -> None:
    owned = [{"need": need.id} for need in listed(camera()).needs]
    found = listed(camera(), owned=owned)
    assert not any(need.missing for need in found.needs)
    assert not found.complete


def test_what_the_person_has_is_not_bought() -> None:
    offers = [offer("servo", "10.00", st3215=1)]
    some = listed(arm(), offers=offers, owned=[{"need": "st3215", "amount": 2}])
    assert packs(some) == {"servo": 3}
    enough = listed(arm(), offers=offers, owned=[{"need": "st3215"}])
    assert packs(enough) == {"servo": 0}
    assert enough.totals == ()
    plenty = listed(arm(), owned=[{"need": "st3215", "amount": 99}])
    (servo,) = [need for need in plenty.needs if need.id == "st3215"]
    assert (servo.owned, servo.missing) == (5, 0)


def test_currencies_are_not_added_together() -> None:
    offers = [
        offer("a", "4.00", st3215=5),
        offer("b", "3.00", servo_driver_esp32=1) | {"currency": "USD"},
    ]
    found = listed(arm(), offers=offers)
    assert [(one.currency, one.cost) for one in found.totals] == [
        ("EUR", Decimal("4.00")),
        ("USD", Decimal("3.00")),
    ]


def test_a_whole_list_says_what_it_leaves_out(workshop: Workshop) -> None:
    document = camera()
    part = workshop.make_from_template("standoff")
    for body in document["bodies"]:
        body |= {"part": part.id, "space": []}
    project = Project.model_validate(document)
    needs = shopping(project, workshop.store.find, TODAY).needs
    owned = [{"need": need.id} for need in needs]
    whole = Project.model_validate(document | {"owned": owned})
    found = shopping(whole, workshop.store.find, TODAY)
    assert found.complete
    assert not told(found)
    assert found.left_out[0] == "shipping and customs"
    # Con todo cubierto, un precio en dólares sigue sin poder compararse con el presupuesto.
    goal = {"id": "budget", "what": "Budget", "most": 9, "unit": "EUR", "measure": "cost"}
    dollars = [offer("cam", "9.00", esp32_cam=1) | {"currency": "USD", "buy": 1}]
    abroad = Project.model_validate(document | {"owned": owned, "goals": [goal], "offers": dollars})
    said = shopping(abroad, workshop.store.find, TODAY)
    assert said.complete
    assert any("prices in other currencies" in line for line in told(said, Severity.NOTE))


# --- avisos --------------------------------------------------------------------------------------


def test_an_offer_for_something_else_is_said() -> None:
    found = listed(camera(), offers=[offer("old", "4.00", st3215=1)])
    assert "old is for st3215, which the project does not need" in told(found)
    assert packs(found) == {"old": 0}
    mine = listed(camera(), owned=[{"need": "sg92"}])
    assert any("you have sg92" in line for line in told(mine, Severity.NOTE))
    # Sin piezas no se sabe cuánto plástico, pero ofrecerlo no es un error.
    plastic = listed(camera(), offers=[offer("spool", "15.00", filament=1000)])
    assert not any("does not need" in line for line in told(plastic))


@pytest.mark.parametrize(("days", "old"), [(OLD_DAYS, False), (OLD_DAYS + 1, True)])
def test_old_prices_are_to_be_looked_up_again(days: int, old: bool) -> None:
    seen = date.fromordinal(TODAY.toordinal() - days).isoformat()
    found = listed(camera(), offers=[offer("servo", "4.00", sg90=1) | {"seen": seen}])
    assert found.buys[0].old is old
    assert any("look again" in line for line in told(found, Severity.NOTE)) is old


def test_a_price_from_the_future_is_said() -> None:
    found = listed(camera(), offers=[offer("servo", "4.00", sg90=1) | {"seen": "2027-01-02"}])
    assert "the price of servo has a date that has not come yet" in told(found)


def budget(most: float, *offers: dict[str, Any]) -> ShoppingList:
    goal = {"id": "budget", "what": "Budget", "most": most, "unit": "EUR", "measure": "cost"}
    return listed(camera(), goals=[goal], offers=list(offers))


def test_the_budget() -> None:
    servo = offer("servo", "4.00", sg90=1)
    assert "it costs 4.00 EUR and cannot go past 3.5" in told(budget(3.5, servo), Severity.ERROR)
    under = budget(4, servo)
    assert not told(under, Severity.ERROR)
    assert any("so far, but the list is not complete" in m for m in told(under, Severity.NOTE))
    dollars = budget(4, servo, offer("cam", "9.00", esp32_cam=1) | {"currency": "USD"})
    assert any("prices in other currencies" in line for line in told(dollars, Severity.NOTE))


@pytest.mark.parametrize(
    "goal", [{"most": 3, "unit": "euros"}, {"least": 3, "unit": "EUR"}, {"most": 3}]
)
def test_a_budget_needs_a_currency_and_a_limit(goal: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="a cost needs"):
        listed(camera(), goals=[{"id": "b", "what": "b", "measure": "cost"} | goal])


@pytest.mark.parametrize("change", [{"covers": []}, {"covers": [{"need": "a b"}]}, {"buy": 0}])
def test_offers_that_say_nothing_do_not_get_in(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        listed(camera(), offers=[offer("servo", "4.00", sg90=1) | change])


def test_it_is_not_checked_until_somebody_shops(workshop: Workshop) -> None:
    planner = Planner(workshop.store)
    started = planner.start(camera())
    assert Stage.SHOPPING in started.review.not_checked
    changed = planner.change(started.saved.id, {"offers": [offer("servo", "4.00", sg90=1)]})
    assert Stage.SHOPPING in changed.review.checked
    assert any(SAID in issue.message for issue in changed.review.issues)


def test_an_assistant_reads_the_list(workshop: Workshop) -> None:
    broken = camera()
    broken["units"][0]["component"] = "ghost"
    good, bad = call(
        workshop,
        ("partsmith_project_start", {"document": camera()}),
        ("partsmith_project_start", {"document": broken}),
    )
    found, wrong = call(
        workshop,
        ("partsmith_project_shopping", {"project_id": good.structured_content["id"]}),
        ("partsmith_project_shopping", {"project_id": bad.structured_content["id"]}),
    )
    assert {need["id"] for need in found.structured_content["needs"]} >= {"sg90", "screw:m2x8"}
    assert wrong.is_error
    assert "the list cannot be made until this is fixed" in wrong.content[0].text
