"""consistency.detached: which frames the rest of the model does not hold in place."""

import numpy as np

from reconstruction.consistency import detached


def _walk(frames: int, points_per_frame: int = 30, overlap: int = 20, start_point: int = 0, x0: float = 0.0):
    """Frames along a 4 m corridor, each seeing `points_per_frame` points, `overlap` of them shared
    with the next frame."""
    sees, centres, points = {}, {}, {}
    step = points_per_frame - overlap
    for f in range(frames):
        ids = set(range(start_point + f * step, start_point + f * step + points_per_frame))
        sees[f] = ids
        centres[f] = np.array([x0 + 4.0 * f / frames, 1.5, 0.0])
        for p in ids:
            # On the two long walls of a corridor, floor to ceiling.
            points[p] = np.array([x0 + 4.0 * (p - start_point) / (frames * step + overlap), 0.6 * (p % 5), 3.0 if p % 2 else -3.0])
    return sees, centres, points


def _add(sees, centres, points, more, offset):
    """Frames of `more`, renumbered after those of `sees`; point ids are kept."""
    for f, ids in more[0].items():
        sees[offset + f] = ids
        centres[offset + f] = more[1][f]
    points.update(more[2])


def test_a_connected_walk_keeps_every_frame():
    assert detached(*_walk(40)) == set()


def test_a_detached_stretch_far_outside_the_room_is_dropped():
    sees, centres, points = _walk(40)
    # 8 frames that share no points with the walk, placed 40 m away (with their own points there).
    stray = _walk(8, start_point=10_000, x0=40.0)
    _add(sees, centres, points, stray, 100)
    assert detached(sees, centres, points) == set(range(100, 108))


def test_a_loosely_held_stretch_inside_the_room_is_kept():
    sees, centres, points = _walk(40)
    # Shares only a few points with the walk, but its cameras stand in the room: placed fine.
    loose = _walk(8, start_point=10_000, x0=1.0)
    loose[0][0] |= {0, 1, 2}
    _add(sees, centres, points, loose, 100)
    assert detached(sees, centres, points) == set()


def test_a_frame_without_points_far_away_is_dropped():
    sees, centres, points = _walk(40)
    sees[100], centres[100] = set(), np.array([300.0, 1.5, -200.0])
    assert detached(sees, centres, points) == {100}


def test_the_largest_part_is_the_room_whichever_frame_sees_most():
    sees, centres, points = _walk(40)
    # A small stray part whose frames each see more points than any frame of the walk.
    stray = _walk(5, points_per_frame=200, overlap=150, start_point=10_000, x0=40.0)
    _add(sees, centres, points, stray, 100)
    assert detached(sees, centres, points) == set(range(100, 105))


def test_a_part_shrunk_to_the_wrong_scale_is_not_held_by_the_points_it_shares():
    # What the global mapper did on a Live scan of a large hall: most frames (here 40), with their
    # points, shrunk 30,000x to a spot near the start, while a short stretch (8 frames) stayed at
    # full size. One shrunken frame also sees 12 of the stretch's points, at full-size distances
    # (35 units instead of its usual millimetres), which tied the two into one main part.
    sees, centres, points = _walk(40)
    for f in centres:
        centres[f] = centres[f] / 30_000
    for p in points:
        points[p] = points[p] / 30_000
    stretch = _walk(8, start_point=10_000, x0=-30.0)
    _add(sees, centres, points, stretch, 100)
    sees[0] |= set(range(10_000, 10_012))
    # The shrunken part is the room (its shape is right); the full-size stretch lies outside it.
    assert detached(sees, centres, points) == set(range(100, 108))


def test_a_stretch_shrunk_to_the_wrong_scale_inside_the_room_is_dropped():
    # Another run on the same scan: 4 frames with their own points shrunk 5,000x, at a spot inside
    # the room. They share no points with the rest, and their cameras are inside the room, but
    # they see their points 5,000x nearer than every other frame does.
    sees, centres, points = _walk(40)
    shrunk = _walk(4, start_point=10_000)
    for f in shrunk[1]:
        shrunk[1][f] = shrunk[1][f] / 5_000 + np.array([2.0, 1.5, 0.0])
    for p in shrunk[2]:
        shrunk[2][p] = shrunk[2][p] / 5_000 + np.array([2.0, 1.5, 0.0])
    _add(sees, centres, points, shrunk, 100)
    assert detached(sees, centres, points) == set(range(100, 104))
