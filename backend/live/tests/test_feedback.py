from live.feedback import CompletenessCriteria, direction_coverage, hints, is_blurry, is_complete

ALL = [True] * 12


def test_direction_coverage_bins():
    covered = direction_coverage([0, 29.9, 30, 359.9, -15, 720])
    assert covered == [True, True] + [False] * 9 + [True]


def test_blur_is_relative_to_the_scan():
    scan = [100.0] * 10
    assert is_blurry(30.0, scan)
    assert not is_blurry(80.0, scan)
    assert not is_blurry(1.0, scan[:3])  # too few frames to judge


def test_complete_needs_frames_registration_and_coverage():
    criteria = CompletenessCriteria(min_frames=40, min_registered_fraction=0.8, min_coverage=10 / 12)
    assert is_complete(50, 0.9, ALL, criteria)
    assert not is_complete(30, 1.0, ALL, criteria)  # too few frames
    assert not is_complete(50, None, ALL, criteria)  # no sparse model yet
    assert not is_complete(50, 0.6, ALL, criteria)  # too few registered
    assert not is_complete(50, 0.9, [True] * 9 + [False] * 3, criteria)  # a quarter of the room missing


def test_hints_order_and_silence_when_complete():
    codes = [h.code for h in hints(10, 0.5, [True] + [False] * 11, blurry=True, tracking_lost=True)]
    assert codes == ["tracking_lost", "blurry", "partial_coverage", "uncovered_directions", "keep_going"]
    assert hints(50, 0.96, ALL, blurry=False, tracking_lost=False) == []
