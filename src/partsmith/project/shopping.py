"""La lista de la compra: lo que hace falta sale del proyecto, y dónde comprarlo, de quien lo mira.

Cuántos tornillos, metros de cable o gramos de plástico no se escriben: se cuentan aquí. Una oferta
dice qué trae y a cuánto estaba tal día; con eso se sabe cuántas hay que pedir y qué falta.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator
from datetime import date
from decimal import Decimal
from typing import Literal

from partsmith.catalog import HEX_KEYS
from partsmith.models import Model, Part, Severity
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.models import Issue, Offer, Project, Stage

#: A partir de cuántos días un precio hay que volver a mirarlo.
OLD_DAYS = 30
#: Lo que se perdona al comparar cantidades: medio milímetro de cable, nada de un tornillo.
_SLACK = 0.0005

Kind = Literal["component", "plug", "screw", "wire", "filament", "tool"]
Unit = Literal["piece", "m", "g"]
_ORDER: tuple[Kind, ...] = ("component", "plug", "screw", "wire", "filament", "tool")


class Need(Model):
    """Algo que hace falta, cuánto y para qué."""

    #: Con lo que lo nombran las ofertas y lo que ya se tiene.
    id: str
    title: str
    kind: Kind
    amount: float
    unit: Unit
    #: Unidades, cuerpos o cables que lo piden.
    uses: tuple[str, ...]
    owned: float = 0.0
    #: Lo que no cubre ni lo que ya se tiene ni ninguna oferta.
    missing: float = 0.0


class Buy(Model):
    """Una oferta y cuántas hay que pedir. Con cero, es la alternativa a otra que va delante."""

    item: str
    shop: str
    url: str
    packs: int
    price: Decimal
    currency: str
    cost: Decimal
    covers: tuple[str, ...]
    seen: date
    #: Hace tanto que se miró que puede haber cambiado.
    old: bool


class Total(Model):
    currency: str
    cost: Decimal


class ShoppingList(Model):
    needs: tuple[Need, ...]
    buys: tuple[Buy, ...]
    #: Uno por moneda: cambiarlas pide un cambio del día, que aquí no hay.
    totals: tuple[Total, ...]
    #: Todo lo que se ha podido contar está cubierto. No dice que se haya podido contar todo.
    complete: bool
    #: Lo que ni la lista ni el total cuentan, dicho en palabras.
    left_out: tuple[str, ...]
    issues: tuple[Issue, ...]


def countable(project: Project) -> bool:
    """Que hay algo que contar y el proyecto no se contradice en qué es."""
    wrong = any(issue.severity is Severity.ERROR for issue in check_coherence(project))
    return bool(project.units) and not wrong


def shopping(
    project: Project, find: Callable[[str], Part | None], today: date | None = None
) -> ShoppingList:
    now = today or date.today()
    needs, uncounted = _needs(project, find)
    owned = {one.need: one.amount for one in project.owned}
    pending = {
        need.id: max(need.amount - _had(owned, need), 0.0) if need.id in owned else need.amount
        for need in needs
    }
    buys = tuple(_buy(offer, pending, now) for offer in project.offers)
    needs = [
        need.model_copy(
            update={
                "owned": round(_had(owned, need), 3) if need.id in owned else 0.0,
                "missing": round(pending[need.id], 3) if pending[need.id] > _SLACK else 0.0,
            }
        )
        for need in needs
    ]
    totals = _totals(buys)
    complete = not uncounted and not any(need.missing for need in needs)
    issues = [
        *_missing(needs),
        *_strangers(project, {need.id for need in needs}),
        *_dates(buys, now),
        *_budget(project, totals, complete),
    ]
    if uncounted:
        issues.append(
            _issue(
                Severity.NOTE,
                f"the plastic of {', '.join(uncounted)} is not counted: there is no part yet",
                *uncounted,
            )
        )
    return ShoppingList(
        needs=tuple(needs),
        buys=buys,
        totals=totals,
        complete=complete,
        left_out=_left_out(project, uncounted),
        issues=tuple(issues),
    )


def _had(owned: dict[str, float | None], need: Need) -> float:
    amount = owned[need.id]
    return need.amount if amount is None else min(amount, need.amount)


# --- lo que hace falta ---------------------------------------------------------------------------


class _Count:
    def __init__(self) -> None:
        self._found: dict[str, Need] = {}

    def add(
        self, name: str, title: str, kind: Kind, amount: float, unit: Unit, uses: Iterable[str]
    ) -> None:
        old = self._found.get(name)
        before = () if old is None else old.uses
        self._found[name] = Need(
            id=name,
            title=title,
            kind=kind,
            amount=amount + (0 if old is None else old.amount),
            unit=unit,
            uses=tuple(dict.fromkeys((*before, *uses))),
        )

    def tool(self, title: str, *uses: str) -> None:
        name = f"tool:{_slug(title)}"
        old = self._found.get(name)
        # Una herramienta sirve para todo lo que la pide.
        self.add(name, title, "tool", 1 if old is None else 0, "piece", uses)

    def needs(self) -> list[Need]:
        return [
            need.model_copy(update={"amount": round(need.amount, 3)})
            for need in sorted(self._found.values(), key=lambda need: _ORDER.index(need.kind))
        ]


def _needs(
    project: Project, find: Callable[[str], Part | None]
) -> tuple[list[Need], tuple[str, ...]]:
    count = _Count()
    components = known_components(project)
    for unit in project.units:
        title = components[unit.component].title
        count.add(unit.component, title, "component", 1, "piece", [unit.id])
    _screws(project, count)
    _cables(project, count)
    uncounted = []
    for body in project.bodies:
        part = None if body.part is None else find(body.part)
        if part is None:
            uncounted.append(body.id)
        else:
            grams = part.report.filament_g
            count.add("filament", "Filament", "filament", grams, "g", [body.id])
    if uncounted:
        # Aunque no se sepa cuánto, quien ofrezca filamento no se equivoca de proyecto.
        count.add("filament", "Filament", "filament", 0, "g", uncounted)
    for step in project.steps:
        for tool in step.tools:
            count.tool(tool, step.id)
    return count.needs(), tuple(uncounted)


def _screws(project: Project, count: _Count) -> None:
    for body in project.bodies:
        for job in body.fasteners:
            size = job.screw.lower()
            name = f"screw:{size}x{job.length:g}"
            title = f"{job.screw} × {job.length:g} mm screw"
            count.add(name, title, "screw", job.count, "piece", [body.id])
            count.tool(f"Hex key, {HEX_KEYS[job.screw]:g} mm", body.id)
            if job.into == "nut":
                count.add(f"nut:{size}", f"{job.screw} nut", "screw", job.count, "piece", [body.id])
            elif job.into == "insert":
                title = f"{job.screw} heat-set insert"
                count.add(f"insert:{size}", title, "screw", job.count, "piece", [body.id])
                count.tool("Soldering iron", body.id)


def _cables(project: Project, count: _Count) -> None:
    titles = {plug.id: plug.title for plug in project.plugs}
    plugs: dict[tuple[str, str, str], list[str]] = {}
    for wire in project.wires:
        # El que sale del propio componente viene con él, con su enchufe.
        if wire.start.attached or wire.end.attached:
            continue
        colour = " ".join(wire.colour.lower().split())
        name = f"wire:{wire.awg}" + (f"-{_slug(colour)}" if colour else "")
        title = f"{colour or 'any colour'} wire, {wire.awg} AWG"
        title = title[0].upper() + title[1:]
        count.add(name, title, "wire", wire.length / 1000, "m", [wire.id])
        for near, far in ((wire.start, wire.end), (wire.end, wire.start)):
            if near.plug is not None:
                # Los hilos que van juntos de un componente a otro comparten enchufe.
                plugs.setdefault((near.plug, near.unit, far.unit), []).append(wire.id)
    for (plug, _, _), wires in plugs.items():
        count.add(f"plug:{plug}", titles[plug], "plug", 1, "piece", wires)


def _slug(text: str) -> str:
    kept = "".join(char if char.isalnum() else "-" for char in text.lower())
    return "-".join(word for word in kept.split("-") if word)[:100]


# --- lo que se compra ----------------------------------------------------------------------------


def _buy(offer: Offer, pending: dict[str, float], today: date) -> Buy:
    """Cuántas hay que pedir de esta, contando con lo que ya traen las de delante."""
    packs = offer.buy
    if packs is None:
        packs = max(
            (
                math.ceil((pending[one.need] - _SLACK) / one.amount)
                for one in offer.covers
                if pending.get(one.need, 0) > _SLACK
            ),
            default=0,
        )
    for one in offer.covers:
        if one.need in pending:
            pending[one.need] = max(pending[one.need] - packs * one.amount, 0.0)
    return Buy(
        item=offer.item,
        shop=offer.shop,
        url=str(offer.url),
        packs=packs,
        price=offer.price,
        currency=offer.currency,
        cost=offer.price * packs,
        covers=tuple(one.need for one in offer.covers),
        seen=offer.seen,
        old=(today - offer.seen).days > OLD_DAYS,
    )


def _totals(buys: Iterable[Buy]) -> tuple[Total, ...]:
    sums: dict[str, Decimal] = {}
    for buy in buys:
        if buy.packs:
            sums[buy.currency] = sums.get(buy.currency, Decimal(0)) + buy.cost
    return tuple(Total(currency=currency, cost=cost) for currency, cost in sorted(sums.items()))


def _left_out(project: Project, uncounted: tuple[str, ...]) -> tuple[str, ...]:
    lines = ["shipping and customs"]
    if uncounted:
        lines.append(f"the plastic of {', '.join(uncounted)}, which has no part yet")
    if any(body.part is not None for body in project.bodies):
        lines.append("the plastic of supports, failed prints and fit tests")
    if project.wires:
        lines.append("solder, ferrules, heat-shrink and any connector the plan does not name")
    if not project.steps:
        lines.append("the tools of the assembly steps, which are not written yet")
    return tuple(lines)


# --- lo que hay que decir ------------------------------------------------------------------------


def _issue(severity: Severity, message: str, *about: str) -> Issue:
    return Issue(stage=Stage.SHOPPING, severity=severity, message=message, about=about)


def quantity(amount: float, unit: Unit) -> str:
    return f"{amount:g}" if unit == "piece" else f"{amount:.4g} {unit}"


def _missing(needs: Iterable[Need]) -> Iterator[Issue]:
    lacking = [need for need in needs if need.missing]
    if lacking:
        lines = "; ".join(f"{need.title}: {quantity(need.missing, need.unit)}" for need in lacking)
        yield _issue(
            Severity.WARNING,
            f"nobody has said where these come from: {lines}",
            *dict.fromkeys(use for need in lacking if need.kind != "tool" for use in need.uses),
        )


def _strangers(project: Project, known: set[str]) -> Iterator[Issue]:
    for offer in project.offers:
        names = [one.need for one in offer.covers]
        if not any(name in known for name in names):
            yield _issue(
                Severity.WARNING,
                f"{offer.item} is for {', '.join(names)}, which the project does not need",
            )
    for one in project.owned:
        if one.need not in known:
            yield _issue(
                Severity.NOTE, f"you have {one.need}, but the project does not need it: is it that?"
            )


def _dates(buys: Iterable[Buy], today: date) -> Iterator[Issue]:
    used = [buy for buy in buys if buy.packs]
    if early := [buy.item for buy in used if buy.seen > today]:
        yield _issue(
            Severity.WARNING, f"the price of {', '.join(early)} has a date that has not come yet"
        )
    if old := [buy.item for buy in used if buy.old]:
        yield _issue(
            Severity.NOTE,
            f"the price of {', '.join(old)} was seen more than {OLD_DAYS} days ago: look again",
        )


def _budget(project: Project, totals: tuple[Total, ...], complete: bool) -> Iterator[Issue]:
    for goal in project.goals:
        if goal.measure != "cost" or goal.most is None:
            continue
        spent = {total.currency: total.cost for total in totals}
        here = spent.pop(goal.unit, Decimal(0))
        if here > Decimal(str(goal.most)):
            message = f"it costs {here} {goal.unit} and cannot go past {goal.most:g}"
            yield _issue(Severity.ERROR, message, goal.id)
        elif spent or not complete:
            why = "there are prices in other currencies" if spent else "the list is not complete"
            message = f"it costs {here} {goal.unit} of {goal.most:g} so far, but {why}"
            yield _issue(Severity.NOTE, message, goal.id)
