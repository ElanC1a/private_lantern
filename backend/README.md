# Backend

One FastAPI process: `main.py` (run by `uvicorn`) registers the API's routers, mounts the live
service under `/live`, answers `GET /healthz` and, with the admin token, `DELETE /purge`. On
startup it marks jobs a restart interrupted as failed. Its parts, each with its own README (owners:
[root README](../README.md#team)):

| Folder | What |
|---|---|
| [api/](api/README.md) | the HTTP API: scans, comparisons, bundles, status files, the job worker, configuration |
| [reconstruction/](reconstruction/README.md) | frames to 3D model: the classic COLMAP pipeline and the AR pipeline (`xr/`) |
| [live/](live/README.md) | live scan feedback, mounted under `/live` |
| [changes/](changes/README.md) | change detection between two models |
| [twin/](twin/README.md) | the room object by object, and object-level changes |
| [benchmarks/](benchmarks/README.md) | scoring alignment, changes and labels against known truth (not part of the app) |
| `tools/` | developer tools: [pulling scans from the deployed server](#pull-scans-from-the-deployed-server) |

`models.py` holds the types the parts share (`RoomModel`, `Change`, `ScanError`,
`ReconstructionResult`, `ProcessingProgress`, `PreviewInfo`, ...): a change there needs a review from
every backend owner. `demo_geometry.py` is the demo rooms' geometry, shared by
`reconstruction/demo_rooms.py` and the benchmarks.

```bash
cd backend
python -m venv .venv && .venv/bin/pip install -r requirements.txt -r reconstruction/requirements.txt -r changes/requirements.txt pytest
.venv/bin/uvicorn main:app --reload --port 8000                       # http://localhost:8000/docs
.venv/bin/python -m pytest api/tests changes/tests live/tests twin/tests tools/tests benchmarks
.venv/bin/python -m pytest reconstruction/tests                        # several minutes more
```

Data goes to `data/` (`SCANS_DIR`, `COMPARISONS_DIR`, `MODELS_DIR`); the image uses `/data/...` on
the persistent volume. All environment variables: [api](api/README.md#configuration).

## Pull scans from the deployed server

Copies scans recorded on the deployed site into your local scans folder, under the same ids, so
links and notes that name a deployed scan also work locally. Run from `backend/`:

```bash
export ADMIN_TOKEN=<the server's ADMIN_TOKEN>                                  # or pass --token <it> each time
.venv/bin/python -m tools.pull_scans --server https://be.<site>               # every ok or incomplete scan not here yet
.venv/bin/python -m tools.pull_scans --server https://be.<site> --since 2026-12-08
.venv/bin/python -m tools.pull_scans --server https://be.<site> --ids <id> <id>
.venv/bin/python -m tools.pull_scans --server https://be.<site> --dry-run     # list only
```

- `--server` is the backend's URL (the frontend calls `https://be.<its host>`), not the site's.
- `--token` is the server's admin token (the deployment's `ADMIN_TOKEN`, see
  [api](api/README.md#admin-routes)); without it the tool uses the environment's `ADMIN_TOKEN`. The
  server answers a missing or wrong token with 404, as if it had no `GET /api/scans`.
- `--into` is the local scans folder; the default is `SCANS_DIR`, else `data/scans`.
- Only `ok` and `incomplete` scans unless `--all`. `--ids` takes the named scans whatever their
  status or date.
- A scan that is already here (its folder has a `status.json`) is skipped, also when its local
  status differs, so scans you processed again locally are never overwritten. Delete the folder
  to pull it again.
- The API has no creation time, so the date in the table (and for `--since`, in local time) is
  when the server last wrote the scan's preview: the end of processing. Scans without a preview
  have no date and are left out by `--since`.
- Each scan is downloaded whole as a zip (`GET /api/scans/{id}/bundle`, 40–450 MB), one at a time,
  and unpacked into `.<scans folder>-pulling/` next to the scans folder, then moved into place, so
  a local backend running on the folder never sees half a scan. A failed download is retried
  once.
- `<scans folder>/pulled.json` records the server, the time and the status of every pulled scan.

The tool only reads from the server. Its tests: `.venv/bin/python -m pytest tools/tests`.
