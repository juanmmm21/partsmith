"""Si los tornillos que lista un proyecto son para lo que dicen sujetar, antes de que haya pieza.

Lo que depende de la pieza (que tenga el agujero y que el largo cuadre con ella) se mide al hacerla,
en `screws.py`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator

from partsmith.models import Severity
from partsmith.project.brief import screwing
from partsmith.project.coherence import known_components
from partsmith.project.models import Body, Fastener, Issue, Project, Stage
from partsmith.screws import mismatch


def check_fastening(project: Project) -> list[Issue]:
    """Da por hecho que el documento es coherente."""
    found = [
        issue
        for body in project.bodies
        for fastener in body.fasteners
        for issue in _check(project, body, fastener)
    ]
    return [*found, *_forgotten(project), *_unfastened(project)]


def _check(project: Project, body: Body, fastener: Fastener) -> Iterator[Issue]:
    name = f"{body.id}: {fastener.count} × {fastener.screw}×{fastener.length:g}"
    job = screwing(project, body, fastener)
    if job is None:
        reason = (
            "nobody has said what they hold"
            if fastener.joint is None
            else f"{fastener.joint} has no motor to screw them to"
        )
        yield _issue(Severity.NOTE, f"{name}: {reason}, so they are not checked", body.id)
        return
    name += f" for {job.holds}"
    if not job.seats:
        where = "the horn of its motor" if fastener.joint is not None else "its screw holes"
        yield _issue(
            Severity.WARNING,
            f"{name}: the measurements of the component do not include {where}, so they are not "
            "checked: measure yours",
            body.id,
            job.holds,
        )
        return
    reasons = [wrong for seat in job.seats if (wrong := mismatch(seat, job)) is not None]
    usable = len(job.seats) - len(reasons)
    if usable >= job.count:
        return
    few = f"it has {usable} screw holes"
    why = Counter(reasons).most_common(1)[0][0] if reasons else few
    yield _issue(Severity.ERROR, f"{name}: {why}", body.id, job.holds)


def _forgotten(project: Project) -> Iterator[Issue]:
    """Lo que tiene agujeros para sujetarlo y nadie ha dicho con qué. Una línea para todo."""
    listed = {
        target
        for body in project.bodies
        for fastener in body.fasteners
        for target in (("unit", fastener.unit), ("joint", fastener.joint))
    }
    known = known_components(project)
    components = {unit.id: known[unit.component] for unit in project.units}
    loose = [
        place.unit
        for body in project.bodies
        for place in body.holds
        if components[place.unit].holes and ("unit", place.unit) not in listed
    ]
    loose += [
        f"the horn of {joint.actuator}"
        for joint in project.joints
        if joint.actuator is not None and ("joint", joint.id) not in listed
    ]
    if loose:
        yield _issue(Severity.NOTE, f"nobody has said which screws hold: {', '.join(loose)}")


def _unfastened(project: Project) -> Iterator[Issue]:
    """Lo que se queda en su sitio solo por la forma de la pieza, que nadie comprueba."""
    known = known_components(project)
    components = {unit.id: known[unit.component] for unit in project.units}
    screwed = {fastener.unit for body in project.bodies for fastener in body.fasteners}
    joined = {fastener.joint for body in project.bodies for fastener in body.fasteners}
    kept = [
        f"{place.unit} in {body.id}"
        for body in project.bodies
        for place in body.holds
        if not components[place.unit].holes and place.unit not in screwed
    ]
    kept += [
        f"{joint.child} on {joint.parent}"
        for joint in project.joints
        if joint.kind == "fixed" and joint.id not in joined
    ]
    if kept:
        yield _issue(
            Severity.NOTE,
            "no screw holds these, and whether the shape of their part keeps them in place is "
            f"not checked: {', '.join(kept)}",
        )


def _issue(severity: Severity, message: str, *about: str) -> Issue:
    return Issue(stage=Stage.ASSEMBLY, severity=severity, message=message, about=about)
