"""The admin routes (api/admin.py): `DELETE /purge` and `GET /api/scans` need the token and are
indistinguishable from a route that does not exist without it. `GET /api/comparisons` lists them all
only with the token and no filter; without the token it answers as it always did."""

import pytest

from api.tests.conftest import ADMIN_TOKEN, ok_scan
from changes.tests.room import sample_room

NOT_FOUND = {"detail": "Not Found"}
"""FastAPI's answer for a route it does not have."""


def test_without_a_token_on_the_server_the_routes_do_not_exist(client, monkeypatch):
    for value in (None, "", "   "):
        if value is None:
            monkeypatch.delenv("ADMIN_TOKEN", raising=False)
        else:
            monkeypatch.setenv("ADMIN_TOKEN", value)
        for headers in ({}, {"Authorization": "Bearer "}, {"Authorization": f"Bearer {value or ''}"}):
            for response in (client.delete("/purge", headers=headers), client.get("/api/scans", headers=headers)):
                assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert client.get("/no/such/route").json() == NOT_FOUND  # the same answer as a real unknown route


@pytest.mark.parametrize("authorization", [None, "", "Bearer", "Bearer wrong", ADMIN_TOKEN, f"Basic {ADMIN_TOKEN}",
                                           f"Bearer {ADMIN_TOKEN}x", f"bearer {ADMIN_TOKEN}", f"Bearer  {ADMIN_TOKEN}"])
def test_a_wrong_or_missing_token_is_404(client, admin, authorization):
    headers = {} if authorization is None else {"Authorization": authorization}
    scan_id = client.post("/api/scans").json()["id"]
    for response in (client.get("/api/scans", headers=headers), client.delete("/purge", headers=headers)):
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert client.get(f"/api/scans/{scan_id}").status_code == 200  # nothing was purged


def test_with_the_token_they_list_and_purge(client, admin):
    scan_id = client.post("/api/scans").json()["id"]
    assert [scan["id"] for scan in client.get("/api/scans", headers=admin).json()] == [scan_id]
    assert client.delete("/purge", headers=admin).status_code == 204
    assert client.get(f"/api/scans/{scan_id}").status_code == 404
    assert client.get("/api/scans", headers=admin).json() == []


def test_the_page_s_routes_need_no_token(client, admin):
    scan_id = client.post("/api/scans").json()["id"]
    assert client.get(f"/api/scans/{scan_id}").status_code == 200
    assert client.delete(f"/api/scans/{scan_id}").status_code == 204


# ---------- every comparison ----------


def _three_comparisons(client) -> tuple[str, str, str, list[str]]:
    a, b, c = ok_scan(sample_room(1)), ok_scan(sample_room(2)), ok_scan(sample_room(3))
    made = [client.post("/api/comparisons", json={"before": x, "after": y}).json()["id"] for x, y in ((a, b), (c, a), (b, c))]
    return a, b, c, made[::-1]  # newest first


def _filter_required(response) -> bool:
    return response.status_code == 400 and response.json()["detail"]["code"] == "filter_required"


@pytest.mark.parametrize("authorization", [None, "", "Bearer", "Bearer wrong", ADMIN_TOKEN, f"Basic {ADMIN_TOKEN}",
                                           f"Bearer {ADMIN_TOKEN}x", f"bearer {ADMIN_TOKEN}"])
def test_without_the_token_the_comparisons_list_still_needs_a_filter(client, admin, authorization):
    _three_comparisons(client)
    headers = {} if authorization is None else {"Authorization": authorization}
    assert _filter_required(client.get("/api/comparisons", headers=headers))


def test_without_a_token_on_the_server_no_header_lists_every_comparison(client, monkeypatch):
    _three_comparisons(client)
    for value in ("", "   "):
        monkeypatch.setenv("ADMIN_TOKEN", value)
        for headers in ({}, {"Authorization": "Bearer "}, {"Authorization": "Bearer"}):
            assert _filter_required(client.get("/api/comparisons", headers=headers))


def test_with_the_token_and_no_filter_every_comparison_newest_first(client, admin):
    assert client.get("/api/comparisons", headers=admin).json() == []
    a, b, c, newest_first = _three_comparisons(client)
    everything = client.get("/api/comparisons", headers=admin)
    assert everything.status_code == 200
    assert [item["id"] for item in everything.json()] == newest_first
    assert everything.json()[-1] == client.get(f"/api/comparisons/{newest_first[-1]}").json()  # the filtered list's shape


def test_with_the_token_filters_work_as_without_it(client, admin):
    a, b, c, newest_first = _three_comparisons(client)
    for params in ({"before": a, "after": b}, {"scan": a}, {"scan": "nope"}):
        assert client.get("/api/comparisons", params=params, headers=admin).json() == client.get("/api/comparisons", params=params).json()
    for params in ({"before": a}, {"after": b}, {"before": a, "after": b, "scan": a}, {"scan": ""}, {"before": "", "after": ""}):
        assert _filter_required(client.get("/api/comparisons", params=params, headers=admin)), params


def test_the_comparisons_list_s_schema_does_not_show_the_token(client):
    parameters = client.get("/openapi.json").json()["paths"]["/api/comparisons"]["get"]["parameters"]
    assert sorted(p["name"] for p in parameters) == ["after", "before", "scan"]
