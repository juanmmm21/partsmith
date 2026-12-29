"""Si los cables de un cuerpo tienen por dónde pasar. Se mide en la malla de la pieza.

Un cable cabe por donde cabe una bola de su diámetro. El espacio se parte en cubos, se busca entre
ellos el camino más ancho, y lo hallado se afina y se vuelve a medir con distancias exactas a la
pieza y a lo que lleva dentro. Solo se da por bueno un camino medido de punta a punta.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

from partsmith.catalog import HOOK_UP_SOURCE, Box, Cylinder
from partsmith.mesh import Floats, Ints, Mesh
from partsmith.models import Finding, Lead, Mounted, Mounting, PlugSize, Severity, Vec3

#: Lo que puede faltar de ancho: es lo que se aparta la malla de la pieza en las curvas.
TOLERANCE_MM = 0.05
#: Los cubos en que se parte el espacio. Se pasa de los primeros solo si con ellos no se puede
#: asegurar que un cable no cabe, que es cuando su lado llega al radio del cable.
GOOD_CELLS = 2_500_000
MAX_CELLS = 8_000_000
#: Más allá de esto no se afina cuánto sitio hay: solo se sabe que lo hay.
FAR_MM = 2.0
#: Una patilla más metida que esto en su componente no dice por qué cara sale el cable.
BURIED_MM = 0.5
#: Caminos que se prueban antes de darse por vencido.
_TRIES = 40
#: Con un enchufe cada intento cierra un paso entero, y tarda más.
_PLUG_TRIES = 8
_LEVELS = 12
#: Lo que van rectos unos cables en fila al pasar por una ranura.
_ROW_MM = 3.0
_WIDEST_ROW_MM = 40.0
#: Lo que se descarta alrededor de un sitio que ha resultado estrecho.
_PATCH_MM = 4.0
_SAMPLE_MM = 0.2
#: Un enchufe se mira cada tanto camino, y puede ir así de apartado del cable.
_CUTS_MM = 2.5
_ASIDE_MM = 2.0
#: Cada cuánto se mira a lo largo del enchufe: menos que la pared más fina que aguanta.
_LAYER_MM = 1.0


def _hemisphere(count: int) -> Floats:
    """Direcciones repartidas por igual, sin sus contrarias."""
    height = (np.arange(count) + 0.5) / count
    turn = np.arange(count) * math.pi * (3 - math.sqrt(5))
    flat = np.sqrt(1 - height**2)
    return np.stack([flat * np.cos(turn), flat * np.sin(turn), height], axis=1)


_HEMISPHERE = _hemisphere(150)
_Distance = Callable[[Floats], Floats]
_Levels = npt.NDArray[np.int8]


@dataclass(frozen=True, slots=True)
class Way:
    """Lo hallado para un cable: si pasa, lo más ancho que se ha visto y dónde se estrecha."""

    fits: bool
    #: El diámetro que cabe por el mejor camino medido. Cero si no hay ninguno.
    width: float = 0.0
    at: Vec3 | None = None
    #: Falso si se acabaron los intentos con caminos por probar, o los cubos son demasiado grandes.
    certain: bool = True


# --- distancias ----------------------------------------------------------------------------------


def mesh_distance(mesh: Mesh) -> _Distance:
    """Distancia exacta a la superficie, negativa dentro."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkImplicitPolyDataDistance

    points = vtkPoints()
    points.SetData(numpy_to_vtk(mesh.vertices, deep=True))
    cells = vtkCellArray()
    cells.SetData(
        numpy_to_vtkIdTypeArray(np.arange(0, 3 * len(mesh.triangles) + 1, 3), deep=True),
        numpy_to_vtkIdTypeArray(mesh.triangles.reshape(-1).astype(np.int64), deep=True),
    )
    surface = vtkPolyData()
    surface.SetPoints(points)
    surface.SetPolys(cells)
    field = vtkImplicitPolyDataDistance()
    field.SetInput(surface)

    def distance(at: Floats) -> Floats:
        if len(at) == 0:
            return np.empty(0)
        # VTK escribe en la propia memoria de `result`: no hay nada que copiar de vuelta.
        result = np.zeros(len(at))
        field.FunctionValue(numpy_to_vtk(np.ascontiguousarray(at), deep=True), numpy_to_vtk(result))
        return result

    return distance


def solids_distance(solids: Sequence[Box | Cylinder], pose: Floats) -> _Distance:
    """Distancia a un componente colocado, con la fórmula de sus cajas y cilindros."""

    def distance(at: Floats) -> Floats:
        local = (at - pose[:3, 3]) @ pose[:3, :3]
        nearest = np.full(len(at), np.inf)
        for solid in solids:
            height = solid.dz if isinstance(solid, Box) else solid.height
            away = np.abs(local - (solid.x, solid.y, solid.z + height / 2))
            if isinstance(solid, Box):
                over = away - (solid.dx / 2, solid.dy / 2, height / 2)
            else:
                radial = np.hypot(away[:, 0], away[:, 1]) - solid.diameter / 2
                over = np.stack([radial, away[:, 2] - height / 2], axis=1)
            outside = np.linalg.norm(np.maximum(over, 0), axis=1)
            nearest = np.minimum(nearest, outside + np.minimum(over.max(axis=1), 0))
        return nearest

    return distance


def _pose(at: Sequence[float], rotate: Sequence[float]) -> Floats:
    import cadquery as cq

    transform = cq.Location(*at, *rotate).wrapped.Transformation()
    return _matrix(transform)


def _matrix(transform: Any) -> Floats:
    rows = [[transform.Value(row, column) for column in range(1, 5)] for row in range(1, 4)]
    return np.array([*rows, [0, 0, 0, 1]], dtype=np.float64)


# --- el espacio, en cubos ------------------------------------------------------------------------


class Space:
    """El hueco que dejan la pieza y lo que lleva, partido en cubos de lado `pitch`."""

    def __init__(
        self, part: _Distance, units: Sequence[_Distance], low: Floats, high: Floats, least: float
    ) -> None:
        """`least` es el radio más pequeño que se va a buscar: de él sale el lado de los cubos."""
        self.part = part
        self._units = units
        #: Fuera de la pieza y de sus componentes con sitio de sobra para dar la vuelta.
        margin = 4 * least + 3.0
        size = high - low + 2 * margin
        good, finest = (float(np.prod(size) / most) ** (1 / 3) for most in (GOOD_CELLS, MAX_CELLS))
        self.pitch = max(0.55 * least, min(good, 0.95 * least), finest)
        self.half = self.pitch * math.sqrt(3) / 2
        self.shape = np.ceil(size / self.pitch).astype(np.int64) + 1
        self.origin = low - margin
        self.steps = np.array([self.shape[1] * self.shape[2], self.shape[2], 1], dtype=np.int64)
        self.free = self._measure()
        edge = np.ones(tuple(self.shape), dtype=bool)
        edge[2:-2, 2:-2, 2:-2] = False
        self.outside: npt.NDArray[np.bool_] = edge.reshape(-1)
        rim = np.ones(tuple(self.shape), dtype=bool)
        rim[1:-1, 1:-1, 1:-1] = False
        self.rim: npt.NDArray[np.bool_] = rim.reshape(-1)

    def distance(self, at: Floats) -> Floats:
        """Lo que hay hasta lo más cercano, sea la pieza o un componente."""
        nearest = self.part(at)
        for unit in self._units:
            nearest = np.minimum(nearest, unit(at))
        return nearest

    def centres(self, cells: Ints) -> Floats:
        index = np.stack(np.unravel_index(cells, tuple(self.shape)), axis=1)
        return np.asarray(self.origin + index * self.pitch)

    def _measure(self) -> npt.NDArray[np.float32]:
        """La distancia en cada cubo. Lejos de todo no se calcula: basta con una cota por abajo."""
        known = np.zeros(tuple(self.shape), dtype=np.float32)
        pending = np.ones(tuple(self.shape), dtype=bool)
        for stride in (4, 2, 1):
            axes = [np.arange(0, count + stride - 1, stride) for count in self.shape]
            corner = tuple(len(axis) for axis in axes)
            # Un bloque se mide si le queda dentro algún cubo por acotar.
            wanted = np.zeros(corner, dtype=bool)
            for start in itertools.product(range(stride), repeat=3):
                piece = pending[tuple(slice(first, None, stride) for first in start)]
                wanted[tuple(slice(0, count) for count in piece.shape)] |= piece
            blocks = np.flatnonzero(wanted)
            index = np.stack(np.unravel_index(blocks, corner), axis=1) * stride
            middle = self.origin + (index + (stride - 1) / 2) * self.pitch
            found = np.concatenate(
                [self.distance(some) for some in np.array_split(middle, len(middle) // 200_000 + 1)]
            )
            # La distancia no cambia más de lo que se anda: con eso se acota el bloque entero.
            reach = (stride - 1) * self.half
            bound = np.zeros(corner, dtype=np.float32)
            bound.reshape(-1)[blocks] = np.sign(found) * np.maximum(np.abs(found) - reach, 0)
            settled = np.zeros(corner, dtype=bool)
            settled.reshape(-1)[blocks] = (np.abs(found) - reach >= FAR_MM) | (stride == 1)
            for axis in range(3):
                bound, settled = (np.repeat(one, stride, axis=axis) for one in (bound, settled))
            whole = tuple(slice(0, count) for count in self.shape)
            now = pending & settled[whole]
            known[now] = bound[whole][now]
            pending &= ~now
        return known.reshape(-1)

    def around(self, at: Floats, reach: float) -> Ints:
        """Los cubos con el centro a menos de `reach` de un punto."""
        index = (at - self.origin) / self.pitch
        span = math.ceil(reach / self.pitch)
        ranges = [
            np.arange(max(0, int(middle) - span), min(int(count), int(middle) + span + 2))
            for middle, count in zip(index, self.shape, strict=True)
        ]
        grid = np.stack(np.meshgrid(*ranges, indexing="ij"), axis=-1).reshape(-1, 3)
        cells = np.asarray(grid @ self.steps, dtype=np.int64)
        return cells[np.linalg.norm(grid - index, axis=1) * self.pitch <= reach]


def widest_path(
    levels: _Levels, steps: Ints, starts: Ints, goal: npt.NDArray[np.bool_]
) -> Ints | None:
    """El camino cuyo punto más estrecho es el más ancho posible. En `levels`, -1 no se pisa.

    Se inunda desde los comienzos por niveles, del más ancho al más estrecho, así que la primera
    vez que se llega es por el mejor sitio.
    """
    parent = np.full(len(levels), -1, dtype=np.int32)
    pending: list[list[tuple[Ints, Ints]]] = [[] for _ in range(_LEVELS)]
    starts = starts[levels[starts] >= 0]
    for level in range(_LEVELS):
        some = starts[levels[starts] == level]
        pending[level].append((some, some))
    ways = np.concatenate([steps, -steps])
    for level in reversed(range(_LEVELS)):
        while pending[level]:
            batch, pending[level] = pending[level], []
            cells = np.concatenate([one for one, _ in batch])
            origins = np.concatenate([other for _, other in batch])
            fresh = parent[cells] < 0
            cells, first = np.unique(cells[fresh], return_index=True)
            if len(cells) == 0:
                continue
            parent[cells] = origins[fresh][first]
            reached = cells[goal[cells]]
            if len(reached):
                return _trace(parent, int(reached[0]))
            onward = (cells[:, None] + ways).reshape(-1)
            source = np.repeat(cells, len(ways))
            open_ = (levels[onward] >= 0) & (parent[onward] < 0)
            onward, source = onward[open_], source[open_]
            into = np.minimum(levels[onward], level)
            for lower in np.unique(into):
                chosen = into == lower
                pending[int(lower)].append((onward[chosen], source[chosen]))
    return None


def _trace(parent: npt.NDArray[np.int32], cell: int) -> Ints:
    path = [cell]
    while parent[cell] != cell:
        cell = int(parent[cell])
        path.append(cell)
    return np.array(path[::-1], dtype=np.int64)


# --- buscar por dónde pasa -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Line:
    """Un camino medido cada poco: sus puntos, hacia dónde va y el sitio que hay en cada uno."""

    points: Floats
    ways: Floats
    room: Floats


_NUDGES = np.array(list(itertools.product((-1, 0, 1), repeat=3)), dtype=np.float64)


def find_way(
    space: Space,
    starts: Ints,
    goal: npt.NDArray[np.bool_],
    diameter: float,
    extra: Flat | None = None,
) -> Way:
    """Un camino para un cable de ese diámetro. Con `extra`, además por él tiene que pasar eso."""
    radius = diameter / 2 - TOLERANCE_MM
    # Por un cubo con menos que esto en su centro no cabe la bola, esté donde esté dentro de él.
    least = radius - space.half
    certain = least >= 0
    least = max(least, 0.0)
    top = max(2 * radius, extra.corner if extra is not None else 0.0, least + 0.1)
    levels = np.clip((space.free - least) / (top - least) * _LEVELS, -1, _LEVELS - 1)
    levels = np.where(space.free < least, -1, np.floor(levels)).astype(np.int8)
    levels[space.rim] = -1
    best = Way(fits=False, certain=certain)
    for _ in range(_TRIES if extra is None else _PLUG_TRIES):
        cells = widest_path(levels, space.steps, starts, goal)
        if cells is None:
            return best
        line = _refined(space, cells)
        narrow = int(np.argmin(line.room))
        width = 2 * float(line.room[narrow])
        stuck: int | None = narrow
        if line.room[narrow] >= radius:
            stuck = extra(line) if extra is not None else None
            if stuck is None:
                return Way(True, width, _vec(line.points[narrow]))
        assert stuck is not None
        where = line.points[stuck]
        if width > best.width:
            best = Way(False, width, _vec(where), certain)
        blunt = extra.corner if extra is not None and line.room[narrow] >= radius else 0.0
        levels[_dead(space, cells, where, radius, blunt)] = -1
    return Way(False, best.width, best.at, certain=False)


def _dead(space: Space, cells: Ints, where: Floats, radius: float, blunt: float) -> Ints:
    """Los cubos que ya no hace falta probar: el punto que falla y lo estrecho de alrededor."""
    own = cells[np.linalg.norm(space.centres(cells) - where, axis=1) <= 1.5 * space.pitch]
    if blunt:
        # Lo que no pasa es más ancho que el cable: se cierra ese paso entero.
        return np.concatenate([own, space.around(where, blunt)])
    near = space.around(where, _PATCH_MM)
    near = near[(space.free[near] < radius) & (space.free[near] >= radius - space.half)]
    _, room = _centred(space, space.centres(near))
    return np.concatenate([own, near[room < radius]])


def _centred(space: Space, points: Floats) -> tuple[Floats, Floats]:
    """Cada punto, llevado al sitio más ancho de su cubo."""
    middle, best, room = points, points.copy(), space.distance(points)
    if len(points) == 0:
        return best, room
    step = space.pitch / 4
    for _ in range(4):
        tried = best[:, None] + _NUDGES * step
        tried = np.clip(
            tried, (middle - space.pitch / 2)[:, None], (middle + space.pitch / 2)[:, None]
        )
        found = space.distance(tried.reshape(-1, 3)).reshape(len(points), -1)
        chosen = np.argmax(found, axis=1)
        rows = np.arange(len(points))
        best, room = tried[rows, chosen], found[rows, chosen]
        step /= 2
    return best, room


def _refined(space: Space, cells: Ints) -> _Line:
    points, _ = _centred(space, space.centres(cells))
    line = _sampled(points)
    # Entre cubos vecinos el camino va a escalones: se lleva al centro del paso, sin moverlo a lo
    # largo, y se vuelve a medir.
    ways, room = _along(line), space.distance(line)
    narrow = np.flatnonzero(room < FAR_MM)
    axes = np.eye(3)[np.argmin(np.abs(ways[narrow]), axis=1)]
    side = np.cross(ways[narrow], axes)
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    other = np.cross(ways[narrow], side)
    best, room = line[narrow], room[narrow]
    turns = np.arange(8) * math.pi / 4
    for step in (0.2, 0.2, 0.2, 0.1, 0.1, 0.05, 0.05, 0.02):
        moves = np.cos(turns)[:, None, None] * side + np.sin(turns)[:, None, None] * other
        tried = np.concatenate([best[None], best + step * moves])
        found = space.distance(tried.reshape(-1, 3)).reshape(len(tried), -1)
        chosen, columns = np.argmax(found, axis=0), np.arange(len(best))
        best, room = tried[chosen, columns], found[chosen, columns]
    centred = line.copy()
    centred[narrow] = best
    options = [_sampled(centred), line]
    lines = [_Line(option, _along(option), space.distance(option)) for option in options]
    return max(lines, key=lambda one: float(one.room.min()))


def _sampled(points: Floats) -> Floats:
    """La misma línea, con un punto cada poco."""
    pieces = [points[:1]]
    for start, end in itertools.pairwise(points):
        count = math.ceil(float(np.linalg.norm(end - start)) / _SAMPLE_MM)
        pieces.append(start + (end - start) * (np.arange(1, count + 1) / max(count, 1))[:, None])
    return np.concatenate(pieces)


def _along(line: Floats) -> Floats:
    """Hacia dónde va en cada punto, mirando a milímetro y medio: de cerca va a escalones."""
    index, span = np.arange(len(line)), round(1.5 / _SAMPLE_MM)
    ways = line[np.minimum(index + span, len(line) - 1)] - line[np.maximum(index - span, 0)]
    long = np.linalg.norm(ways, axis=1, keepdims=True)
    return np.where(long > 1e-9, ways / np.maximum(long, 1e-9), (0.0, 0.0, 1.0))


def _vec(values: Floats) -> Vec3:
    x, y, z = (round(float(value), 2) + 0.0 for value in values)
    return x, y, z


# --- lo que no es redondo ------------------------------------------------------------------------


class Flat:
    """Si algo de frente rectangular (un enchufe, unos cables en fila) pasa por un camino.

    Se mira corte a corte, con su largo: sin él, en una pared fina bastaría con ponerse de lado.
    Que entre girado en un corte no obliga a que lo haga en el siguiente.
    """

    def __init__(self, distance: _Distance, width: float, thick: float, length: float) -> None:
        self._distance = distance
        #: Hasta dónde se mira a cada lado del corte. Más largo pediría que el camino fuera recto.
        self._ahead = min(length / 2, 0.6 * width)
        self._half = np.array([width / 2, thick / 2])
        #: Lo que puede ladearse, por milímetro de largo, sin que lo ancho pase a ser lo largo.
        self._lean = min(0.45, 2 * self._ahead / width)
        #: Con este sitio alrededor pasa de cualquier manera.
        self.corner = math.hypot(width, thick) / 2
        # Uno enorme se mira con menos detalle: si no, la memoria crece con su tamaño.
        self._coarse = max(1.0, width / 25)
        self._spacing = min(0.4, thick / 5) * self._coarse
        self._count = math.ceil((2 * self.corner + 2 * _ASIDE_MM) / self._spacing)
        self._line = np.arange(-self._count, self._count + 1) * self._spacing
        self._cloud = self._filled(0.6)
        slides = np.stack(
            np.meshgrid(
                np.linspace(-1, 1, max(5, math.ceil(width / 0.5 / self._coarse))),
                np.linspace(-1, 1, 9),
            ),
            axis=-1,
        ).reshape(-1, 2)
        # Por el camino va el cable: el enchufe no puede irse lejos de él.
        spots = slides * (self._half + _ASIDE_MM)
        turns = np.radians(np.arange(0, 180, 4))
        self._poses = np.array([(*spot, turn) for turn in turns for spot in spots])
        placed = self._placed(self._poses, self._cloud)
        nearest = np.rint(placed / self._spacing).astype(np.int64) + self._count
        self._table = nearest[..., 0] * len(self._line) + nearest[..., 1]

    def __call__(self, path: _Line) -> int | None:
        around = self._distance(path.points)
        # Lo más estrecho, primero, y un corte cada poco: los de al lado dicen lo mismo.
        tight = np.flatnonzero(around < self.corner)
        tight = tight[np.argsort(around[tight], kind="stable")]
        while len(tight):
            index = int(tight[0])
            tight = tight[np.abs(tight - index) * _SAMPLE_MM > _CUTS_MM]
            # Detrás del primer punto no hay cable: ahí empieza.
            behind = min(self._ahead, index * _SAMPLE_MM)
            point, way = path.points[index], path.ways[index]
            if not any(self._passes(point, one, behind) for one in (self._open(point, way), way)):
                return index
        return None

    def _open(self, point: Floats, way: Floats) -> Floats:
        """Hacia dónde está más despejado: en una pared fina, el camino la cruza de través."""
        ways = _HEMISPHERE * np.where(_HEMISPHERE @ way < 0, -1.0, 1.0)[:, None]
        along = np.linspace(-self._ahead, self._ahead, 13)
        at = point + along[None, :, None] * ways[:, None]
        room = self._distance(at.reshape(-1, 3)).reshape(len(ways), -1)
        return np.asarray(ways[int(np.argmax(np.minimum(room, self.corner).sum(axis=1)))])

    def _filled(self, spacing: float) -> Floats:
        spacing *= self._coarse
        sides = [
            np.linspace(-half, half, max(4, math.ceil(2 * half / spacing) + 1))
            for half in self._half
        ]
        return np.stack(np.meshgrid(*sides), axis=-1).reshape(-1, 2)

    def _placed(self, poses: Floats, cloud: Floats) -> Floats:
        """El rectángulo, por puntos, en cada postura: desplazado y luego girado."""
        spots = poses[:, None, :2] + cloud
        cosine, sine = np.cos(poses[:, 2:3]), np.sin(poses[:, 2:3])
        return np.stack(
            [
                spots[..., 0] * cosine - spots[..., 1] * sine,
                spots[..., 0] * sine + spots[..., 1] * cosine,
            ],
            axis=-1,
        )

    def _passes(self, point: Floats, way: Floats, behind: float) -> bool:
        """Si alguna postura del enchufe cabe en ese corte. El camino puede ir algo torcido."""
        frame = np.stack([*_across(way), way])

        def room(poses: Floats, spacing: float, layer: float) -> Floats:
            """El sitio en cada punto, por postura: desplazado, girado y ladeado en dos ejes."""
            flat = self._placed(poses, self._filled(spacing))
            layers = max(4, math.ceil((behind + self._ahead) / layer) + 1)
            along = np.linspace(-behind, self._ahead, layers)
            ahead = np.concatenate([poses[:, 3:], np.ones((len(poses), 1))], axis=1)
            ahead /= np.linalg.norm(ahead, axis=1, keepdims=True)
            side = np.array([1.0, 0.0, 0.0]) - ahead[:, :1] * ahead
            side /= np.linalg.norm(side, axis=1, keepdims=True)
            other = np.cross(ahead, side)
            local = (
                flat[:, None, :, :1] * side[:, None, None]
                + flat[:, None, :, 1:] * other[:, None, None]
                + along[None, :, None, None] * ahead[:, None, None]
            )
            at = point + local.reshape(-1, 3) @ frame
            return self._distance(at).reshape(len(poses), -1)

        poses = self._likely(point, frame, behind)
        if len(poses) == 0:
            return False
        best = _overlap(room(poses, 0.8, _LAYER_MM))
        step = np.array([0.4, 0.4, 0.07, 0.1, 0.1])
        moves = np.concatenate([np.eye(5), -np.eye(5)])
        limit = np.array([*self._half + _ASIDE_MM, np.inf, self._lean, self._lean])
        for _ in range(16):
            tried = np.clip(poses[:, None] + moves * step, -limit, limit)
            found = _overlap(room(tried.reshape(-1, 5), 0.8, _LAYER_MM)).reshape(len(poses), -1)
            move, rows = np.argmin(found, axis=1), np.arange(len(poses))
            better = found[rows, move] < best
            poses = np.where(better[:, None], tried[rows, move], poses)
            best = np.minimum(best, found[rows, move])
            if best.min() == 0:
                break
            if not better.any():
                step = step / 2
        # Los puntos sueltos solo eligen la postura: lo que vale es mirarla de cerca.
        closest = poses[[int(np.argmin(best))]]
        return bool(room(closest, 0.3, 0.6).min() >= -TOLERANCE_MM)

    def _likely(self, point: Floats, frame: Floats, behind: float) -> Floats:
        """Las posturas que más se acercan a caber, sacadas de unos cortes en rejilla."""
        first, second = np.meshgrid(self._line, self._line, indexing="ij")
        plane = point + first[..., None] * frame[0] + second[..., None] * frame[1]
        along = np.linspace(-behind, self._ahead, math.ceil((behind + self._ahead) / _LAYER_MM) + 1)
        layers = np.concatenate([(plane + ahead * frame[2]).reshape(-1, 3) for ahead in along])
        image = self._distance(layers).reshape(len(along), -1).min(axis=0)
        room = image[self._table]
        chosen = np.argsort(_overlap(room))[:5]
        chosen = chosen[room[chosen].min(axis=1) > -1.0]
        return np.concatenate([self._poses[chosen], np.zeros((len(chosen), 2))], axis=1)


def _overlap(room: Floats) -> Floats:
    """Cuánto se mete en la pieza cada postura. Suma todos los puntos: el peor solo engaña, porque
    al apartar una esquina se mete otra."""
    return np.asarray((np.minimum(room, 0) ** 2).sum(axis=1))


def _across(way: Floats) -> tuple[Floats, Floats]:
    side = np.cross(way, np.eye(3)[int(np.argmin(np.abs(way)))])
    side /= np.linalg.norm(side)
    return side, np.cross(way, side)


def bundle(count: int, diameter: float) -> float:
    """El círculo que rodea varios cables iguales. Hasta siete es exacto; más, por arriba."""
    exact = {1: 1.0, 2: 2.0, 3: 2.155, 4: 2.415, 5: 2.702, 6: 3.0, 7: 3.0}
    return diameter * exact.get(count, 1 + math.sqrt(4 * count / 3))


# --- el informe ----------------------------------------------------------------------------------


def check_cables(mesh: Mesh, mounting: Mounting, z_offset: float) -> list[Finding]:
    if not mounting.cables or len(mesh.triangles) == 0:
        return []
    return _Checker(mesh, mounting, z_offset).run()


class _Checker:
    def __init__(self, mesh: Mesh, mounting: Mounting, z_offset: float) -> None:
        import cadquery as cq

        to_part = cq.Location(0, 0, z_offset) * mounting.to_script()
        self._to_part = _matrix(to_part.wrapped.Transformation())
        self._leads = mounting.cables
        self._units = {
            unit.unit: solids_distance(
                unit.as_component().solids, self._to_part @ _pose(unit.at, unit.rotate)
            )
            for unit in mounting.units
        }
        corners = [self._corners(unit) for unit in mounting.units]
        points = np.concatenate([mesh.vertices, *corners])
        least = min(lead.diameter for lead in self._leads) / 2
        self._space = Space(
            mesh_distance(mesh),
            list(self._units.values()),
            points.min(axis=0),
            points.max(axis=0),
            least,
        )
        self._known: dict[tuple[object, ...], Way] = {}

    def _corners(self, unit: Mounted) -> Floats:
        box = np.array(list(itertools.product(*zip(*unit.as_component().bounds, strict=True))))
        pose = self._to_part @ _pose(unit.at, unit.rotate)
        return np.asarray(box @ pose[:3, :3].T + pose[:3, 3])

    def run(self) -> list[Finding]:
        return [finding for lead in self._leads for finding in self._check(lead)]

    def _check(self, lead: Lead) -> list[Finding]:
        spots = dict.fromkeys(self._spots(lead))
        where = "inside" if lead.inside else "out"
        name = f"{_listed(lead.wires)} ({lead.unit} to {lead.to})"
        ways = {spot: self._way(lead, spot, lead.diameter) for spot in spots}
        worst = min(ways, key=lambda spot: (ways[spot].fits, ways[spot].width))
        way = ways[worst]
        if not way.fits:
            return [self._blocked(lead, worst, way, name, where)]
        if lead.plugs:
            tries = [self._way(lead, worst, lead.diameter, plug) for plug in lead.plugs]
            if not any(one.fits for one in tries):
                return [self._no_plug(lead, tries, name)]
        if len(lead.wires) > 1:
            together = self._together(lead, worst)
            if not together.fits:
                return [
                    _finding(
                        Severity.WARNING,
                        f"{name}: each wire has a way {where}, but not the {len(lead.wires)} "
                        "together: make it wider, or a hole for each",
                        together.at,
                    )
                ]
        plug = " with its plug" if lead.plugs else ""
        said = f"{name}: there is a way {where}{plug} for ⌀{lead.diameter:g} mm"
        if lead.assumed:
            said += f", what a common wire of that gauge measures ({HOOK_UP_SOURCE})"
        vague = [
            unit
            for unit, places in ((lead.unit, lead.starts), (lead.to, lead.stops))
            if any(place is None or self._buried(unit, place) for place in places)
        ]
        if vague:
            said += (
                f". Nobody has said where the wires leave {_listed(vague)}, so it may start on "
                "the wrong side: give the `place` of the pins"
            )
        return [_finding(Severity.NOTE if vague else Severity.OK, said, way.at)]

    def _blocked(self, lead: Lead, spot: _Spot, way: Way, name: str, where: str) -> Finding:
        covered = self._covered(lead, spot)
        if covered is not None:
            return _finding(
                Severity.ERROR,
                f"{name}: there is no room for ⌀{lead.diameter:g} mm where it leaves {covered[0]}",
                covered[1],
            )
        text = f"{name}: there is no way {where} for ⌀{lead.diameter:g} mm"
        if way.width >= 0.1:
            text += f"; the widest one found lets ⌀{way.width:.1f} mm through"
        if not way.certain:
            return _finding(
                Severity.WARNING, f"{text}, but not everywhere has been looked at: check it", way.at
            )
        if lead.assumed and self._way(lead, spot, lead.copper + 2 * TOLERANCE_MM).fits:
            return _finding(
                Severity.WARNING,
                f"{text}. That is what a common wire of its gauge measures: say in `outer_mm` what "
                "yours does, or make the way wider",
                way.at,
            )
        return _finding(Severity.ERROR, text, way.at)

    def _no_plug(self, lead: Lead, tries: Sequence[Way], name: str) -> Finding:
        sizes = " or ".join(f"{width:g} × {thick:g} mm" for width, thick, _ in lead.plugs)
        return _finding(
            Severity.ERROR,
            f"{name}: the wire has a way out, but its plug fits through none of those found "
            f"({sizes}): open a slot for it",
            next((one.at for one in tries if one.at is not None), None),
        )

    # --- buscar ---

    def _spots(self, lead: Lead) -> list[_Spot]:
        stops = lead.stops or (None,) * len(lead.wires)
        return list(zip(lead.starts, stops, strict=True))

    def _way(self, lead: Lead, spot: _Spot, diameter: float, plug: PlugSize | None = None) -> Way:
        # El enchufe se pasa antes de poner los componentes: a él solo le estorba la pieza.
        extra = (
            None if plug is None else Flat(self._space.part, max(plug[:2]), min(plug[:2]), plug[2])
        )
        return self._search(lead, spot, diameter, extra, plug)

    def _together(self, lead: Lead, spot: _Spot) -> Way:
        """Todos a la vez: en un mazo redondo o, si no cabe, uno al lado de otro."""
        count, each = len(lead.wires), lead.diameter
        round_ = self._search(lead, spot, bundle(count, each), None, None)
        if round_.fits or count * each > _WIDEST_ROW_MM:
            return round_
        row = Flat(self._space.distance, count * each, each, _ROW_MM)
        flat = self._search(lead, spot, each, row, ("row", count))
        return flat if flat.fits or flat.at is not None else round_

    def _search(
        self,
        lead: Lead,
        spot: _Spot,
        diameter: float,
        extra: Flat | None,
        kind: object,
    ) -> Way:
        key = (lead.unit, lead.to if lead.inside else None, spot, diameter, kind)
        if key not in self._known:
            starts = self._around(lead.unit, spot[0], diameter)
            goal = self._space.outside
            if lead.inside:
                goal = np.zeros_like(goal)
                goal[self._around(lead.to, spot[1], diameter)] = True
            self._known[key] = find_way(self._space, starts, goal, diameter, extra)
        return self._known[key]

    def _around(self, unit: str, place: Vec3 | None, diameter: float) -> Ints:
        """Los cubos donde puede empezar el cable: junto a su salida, o junto a la unidad."""
        reach = diameter / 2 + self._space.half + 0.3
        if place is not None and not self._buried(unit, place):
            return self._space.around(self._moved(place), reach)
        # Solo cerca de algo hay cubos junto a la unidad: los demás ni se miden.
        near = np.flatnonzero((self._space.free > -TOLERANCE_MM) & (self._space.free <= reach))
        return near[self._units[unit](self._space.centres(near)) <= reach]

    def _moved(self, place: Vec3) -> Floats:
        return np.asarray(self._to_part[:3, :3] @ np.array(place) + self._to_part[:3, 3])

    def _buried(self, unit: str, place: Vec3) -> bool:
        return float(self._units[unit](self._moved(place)[None])[0]) < -BURIED_MM

    def _covered(self, lead: Lead, spot: _Spot) -> tuple[str, Vec3 | None] | None:
        """La unidad de la que el cable no puede ni salir, porque la pieza la tapa."""
        for unit, place in zip((lead.unit, lead.to), spot, strict=True):
            if unit == lead.to and not lead.inside:
                continue
            cells = self._around(unit, place, lead.diameter)
            radius = lead.diameter / 2 - TOLERANCE_MM
            free = self._space.free[cells]
            if bool((free >= radius).any()):
                continue
            # Solo en estos puede haber sitio sin que se vea desde su centro.
            _, room = _centred(
                self._space, self._space.centres(cells[free >= radius - self._space.half])
            )
            if not bool((room >= radius).any()):
                return unit, None if place is None else _vec(self._moved(place))
        return None


#: Por dónde sale un cable y, si no deja el cuerpo, por dónde entra al otro lado.
_Spot = tuple[Vec3 | None, Vec3 | None]


def _listed(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _finding(severity: Severity, message: str, at: Vec3 | None) -> Finding:
    return Finding(check="cables", severity=severity, message=message, at=at)
