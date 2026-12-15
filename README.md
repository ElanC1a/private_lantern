# RoomReset

Scan a room twice with a phone and see what changed in between: what **moved**, what is **missing**
and what is **new**, with positions. Made for event organisers, room managers and shared labs who
want a quick hand-over check, not a 3D modelling tool. A React web app and one FastAPI backend,
deployed by GitLab CI to the course's Kubernetes cluster.

The app is served at `https://<project>.<BASE_URL>` and its API at `https://be.<project>.<BASE_URL>`;
both names come from CI/CD variables ([deployment](helm/README.md#hosts)).

## Team

| Owner | Area | Paths |
|---|---|---|
| Murat | Frontend | `frontend/` |
| Glib | API and deployment | `backend/main.py`, `backend/api/`, `helm/`, `.gitlab-ci.yml` |
| Vincent | 3D reconstruction, live scan feedback | `backend/reconstruction/`, `backend/live/` |
| Robin | Change detection, the twin | `backend/changes/`, `backend/twin/` |
| all three backend owners | Shared backend types | `backend/models.py` |

Owners review MRs in their area; a change to `backend/models.py` needs all three backend owners.
Vincent also built parts in other areas, for their owners to review: in the frontend the Live and AR
scanning pages and their shared screen, the recording flow and My scans library, the viewer's
points, photos and walking, the "?" tutorials, the example rooms and the scan export/import; in the
API the progress and previews, cameras and photos, the `/live` mount, the AR, twin and part-upload
routes, prepare while recording, the streamed export and the import checks, and the comparison
switches (since 9 Dec only the floor band's is left); in change detection the point errors, metric
alignment, the changes of !105, the tests in `test_object_poses.py`, and the twin.

## Architecture

```mermaid
flowchart LR
  subgraph browser["Browser: React app (nginx)"]
    scan["New scan: AR, Live, Upload"]
    mine["My scans (localStorage)"]
    viewer["3D viewer"]
  end
  subgraph backend["Backend: one FastAPI process"]
    api["/api: scans, comparisons, AR, twin"]
    live["/live: live session"]
    worker["job worker"]
  end
  disk[("scan directories and comparisons, as files on /data")]
  scan -->|"frames, AR poses and depth, video parts"| api
  scan <-->|"frames in, feedback out"| live
  api --> worker
  worker -->|"reconstruction: COLMAP, or AR depth fusion"| disk
  worker -->|"changes: align and compare; twin: objects"| disk
  live --> disk
  viewer -->|"status, previews, model, cameras, changes"| api
  mine -.- viewer
```

1. **Scan.** New scan offers three ways and starts on the best the device supports: **AR** (Chrome
   on Android: the phone tracks itself, the model is in metres), **Live** (any phone camera: the
   server shows its rough model while you film) or **Upload** (a video).
2. **Reconstruct.** The server turns the frames into a point cloud of the room, with the photos and
   where each was taken, and shows previews while it works.
3. **Compare.** Two scans of the same room are aligned; their differences are grouped into moved,
   missing and new objects, named by size (or by the twin's detector) and flagged when uncertain.
4. **Look.** The viewer shows both models lined up, the changes in 3D and in a list, and the room
   object by object.

There are no accounts: My scans lives in the browser, and a scan's address is the key to it.

## Repository

| Path | What |
|---|---|
| [submission/](submission/README.md) | the final report and poster as PDFs |
| [report/](report/README.md) | their LaTeX sources, figures, diagrams and the tools that made them |
| [frontend/](frontend/README.md) | the web app: New scan, My scans, the 3D viewer; design reference in [DESIGN.md](frontend/DESIGN.md) |
| [backend/](backend/README.md) | how the backend's parts fit together, shared types, developer tools |
| [backend/api/](backend/api/README.md) | the HTTP API: endpoints, statuses, errors, bundles, jobs, configuration |
| [backend/reconstruction/](backend/reconstruction/README.md) | frames to 3D model: the classic COLMAP pipeline and the AR pipeline (`xr/`) |
| [backend/live/](backend/live/README.md) | live scan feedback over HTTP, mounted under `/live` |
| [backend/changes/](backend/changes/README.md) | change detection: alignment, unmatched points, moves |
| [backend/twin/](backend/twin/README.md) | the room object by object, and object-level changes |
| [backend/benchmarks/](backend/benchmarks/README.md) | scoring against known truth; filming real rooms for it |
| [helm/](helm/README.md) | deployment: the CI pipeline, helm values, hosts |

Each module's README is the one place for that module: what it does and how, its interfaces and
configuration, how to run and test it, its limits.

## Quick start

Everything together, with the production images (no hot reload):

```bash
docker compose up --build
```

The frontend is on http://localhost:3000, the backend on http://localhost:8000 (API docs at
`/docs`); scans, comparisons and the twin's model are kept in Docker volumes.

**Backend** (Python; data goes to `backend/data/`):

```bash
cd backend
pip install -r requirements.txt -r reconstruction/requirements.txt -r changes/requirements.txt pytest
uvicorn main:app --reload --port 8000
```

**Frontend** (Node):

```bash
cd frontend
npm install
npm run dev        # http://localhost:3000, calls the backend at http://localhost:8000
```

The camera modes need a secure context: localhost, or https on a phone. AR also needs Chrome on
Android with Google Play Services for AR. Other backends and build options:
[frontend](frontend/README.md#switches-and-query-parameters).

**Tests.** CI runs none, so run them before merging:

```bash
cd backend && python -m pytest api/tests changes/tests live/tests twin/tests tools/tests benchmarks
cd backend && python -m pytest reconstruction/tests      # several minutes more
cd frontend && node --test scripts/test-*.mjs
```

## Deployment

Merging to `main` runs the GitLab pipeline: Buildah builds the `frontend` and `backend` images,
and `helm upgrade --install` deploys them with the course's
[generic helm chart](https://gitlab.inf.ethz.ch/ou-ivia/generic-helm-chart). The backend keeps its
data on a persistent volume and runs as one replica. Pipeline, CI/CD variables, helm values and the
ingress's limits: [helm/README.md](helm/README.md).

## Scope

**Goal:** film a room before and after it is used, and show what moved, what is missing and what is
new, with positions, as a quick hand-over check.

**Not now:** a history of more than two scans, a report or PDF export, accounts, importing public
datasets, a LiDAR mode (decision 2), several rooms in
one scan.

**Targets** (set at the start; not yet met on real pairs, see
[benchmarks](backend/benchmarks/README.md)): a chair moved by at least 50 cm found in 8 of 10 tries;
at most 2 false alarms per comparison; under 20 minutes from upload to result.
