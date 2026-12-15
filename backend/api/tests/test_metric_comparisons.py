"""The worker aligns two AR scans as a metric pair, any other pair as a classic one."""

import numpy as np
import pytest

from api import store, worker
from api.tests.conftest import ok_scan
from changes.alignment import align as real_align
from changes.tests.room import sample_room
from reconstruction.xr import INFO_FILE, XrModelInfo


def ar_scan(points) -> str:
    """ok_scan plus the model_info.json the AR pipeline writes (metres, +y up)."""
    scan_id = ok_scan(points)
    info = XrModelInfo(method="combined", origin=[0, 0, 0], num_frames=40, num_registered=40, num_sparse_points=100,
                       num_depth_points=1000, extent=[7, 3, 4], seconds={})
    (store.scan_path(scan_id) / INFO_FILE).write_text(info.model_dump_json())
    return scan_id


@pytest.fixture
def calls(monkeypatch):
    """What the worker passes to align()."""
    seen = []

    def spy(before, after, **kwargs):
        seen.append(kwargs)
        return real_align(before, after, **kwargs)

    monkeypatch.setattr(worker, "align", spy)
    return seen


def compare(client, before, after):
    response = client.post("/api/comparisons", json={"before": before, "after": after})
    return client.get(f"/api/comparisons/{response.json()['id']}").json()


def test_two_ar_scans_are_a_metric_pair_and_keep_their_scale(client, calls):
    turned = (sample_room(2) - [1, 0, 2]) @ np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]])  # 90 degrees and a shift
    body = compare(client, ar_scan(sample_room(1)), ar_scan(turned))
    assert calls[0]["metric"] is True
    assert body["status"] == "ok"
    assert body["after_to_before"]["scale"] == 1.0


@pytest.mark.parametrize("kinds", [("ar", "classic"), ("classic", "ar"), ("classic", "classic")])
def test_a_classic_scan_makes_a_classic_pair(client, calls, kinds):
    make = {"ar": ar_scan, "classic": ok_scan}
    compare(client, make[kinds[0]](sample_room(1)), make[kinds[1]](sample_room(2)))
    assert calls[0]["metric"] is False

