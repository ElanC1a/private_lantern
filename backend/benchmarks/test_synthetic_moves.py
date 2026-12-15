"""The synthetic-change generator on a small synthetic room (real scans are not in the repository)."""

import numpy as np
import pytest

from benchmarks import synthetic_moves as sm


def room(seed=0, spacing=0.06):
    """A 6 x 4 m room in metres: floor at y = 0 and four 2.5 m walls, sampled about every `spacing`."""
    rng = np.random.default_rng(seed)

    def patch(low, high):
        area = np.prod(np.sort(np.subtract(high, low))[1:])
        return rng.uniform(low, high, (int(area / spacing**2), 3))

    return np.vstack([patch((0, 0, 0), (6, 0, 4)), patch((0, 0, 0), (0, 2.5, 4)), patch((6, 0, 0), (6, 2.5, 4)),
                      patch((0, 0, 0), (6, 2.5, 0)), patch((0, 0, 4), (6, 2.5, 4))])


def test_box_is_sampled_on_its_top_and_sides_at_the_scene_spacing():
    points, normals = sm.box_surface((0.6, 1.1, 0.5), 0.05, np.random.default_rng(0))
    assert points.min(axis=0) == pytest.approx([-0.3, 0, -0.25], abs=0.01)
    assert points.max(axis=0) == pytest.approx([0.3, 1.1, 0.25], abs=0.01)
    assert not (normals[:, 1] < -0.5).any()  # no bottom face
    area = 0.6 * 0.5 + 2 * 1.1 * (0.6 + 0.5)
    assert len(points) == pytest.approx(area / 0.05**2, rel=0.05)


def test_free_spot_keeps_off_furniture_and_inside_the_room():
    points = room()
    cabinet, _ = sm.box_surface((1.0, 1.0, 1.0), 0.06, np.random.default_rng(1))
    sc = sm.scene(np.vstack((points, cabinet + [3, 0, 2])))
    rng = np.random.default_rng(2)
    for _ in range(20):
        spot = sm.free_spot(sc, sm.SIZES["chair"], rng, near=np.array([1.0, 1.0]), distance=1.5)
        assert spot is not None
        assert np.hypot(*(spot - [1, 1])) == pytest.approx(1.5)
        assert 0.35 <= spot[0] <= 5.65 and 0.35 <= spot[1] <= 3.65
        assert max(abs(spot[0] - 3), abs(spot[1] - 2)) > 0.5  # not on the cabinet
    assert sm.free_spot(sc, sm.SIZES["chair"], rng, near=np.array([1.0, 1.0]), distance=9.0, tries=50) is None


def test_same_scan_is_an_independent_noisy_copy():
    points = room()
    first = sm.same_scan(points, np.random.default_rng(0))
    again = sm.same_scan(points, np.random.default_rng(0))
    np.testing.assert_array_equal(first, again)  # fixed seeds
    assert 0.8 * len(points) < len(first) < 0.9 * len(points)
    from changes.candidates import pair_noise

    assert 0.01 < pair_noise(points, first) < 0.05


def test_moved_box_is_at_a_before_and_at_b_after_with_a_ghost():
    points = room()
    sc = sm.scene(points)
    case = sm.Case("test", "same", "moved", size="crate", distance=2.0, knobs=sm.Knobs(ghost=0.3))
    injected = sm.inject(case, points, points.copy(), sc, np.random.default_rng(3))
    truth = injected.truth[0]
    assert truth["kind"] == "moved"
    a, b = np.asarray(truth["previous_position"]), np.asarray(truth["position"])
    assert np.hypot(*(a - b)[[0, 2]]) == pytest.approx(2.0)
    extra_before = injected.before[len(points):]
    extra_after = injected.after[len(points):]
    assert np.abs(extra_before.mean(axis=0)[[0, 2]] - a[[0, 2]]).max() < 0.1
    at_a = np.hypot(*(extra_after[:, [0, 2]] - a[[0, 2]]).T) < 0.4
    at_b = np.hypot(*(extra_after[:, [0, 2]] - b[[0, 2]]).T) < 0.4
    assert 0.2 < at_a.sum() / at_b.sum() < 0.45  # about 30% of it left behind


def test_one_sided_view_keeps_the_top_and_the_faces_towards_the_phone():
    points, normals = sm.box_surface((0.5, 0.9, 0.5), 0.03, np.random.default_rng(0))
    seen = sm.realise(points, normals, sm.Knobs(sigma=0.0, visible="one_side"), np.random.default_rng(1), view=np.array([1.0, 0.0]))
    far_side = seen[:, 0] < -0.249
    assert np.allclose(seen[far_side, 1], 0.9)  # of the far side only the top's edge
    assert (seen[:, 0] > 0.249).sum() > 100  # the near side
    assert (np.abs(seen[:, 1] - 0.9) < 1e-9).sum() > 100  # the top


def test_tagged_tiers_follow_the_noise():
    assert [sm.tier_of(s) for s in (0.02, 0.05, 0.10, 0.25)] == [0, 0, 1, 2]


@pytest.mark.parametrize("kind", ["moved", "missing", "new"])
def test_detector_finds_a_clear_change_in_a_clean_copy(kind):
    # A cabinet in one corner: a bare box room fits as well turned by 180 degrees, and metric
    # alignment refuses such a pair rather than guess (changes/alignment.py METRIC_MARGIN).
    cabinet = sm.box_surface((1.0, 1.5, 0.5), 0.06, np.random.default_rng(1))[0] + [0.8, 0, 0.25]
    points = np.vstack((room(), cabinet))
    sc = sm.scene(points)
    case = sm.Case("test", "same", kind, size="chair", distance=2.5, knobs=sm.Knobs(sigma=0.01))
    rng = np.random.default_rng(5)
    injected = sm.inject(case, points, sm.same_scan(points, rng, warp=0.0), sc, rng)
    runs = sm.detect(injected.before, injected.after, None, None, None,
                     sm.settings_for([3.0], False) | sm.settings_for([3.0], True))
    for setting in ("k=3", "all", "no floor_plane"):
        result = sm.score(injected.truth, runs[setting]["reports"], 0.3)
        assert result["hits"] == 1, (setting, runs[setting]["reports"])
        assert result["false_alarms"] == 0
