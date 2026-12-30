"""La postura en la que algo llega a su máximo, con cada articulación dentro de su recorrido.

Vale para lo que, con las demás quietas, es una sinusoide del ángulo de cada una: el cuadrado de una
distancia o el par que hace un peso.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np

from partsmith.mesh import Floats
from partsmith.project.kinematics import start_angle
from partsmith.project.models import Joint

#: De una postura por fila, en grados, a un valor por fila.
Function = Callable[[Floats], Floats]

_ROUNDS = 200
_RANDOM_STARTS = 24


def starting_poses(joints: Sequence[Joint]) -> Floats:
    """Desde dónde se busca: la de partida, delante, y si hay varias articulaciones, otras 26."""
    lows, highs = _limits(joints)
    starts = np.array([[start_angle(joint) for joint in joints]], dtype=np.float64)
    if len(joints) > 1:
        random = np.random.default_rng(0).uniform(lows, highs, (_RANDOM_STARTS, len(joints)))
        starts = np.concatenate([starts, [lows], [highs], random])
    return starts


def climb(value: Function, angles: Floats, joints: Sequence[Joint]) -> tuple[Floats, Floats]:
    """Sube desde cada fila de una articulación en una, hasta que ninguna mejora."""
    lows, highs = _limits(joints)
    angles, best = angles.copy(), value(angles)
    for _ in range(_ROUNDS if joints else 0):
        for column in range(len(joints)):
            angles[:, column] = _peak(value, angles, column, lows[column], highs[column])
        before, best = best, value(angles)
        if np.all(best - before <= 1e-6):
            break
    return best, angles


def simplest(value: Function, poses: Floats, joints: Sequence[Joint], enough: float) -> Floats:
    """De unas posturas, la que menos mueve, con lo que no cuenta donde empieza."""
    starts = np.array([start_angle(joint) for joint in joints])
    for column, start in enumerate(starts):
        tried = poses.copy()
        tried[:, column] = start
        poses = np.where((value(tried) >= enough)[:, None], tried, poses)
    return np.asarray(poses[np.argmin(np.abs(poses - starts).sum(axis=1))])


def _limits(joints: Sequence[Joint]) -> tuple[Floats, Floats]:
    return (
        np.array([joint.low for joint in joints], dtype=np.float64),
        np.array([joint.high for joint in joints], dtype=np.float64),
    )


def _peak(value: Function, angles: Floats, column: int, low: float, high: float) -> Floats:
    """El ángulo de una articulación que más sube el valor, con las demás donde están."""

    def at(degrees: float) -> Floats:
        tried = angles.copy()
        tried[:, column] = degrees
        return value(tried)

    # Tres puntos bastan para una sinusoide: centro, coseno y seno.
    zero, quarter, half = at(0.0), at(90.0), at(180.0)
    cosine = (zero - half) / 2
    sine = quarter - (zero + half) / 2
    crest = np.degrees(np.arctan2(sine, cosine))
    current = angles[:, column]
    # La misma cima se repite cada vuelta: vale la que caiga en el recorrido.
    crest = np.where(crest > high, crest - 360 * np.ceil((crest - high) / 360), crest)
    crest = np.where(crest < low, crest + 360 * np.ceil((low - crest) / 360), crest)

    def height(degrees: Floats | float) -> Floats:
        return np.asarray(cosine * np.cos(np.radians(degrees)) + sine * np.sin(np.radians(degrees)))

    end = np.where(height(low) >= height(high), low, high)
    best = np.where(crest <= high, crest, end)
    # Lo que no cambia nada se deja como estaba.
    return np.asarray(np.where(height(best) > height(current) + 1e-9, best, current))
