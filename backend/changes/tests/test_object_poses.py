"""Furniture that is turned, tipped over, inverted or swapped, end to end through compare().

Every scan samples the room and its furniture independently and adds per-point noise. The after
scan also gets its own yaw, origin and scale, as an independent reconstruction would. Positions
are checked horizontally: parts within a few decimetres of the sparse floor merge into it, so the
height of a reported centroid depends on which parts stay visible.
"""

import functools

import numpy as np
import pytest

from changes import compare
from changes.matching import match_moves
from changes.tests.room import model, sample_room

SPOT = np.array([2.0, 0, 1.5])
OTHER = np.array([5.5, 0, 1.0])
# Surface points per square metre on furniture. Changed furniture has to stay a modest share
# of the scan, or the trimmed alignment can no longer separate it from the room.
DENSITY = 150


def _yaw(degrees):
    """Rotation about the vertical axis."""
    c, s = np.cos(np.deg2rad(degrees)), np.sin(np.deg2rad(degrees))
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _tip(degrees):
    """Rotation about the horizontal X axis: 90 tips an object over, 180 turns it upside down."""
    c, s = np.cos(np.deg2rad(degrees)), np.sin(np.deg2rad(degrees))
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def _surfaces(seed, rectangles, density=DENSITY):
    """Sample axis-aligned rectangles with a number of points proportional to their area."""
    rng = np.random.default_rng(seed)
    samples = []
    for low, high in rectangles:
        area = np.prod(np.sort(np.subtract(high, low))[1:])
        samples.append(rng.uniform(low, high, (max(int(area * density), 4), 3)))
    return np.vstack(samples)


def _box(low, high):
    """The six faces of an axis-aligned box."""
    (x0, y0, z0), (x1, y1, z1) = low, high
    return [
        ((x0, y0, z0), (x1, y1, z0)), ((x0, y0, z1), (x1, y1, z1)),
        ((x0, y0, z0), (x0, y1, z1)), ((x1, y0, z0), (x1, y1, z1)),
        ((x0, y0, z0), (x1, y0, z1)), ((x0, y1, z0), (x1, y1, z1)),
    ]


def _chair(seed):
    """A 0.45 m chair with a backrest along -Z: its footprint has no rotational symmetry."""
    w, leg = 0.225, 0.02
    parts = _box((-w, 0.42, -w), (w, 0.45, w)) + _box((-w, 0.45, -w), (w, 0.95, -w + 0.03))
    for x in (-w + leg, w - leg):
        for z in (-w + leg, w - leg):
            parts += _box((x - leg, 0, z - leg), (x + leg, 0.42, z + leg))[:4]
    return _surfaces(seed, parts)


def _cabinet(seed):
    """A tall closed cabinet, 0.5 x 1.5 x 0.35 m."""
    return _surfaces(seed, _box((-0.25, 0, -0.175), (0.25, 1.5, 0.175)), density=DENSITY / 2)


def _crate(seed):
    """A 0.5 x 0.6 x 0.4 m box. Much lower boxes merge into the floor, see _scan."""
    return _surfaces(seed, _box((-0.25, 0, -0.2), (0.25, 0.6, 0.2)))


def _stool(seed):
    """A round stool: a 0.4 m seat on a central post, the same under every yaw."""
    rng = np.random.default_rng(seed)

    def disk(y):
        count = int(np.pi * 0.2**2 * DENSITY)
        radius, angle = 0.2 * np.sqrt(rng.uniform(0, 1, count)), rng.uniform(0, 2 * np.pi, count)
        return np.c_[radius * np.cos(angle), np.full(count, y), radius * np.sin(angle)]

    def tube(radius, low, high):
        count = int(2 * np.pi * radius * (high - low) * DENSITY)
        angle = rng.uniform(0, 2 * np.pi, count)
        return np.c_[radius * np.cos(angle), rng.uniform(low, high, count), radius * np.sin(angle)]

    return np.vstack((disk(0.45), disk(0.4), tube(0.2, 0.4, 0.45), tube(0.05, 0, 0.4)))


def _place(points, at, rotation=np.eye(3)):
    """Rotate an object, then stand it on the floor with its footprint centred on `at`."""
    turned = points @ rotation.T
    low, high = turned.min(axis=0), turned.max(axis=0)
    return turned - [(low[0] + high[0]) / 2, low[1], (low[2] + high[2]) / 2] + at


def _scan(seed, objects, transform_seed=None):
    """One reconstruction: room, objects and noise, optionally in its own similarity frame."""
    rng = np.random.default_rng(seed + 100)
    # Points within about 1.5 local point spacings of the room count as unchanged, and
    # sample_room's floor has about 11 points per square metre, which hides anything lower than
    # about 0.45 m. Densify the floor where furniture stands so that seats and fallen objects
    # stay distinguishable from it (they still lose their lowest 0.2-0.3 m).
    floor = rng.uniform((0.5, 0, 0.5), (6.5, 0, 3.5), (400, 3))
    points = np.vstack([sample_room(seed), floor, *objects])
    points = points + rng.normal(0, 0.01, points.shape)
    if transform_seed is None:
        return points
    frame = np.random.default_rng(transform_seed)
    rotation = _yaw(frame.uniform(-180, 180))
    scale, shift = frame.uniform(0.5, 3), frame.uniform(-5, 5, 3)
    return ((points - shift) @ rotation) / scale


def _compare(before_objects, after_objects, transform_seed=1):
    """Compare two furnished scans; the after scan has a random global similarity transform.

    The transform seeds are fixed. Alignment accuracy across frames is test_alignment's concern.
    """
    before = _scan(1, before_objects)
    after = _scan(2, after_objects, transform_seed)
    return compare(model(before), model(after))


def _distance(position, at):
    """Horizontal distance in metres between a reported position and a floor spot."""
    return np.hypot(position[0] - at[0], position[2] - at[2])


def _reported(changes):
    """Every reported position, including where moved objects came from."""
    return [p for c in changes for p in (c.position, c.previous_position) if p is not None]


def _only_near(changes, spots, radius):
    """Something is reported at every spot and nothing is reported anywhere else."""
    positions = _reported(changes)
    near_any = all(min(_distance(p, spot) for spot in spots) <= radius for p in positions)
    covers_all = all(any(_distance(p, spot) <= radius for p in positions) for spot in spots)
    return near_any and covers_all


def _single_move(changes, previous, current, tolerance):
    return (
        [c.kind for c in changes] == ["moved"]
        and _distance(changes[0].previous_position, previous) <= tolerance
        and _distance(changes[0].position, current) <= tolerance
    )


@functools.cache
def _scenario(name):
    """Run each end-to-end comparison once; strict and desired-behaviour tests share it."""
    if name == "turned 30":
        # With these samples the slivers left by a slight turn do not pair up (see below).
        return _compare([_place(_chair(11), SPOT)], [_place(_chair(21), SPOT, _yaw(30))])
    chair, other_chair = _place(_chair(10), SPOT), _chair(20)
    after = {
        "turned 90": [_place(other_chair, SPOT, _yaw(90))],
        "moved and turned": [_place(other_chair, OTHER, _yaw(60))],
        "fallen in place": [_place(other_chair, SPOT, _tip(90))],
        "fallen backwards": [_place(other_chair, SPOT + [0, 0, 0.6], _tip(-90))],
        "upside down": [_place(other_chair, SPOT, _tip(180))],
        "jitter": [_place(other_chair, SPOT + [0.03, 0, -0.02], _yaw(3))],
    }[name]
    return _compare([chair], after)


@pytest.mark.parametrize("name", ["turned 30", "turned 90"])
def test_chair_turned_in_place_is_reported_there(name):
    """Turning a chair about the vertical axis changes the room at the chair and nowhere else."""
    changes = _scenario(name)
    assert changes
    assert _only_near(changes, [SPOT], 0.4)


def test_chair_turned_a_quarter_in_place_is_one_move():
    """At 90 degrees the backrest is a separate region that reappears beside the seat."""
    changes = _scenario("turned 90")
    assert [c.kind for c in changes] == ["moved"]
    assert _distance(changes[0].previous_position, SPOT) <= 0.4
    assert _distance(changes[0].position, SPOT) <= 0.4


def test_chair_turned_slightly_in_place_is_one_change():
    """At 30 degrees most of the chair still overlaps itself. The leftover slivers next to the
    floor lie in its band and are left out (CompareOptions.floor_plane); with these samples one
    before-only sliver of the backrest remains (without that switch: a missing and a new one)."""
    assert len(_scenario("turned 30")) == 1


def test_chair_moved_and_turned_is_one_move():
    changes = _scenario("moved and turned")
    assert _single_move(changes, SPOT, OTHER, 0.25)


@pytest.mark.parametrize("name, lying_at", [("fallen in place", SPOT), ("fallen backwards", SPOT + [0, 0, 0.6])])
def test_fallen_chair_is_reported_where_it_stood_and_lies(name, lying_at):
    """A chair tipped onto its front or back is a change at both places and only there."""
    changes = _scenario(name)
    assert _only_near(changes, [SPOT, lying_at], 0.5)
    # The upright chair is gone from where it stood.
    departures = [c.previous_position or c.position for c in changes if c.kind != "new"]
    assert any(_distance(p, SPOT) <= 0.3 for p in departures)


@pytest.mark.xfail(
    strict=True,
    reason="match_moves only tries rotations about the vertical axis and compares vertical spread: "
    "a tipped chair has a different height profile, so it is reported as missing plus new.",
)
@pytest.mark.parametrize("name, lying_at", [("fallen in place", SPOT), ("fallen backwards", SPOT + [0, 0, 0.6])])
def test_fallen_chair_is_one_move(name, lying_at):
    assert _single_move(_scenario(name), SPOT, lying_at, 0.4)


def test_chair_upside_down_is_reported_in_place():
    changes = _scenario("upside down")
    assert changes
    assert _only_near(changes, [SPOT], 0.5)


@pytest.mark.xfail(
    strict=True,
    reason="Turning upside down is a rotation about a horizontal axis, which match_moves never "
    "tries; the parts that do not overlap are reported as missing and new.",
)
def test_chair_upside_down_is_one_move():
    assert _single_move(_scenario("upside down"), SPOT, SPOT, 0.4)


def test_small_jitter_is_not_a_change():
    """A chair nudged by 3 cm and 3 degrees is the same chair in the same place.

    This is also the baseline for the other scenes: independent samples, noise and the global
    transform alone do not produce changes.
    """
    assert _scenario("jitter") == []


def test_round_stool_turned_in_place_is_not_a_change():
    """Turning a rotationally symmetric object leaves the room unchanged."""
    assert _compare([_place(_stool(10), SPOT)], [_place(_stool(20), SPOT, _yaw(50))]) == []


def test_matching_pairs_turned_but_not_tipped_shapes():
    """By design, match_moves only accepts turns about the vertical axis."""
    chair = _chair(10)
    turned = _place(_chair(20), [3, 0, 0], _yaw(75))
    tipped = _place(_chair(20), [3, 0, 0], _tip(90))
    inverted = _place(_chair(20), [3, 0, 0], _tip(180))
    assert [c.kind for c in match_moves([chair], [turned])] == ["moved"]
    assert [c.kind for c in match_moves([chair], [tipped])] == ["missing", "new"]
    assert [c.kind for c in match_moves([chair], [inverted])] == ["missing", "new"]


@pytest.mark.xfail(
    strict=True,
    reason="Matching restricts orientation to yaw, so the only candidate pair is still rejected "
    "when the object was tipped over or turned upside down.",
)
@pytest.mark.parametrize("degrees", [90, 180])
def test_matching_pairs_a_tipped_object_with_its_only_candidate(degrees):
    changes = match_moves([_chair(10)], [_place(_chair(20), [3, 0, 0], _tip(degrees))])
    assert [c.kind for c in changes] == ["moved"]


def test_one_of_two_identical_chairs_moved():
    """Only the chair that left its spot is paired with the new location."""
    stays, leaves, arrives = SPOT, np.array([2.0, 0, 3.0]), OTHER
    changes = _compare(
        [_place(_chair(10), stays), _place(_chair(11), leaves)],
        [_place(_chair(20), stays), _place(_chair(21), arrives, _yaw(120))],
    )
    assert _single_move(changes, leaves, arrives, 0.2)


def test_matching_does_not_guess_between_identical_chairs():
    """Each departed chair fits each arrived chair, so no pairing is better than another."""
    departed = [_chair(10), _chair(11) + [0, 0, 1.5]]
    arrived = [_place(_chair(20), [3, 0, 0], _yaw(90)), _place(_chair(21), [3, 0, 1.5], _yaw(-30))]
    assert [c.kind for c in match_moves(departed[:1], arrived[:1])] == ["moved"]
    assert sorted(c.kind for c in match_moves(departed, arrived)) == ["missing", "missing", "new", "new"]


def test_two_identical_chairs_moved_are_not_paired_by_guess():
    """With two equally good pairings, report both as missing and new instead of guessing."""
    old, new = [SPOT, np.array([2.0, 0, 3.0])], [OTHER, np.array([4.2, 0, 1.0])]
    changes = _compare(
        [_place(_chair(10), old[0]), _place(_chair(11), old[1])],
        [_place(_chair(20), new[0], _yaw(90)), _place(_chair(21), new[1], _yaw(-30))],
    )
    assert sorted(c.kind for c in changes) == ["missing", "missing", "new", "new"]
    for kind, spots in (("missing", old), ("new", new)):
        positions = [c.position for c in changes if c.kind == kind]
        assert all(min(_distance(p, spot) for p in positions) <= 0.25 for spot in spots)


def test_simultaneous_move_fall_removal_and_addition():
    """Four unrelated changes in one room are all reported at their own places."""
    chair_from, chair_to = np.array([1.5, 0, 1.0]), np.array([3.2, 0, 1.0])
    cabinet_stands, cabinet_lies = np.array([5.8, 0, 1.0]), np.array([5.8, 0, 2.0])
    stool, crate = np.array([1.5, 0, 3.0]), np.array([3.2, 0, 3.0])
    before = [_place(_chair(10), chair_from), _place(_cabinet(11), cabinet_stands), _place(_stool(12), stool)]
    after = [
        _place(_chair(20), chair_to, _yaw(-45)),
        _place(_cabinet(21), cabinet_lies, _tip(90)),
        _place(_crate(22), crate),
    ]
    changes = _compare(before, after, transform_seed=7)

    moved = [c for c in changes if c.kind == "moved"]
    assert len(moved) == 1 and _single_move(moved, chair_from, chair_to, 0.2)
    assert any(c.kind == "missing" and _distance(c.position, stool) <= 0.2 for c in changes)
    assert any(c.kind == "new" and _distance(c.position, crate) <= 0.2 for c in changes)
    assert any(c.kind == "missing" and _distance(c.position, cabinet_stands) <= 0.3 for c in changes)
    assert any(c.kind == "new" and _distance(c.position, cabinet_lies) <= 0.6 for c in changes)
    assert _only_near(changes, [chair_from, chair_to, cabinet_stands, cabinet_lies, stool, crate], 0.9)
