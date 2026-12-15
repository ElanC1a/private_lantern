"""Small synthetic rooms (built here from fixed seeds) and two of the shipped demo pairs, for
test_rules.py and the benchmarks' tests.

Until 9 Dec 2026 this was golden.py, with reference outputs of the comparison as it was before the
switches of CompareOptions that came after `point_errors`, which those switches off had to give;
the switches and the reference went together.
"""

import json
from pathlib import Path

import numpy as np

from changes.alignment import Alignment
from changes.tests.room import sample_room
from models import RoomModel

HERE = Path(__file__).resolve().parent
DEMO = HERE.parents[2] / "frontend" / "public" / "demo"
DEMO_ROOMS = ("seminar-room", "student-lounge")
IDENTITY = Alignment(1.0, np.eye(3), np.zeros(3))


class TieredModel(RoomModel):
    """RoomModel with the per-point fields of AR reconstructions with gap fill."""

    point_errors: list[float] | None = None
    point_tiers: list[int] | None = None


def _box(seed, size, centre, spacing=0.05):
    """A box's top and four sides, about one point per spacing², standing at `centre` (x, floor, z)."""
    rng = np.random.default_rng(seed)
    w, h, d = size
    faces = [((-w / 2, h, -d / 2), (w, 0, 0), (0, 0, d)), ((-w / 2, 0, -d / 2), (w, 0, 0), (0, h, 0)),
             ((-w / 2, 0, d / 2), (w, 0, 0), (0, h, 0)), ((-w / 2, 0, -d / 2), (0, 0, d), (0, h, 0)),
             ((w / 2, 0, -d / 2), (0, 0, d), (0, h, 0))]
    points = []
    for corner, u, v in faces:
        u, v = np.asarray(u, float), np.asarray(v, float)
        count = max(int(np.linalg.norm(u) * np.linalg.norm(v) / spacing**2), 4)
        ab = rng.random((count, 2))
        points.append(np.asarray(corner) + ab[:, :1] * u + ab[:, 1:] * v)
    return np.vstack(points) + np.asarray(centre, float)


def dense_room(seed):
    """sample_room with five times the points: about 10 cm apart, as an AR model."""
    return np.vstack([sample_room(seed * 10 + k) for k in range(5)])


def _plain(points):
    return RoomModel(points=np.asarray(points).tolist())


def _tiered(points, errors, tiers):
    return TieredModel(points=np.asarray(points).tolist(), point_errors=list(map(float, errors)),
                       point_tiers=list(map(int, tiers)))


def scenes():
    """{name: (before, after, after_to_before)}, all metres-like (AR-sized) except the demo rooms."""
    result = {}
    crate = (0.4, 0.4, 0.4)
    chair = (0.5, 0.9, 0.5)

    before = np.vstack((dense_room(1), _box(1, chair, (1.5, 0, 1.5))))
    after = np.vstack((dense_room(2), _box(2, chair, (2.8, 0, 2.2))))
    result["moved chair"] = (_plain(before), _plain(after), IDENTITY)

    rng = np.random.default_rng(3)
    ghost = _box(4, chair, (1.5, 0, 1.5))
    ghost = ghost[rng.random(len(ghost)) < 0.3]
    result["moved chair, ghost"] = (_plain(before), _plain(np.vstack((after, ghost))), IDENTITY)

    fragment = _box(5, chair, (2.8, 0, 2.2))
    fragment = fragment[fragment[:, 1] > 0.6]
    result["moved chair, fragment"] = (_plain(before), _plain(np.vstack((dense_room(2), fragment))), IDENTITY)

    against_wall = np.vstack((dense_room(1), _box(6, (0.6, 1.1, 0.5), (3.0, 0, 0.3))))
    result["cabinet against the wall"] = (_plain(against_wall), _plain(dense_room(2)), IDENTITY)

    crates = np.vstack((dense_room(1), _box(7, crate, (1.0, 0, 3.0)), _box(8, crate, (5.5, 0, 3.0))))
    result["two crates"] = (_plain(crates), _plain(np.vstack((dense_room(2), _box(9, crate, (2.0, 0, 3.0))))), IDENTITY)

    noisy = _box(10, chair, (2.8, 0, 2.2)) + np.random.default_rng(11).normal(0, 0.1, (1, 3))
    room = dense_room(2)
    errors = np.r_[np.full(len(room), 0.02), np.full(len(noisy), 0.10)]
    tiers = np.r_[np.zeros(len(room), int), np.ones(len(noisy), int)]
    result["moved into gap fill"] = (_plain(before), _tiered(np.vstack((room, noisy)), errors, tiers), IDENTITY)

    turned = Alignment(1.3, np.array([[0.0, 0, 1], [0, 1, 0], [-1, 0, 0]]), np.array([0.5, 0.1, -0.2]))
    local = ((after - turned.translation) @ turned.rotation) / turned.scale
    result["moved chair, scaled and turned"] = (_plain(before), _plain(local), turned)

    for name in DEMO_ROOMS:
        if (DEMO / name).is_dir():
            result[f"demo {name}"] = _demo(name)
    return result


def _demo(name):
    folder = DEMO / name
    comparison = json.loads((folder / "comparison.json").read_text())
    transform = comparison["after_to_before"]
    alignment = Alignment(transform["scale"], np.asarray(transform["rotation"]), np.asarray(transform["translation"]))
    before = RoomModel.model_validate_json((folder / "before" / "model.json").read_text())
    after = RoomModel.model_validate_json((folder / "after" / "model.json").read_text())
    return before, after, alignment
