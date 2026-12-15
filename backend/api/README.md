# API

The HTTP API the frontend talks to. Owner: Glib. It checks input, keeps status files and starts
background jobs; the work itself is in [reconstruction](../reconstruction/README.md),
[changes](../changes/README.md) and [twin](../twin/README.md). The app is `backend/main.py`. Parts
built by others are listed in the [root README](../../README.md#team).

Two resources: a **scan** (one recording of a room, as files on disk) and a **comparison** (what
changed between two scans). Interactive docs: http://localhost:8000/docs

## Endpoints

**Scans** (`scans.py`)

| Endpoint | What it does |
|---|---|
| `POST /api/scans` | Creates a scan directory in `SCANS_DIR` (the live service looks for it there). 201 with the scan. |
| `GET /api/scans` | Every scan on the server (same fields as below). **Admin only** ([below](#admin-routes)): 404 without the token. The page does not use it; `backend/tools/pull_scans.py` does. |
| `POST /api/scans/{id}/frames` | Multipart: `file` (JPEG/PNG, at most 20 MB), optional `heading`, `tilt`. Runs `Scan.add_frame`. 201, or 422 with the `ScanError`. |
| `POST /api/scans/{id}/process` | Starts `process_scan` in the background, 202. 503 `busy` when the job queue is full ([below](#jobs)); the scan keeps its status. |
| `GET /api/scans/video-requirements` | What a video needs (`reconstruction/video.py` `VideoRules`, plus `mapped_frames`): the Upload page checks videos with it and lists it. |
| `PUT /api/scans/{id}/video?offset=N` | One part of a whole video (raw bytes, at most 16 MB; the page sends 8 MiB), for videos the browser cannot play. A part sent again overwrites itself; a gap is 409 `video_part_missing`. Answers `{"received": bytes}`. At most 3 GB in all (413 `video_too_large`). 507 `server_full` when the part would leave less than 512 MB free on the volume. A video that is never processed is removed a day after its last part ([below](#disk-space)). |
| `POST /api/scans/{id}/video/process` | Splits the uploaded video into frames (`Scan.add_video`, progress stage `video`), deletes it, then processes the scan, 202. A video that cannot work ends the scan `failed` with `video_unusable`. |
| `GET /api/scans/{id}` | Status, frame counts, `error`; while `processing` also `progress`, and `preview` once there is one. |
| `GET /api/scans/{id}/model` | The `RoomModel` as JSON (`room_model.json` as it is, with `point_errors` and `point_tiers` for AR scans), only when the scan is `ok`. |
| `GET /api/scans/{id}/preview` | The newest preview of the model (binary, below), 404 `no_preview` before the first. |
| `GET /api/scans/{id}/cameras` | Where each frame of an `ok` scan was taken (position, direction, lens; same coordinates as `/model`). 409 `scan_not_ready` before, 404 `no_cameras` if it has none. Format in `reconstruction/photos.py`. |
| `GET /api/scans/{id}/frames/{name}` | One of those frames as a JPEG (640 px), by its name in `/cameras`. 404 `frame_not_found`. |
| `DELETE /api/scans/{id}` | Removes the scan directory (409 `scan_processing` while its job is queued or running; a scan left `processing` with no job, which nothing would ever finish, can be deleted). |

**Scan bundles** (`scans.py`, checks in `bundle.py`)

| Endpoint | What it does |
|---|---|
| `GET /api/scans/{id}/bundle?name=` | The whole scan directory as a zip, with a `bundle.json` manifest (format, version, scan id, mode, status, name, time). Made while it is sent: a download starts at once, the server holds about 1 MB at a time, JPEGs and other compressed files are stored, not deflated; no `Content-Length`. `name` sets the saved file's name (safe characters only), else `scan-<id>.zip`. |
| `POST /api/scans/bundle` | Multipart `file`: such a zip, unpacked as a **new scan with a new id**. 201 with the scan plus `mode`, `name`, `source_id` (its id where it was downloaded) and `bundle_version`. Works only for zips under 8 MiB on the deployed server (see below); the page uses the part upload. |
| `POST /api/scans/bundle/uploads?size=` | Starts the same import in parts: 201 `{"id"}`; 413 `bundle_too_large` over 512 MB, 422 `bundle_empty` for 0 bytes, 507 `server_full` when `size` would leave less than 512 MB free, 429 `too_many_uploads` while 4 others are under way ([below](#disk-space)). |
| `PUT /api/scans/bundle/uploads/{id}?offset=` | Raw bytes of one part (at most 16 MB, 413 `bundle_part_too_large`; the page sends 8 MiB). 200 `{"received"}`. A part sent again overwrites itself and what came after; a gap is 409 `bundle_part_missing`, more than `size` 409 `bundle_size_mismatch`, 507 `server_full` when the part would leave less than 512 MB free. |
| `POST /api/scans/bundle/uploads/{id}/finish` | Checks and unpacks it, answered and refused exactly as `POST /api/scans/bundle`. 409 `bundle_part_missing` while bytes are missing (the upload stays). |
| `DELETE /api/scans/bundle/uploads/{id}` | Drops it, 204. One nobody finished is removed a day later, when the next upload starts. Unknown id: 404 `bundle_upload_not_found`. |

An import is checked before anything is written (`bundle.py`): at most 512 MB, 2 GB unpacked,
11,000 files (`MAX_FILES`: the most frames a scan can have, an AR scan's 2,000, times the 5 files a
frame can bring, plus 1,000 for the models and the rest; folders and `__MACOSX/` do not count),
packing ratio 200; at most 900 frames, 2,000 for an AR scan; a real zip without absolute paths, `..`, symlinks, passwords or odd
entries; the layout for its mode (AR: `xr/`, Live: `live/`, Upload: neither) and status
(`status.json`, frames, and for `ok` the model files); every JSON file the API or processing reads
validated; only finished scans (`ok`, `incomplete`, `failed`); 512 MB left free on the volume.
Only the files on the allowlist of the scan's mode are unpacked (`bundle.ALLOWED_ALL`, `ALLOWED`):
status, frames, model, points, cameras and photos, preview, COLMAP's final `model/`, and for AR
`model_info.json` and `xr/` poses, depth maps, session and room map. Caches are left out and rebuilt
when needed: `database.db`, `pairs.txt`, `sparse/`, the twin's `twin/`, and the live session's files
(a Live scan gets an empty `live/`, which marks it Live); so is anything unknown. A
refusal is 413, 422 or 507 with a stable `code`: `not_a_zip`, `not_a_scan`, `corrupt_bundle`,
`bundle_empty`, `bundle_too_large`, `bundle_encrypted`, `bundle_incomplete`, `invalid_scan_file`,
`scan_unfinished`, `unsafe_path`, `too_many_files`, `zip_bomb`, `unsupported_compression`,
`unsupported_mode`, `unsupported_bundle_version`, `server_full`; for the part upload also
`too_many_uploads` (429).

### Parts of an upload

A video (`PUT /api/scans/{id}/video`) and a scan's zip (`PUT /api/scans/bundle/uploads/{id}`) go up
in parts, and both are written by one helper, `scans.write_part`: the body goes to disk as it
arrives (never whole into memory), every file operation runs in the threadpool (a slow disk holds
up neither the event loop nor other requests), and the part's limits (16 MB, the video's 3 GB, the
zip's declared size) are checked as the bytes come. A part refused or broken off half-way is cut
off again at its `offset`, so the file holds exactly what came before it and the part can be sent
again. A full disk while writing is 507 `server_full`.

### Disk space

Scans, uploads and status files share one volume (10 Gi on the deployed server), and a full volume
breaks every scan, not only the upload that filled it. So:

- **Free space.** Every part of a video or a scan's zip, the start of a zip upload (its whole
  `size`) and an import (its unpacked size) must leave `bundle.DISK_MARGIN_BYTES` (512 MB) free,
  else 507 `server_full` and nothing is written (`bundle.check_room`).
- **Open zip uploads.** At most 4 (`store.MAX_OPEN_BUNDLE_UPLOADS`) at once, each up to 512 MB until
  it is imported; a fifth start is 429 `too_many_uploads` ("try again in a few minutes"). 429, not
  409: nothing is wrong with the request, the server is busy. An upload counts while it got a part
  in the last hour, so a tab closed mid-way holds a place for an hour; it is removed after a day.
- **Videos nobody will use.** A scan's `upload/` folder (a video sent in parts, up to 3 GB) is
  removed when a zip upload starts and on startup (`store.sweep_scan_uploads`) if the scan is no
  longer collecting (the video was split, or the scan was processed or failed otherwise), or is
  collecting but got no part for a day. A scan being processed keeps it.

**Comparisons** (`comparisons.py`)

| Endpoint | What it does |
|---|---|
| `POST /api/comparisons` | Body `{"before": id, "after": id}`. 409 `scan_not_ready` unless both scans are `ok`, 422 `same_scan`. Starts the comparison, 202; a pair that has one under way (`processing`, its job queued or running) or `ok` gets that one instead (a `failed` one is not reused: asking again is the retry). 503 `busy` when the job queue is full. |
| `GET /api/comparisons/{id}` | Status, `changes`, `after_to_before`, `error`. |
| `GET /api/comparisons?before=&after=` | The comparisons of that pair (in that order), newest first: the page reuses one that is not `failed` instead of starting another. |
| `GET /api/comparisons?scan=` | The comparisons that have that scan as before or after, newest first: the viewer finds an Upload pair's comparison by its before scan. Without one of these two filters (or with both): 400 `filter_required`. |
| `GET /api/comparisons` | No filter at all: every comparison, newest first, in the same shape. **Admin only** ([below](#admin-routes)): without the token, or with a wrong one, 400 `filter_required` as above, since it would hand every scan id to anyone. |

**Mounted and added by other modules**

| Endpoint | What it does |
|---|---|
| `/live/http/scans/{id}/...` | The live scan session over plain HTTP (`start`, `frames`, `messages`, `finish`, `DELETE`); protocol in [live](../live/README.md). The API only mounts it, so it is deployed with the backend and shares `SCANS_DIR`. |
| `/api/xr/scans/...` | AR scans (`xr.py`): create, keyframes with pose, lens and depth, the phone's session report and room map, process, `info`. See [reconstruction](../reconstruction/README.md#ar-pipeline-xr). |
| `/api/twin/...` | The digital twin, object by object (`twin.py`): build and read a scan's scene and its object points, compare two scans object by object. Off with `TWIN_ENABLED=0`. Endpoints in `api/twin.py`, the module in [twin](../twin/README.md). |
| `GET /healthz` | `{"status": "ok"}`, for the cluster's probes. |
| `DELETE /purge` | Deletes every scan and comparison (`store.purge`), 204. **Admin only** ([below](#admin-routes)): 404 without the token. |

### Admin routes

`GET /api/scans`, `DELETE /purge` and `GET /api/comparisons` without a filter are for whoever runs
the server, not for the page (`admin.py`):
one lists every scan id, the other deletes everything, and both would undo "the id is the key"
(design decision 28). They
need `Authorization: Bearer <ADMIN_TOKEN>` (compared with `secrets.compare_digest`). Without it,
with a wrong one, or on a server where `ADMIN_TOKEN` is not set or empty, they answer exactly like a
route that does not exist: 404 `{"detail": "Not Found"}`, so they cannot even be found. (A real
unknown `GET /api/scans` would be a 405, since `POST /api/scans` exists; the 404 is the same for
both routes and gives nothing away about the token.) The deploy sets the token from the CI/CD
variable `ADMIN_TOKEN` ([helm](../../helm/README.md#pipeline)); `pull_scans.py` sends it (`--token`,
else the environment's `ADMIN_TOKEN`).

`GET /api/comparisons` is the page's route too (with `?before=&after=` or `?scan=`), so it cannot
answer 404. With no filter at all it lists every comparison when the request carries the token (the
same `compare_digest` check, `admin.is_admin`); without it, with a wrong one, or on a server without
`ADMIN_TOKEN`, it answers 400 `filter_required` exactly as before, so nothing shows that an admin
mode exists. A partial filter (`?before=` alone, say) is 400 with the token too.

The page polls the `GET` endpoints every few seconds. Ids are random: 64 hex characters (256 bits)
from the operating system's CSPRNG (`secrets.token_hex(32)`, `config.new_id`), for scans, AR scans,
comparisons (also the twin's), imported bundles and part uploads. Ids made before 9 Dec 2026 have 32
(`uuid4`) and keep working: no id is checked for its length, only that it matches
`[A-Za-z0-9_-]{1,64}`, so it can never be a path.

### Watching the model being built

While a scan is `processing`, `progress` says where reconstruction is: `stage` (`features` →
`matching` → `mapping` → `finishing`; `video` while a video is split), a `message` for the person
waiting, and `done`/`total` frames during `features`. `preview` describes the newest preview: the
live service's rough model right away (for scans recorded live), the phone's raw depth (AR), then a
new one after each step of COLMAP's mapper, and the final one, which stays after processing. The
first full preview comes about half-way through processing. When `preview.version` changes, fetch
`GET .../preview`: header `b"LPV1"`, version, N, M (uint32, little-endian), then float32 N×3 points,
float32 M×3 camera centres, uint8 N×3 colours, and in the final one int8 N×3 normals. All previews of
one run share one frame (+y up), so a viewer can swap them in place; only the final one has colours.
The final one holds the points of `/model` in the same order, which is how the viewer gets their
colours and normals (`reconstruction/preview.py`).

## Statuses

**Scan:** `collecting` → `processing` → `ok` | `incomplete` | `failed`. Frames are accepted while
`collecting` or `incomplete`. `incomplete` means more frames can fix it: upload more, then process
again. `failed` means the scan has to be redone, except `internal_error` (our bug), which can be
processed again. A scan directory without `status.json` (made with `python -m reconstruction`)
counts as `collecting`: `POST .../process` builds its model, reusing the features in `database.db`.

**Comparison:** `processing` → `ok` | `failed`.

| Answer | Meaning |
|---|---|
| `status: ok`, `changes: []` | compared, nothing changed |
| `status: ok`, `changes: [...]` | compared; positions are in the **before** scan's coordinates; each change has `kind` (`moved`, `missing`, `new`), `position`, `previous_position` for a move, `label` (a size class or the twin's class) and `uncertain` (made mostly of gap fill) |
| `status: failed`, `changes: null`, `error.code: alignment_failed` | the scans do not share enough structure |
| scan `incomplete` / `failed` | a reconstruction problem; it stays on the scan: `POST /api/comparisons` answers 409 `scan_not_ready` |

`after_to_before` is the transform that places the after scan into the before scan:
`p_before = scale * rotation @ p_after + translation`. The viewer applies it to the after model.

## Errors

Every error has the same body, a `ScanError`: `{"detail": {"code", "message", "hint"}}`. Codes the
API adds to those of reconstruction: `scan_not_found`, `comparison_not_found`, `scan_not_collecting`,
`scan_not_processable`, `scan_processing`, `scan_not_ready`, `same_scan`, `filter_required` (400), `busy` (503), `frame_too_large` (413),
`alignment_failed`, `no_preview`, `no_cameras`, `frame_not_found`, `no_video`, `video_part_missing`,
`video_too_large`, the bundle codes above, `rate_limited` (429, [below](#rate-limits)); AR: `xr_disabled`, `not_an_xr_scan`, `depth_too_large`,
`map_too_large`, `session_too_large`, `invalid_room_map`.

## How it works

| File | Role |
|---|---|
| `scans.py`, `comparisons.py`, `xr.py`, `twin.py` | the routers; `xr.py` reuses the scan helpers of `scans.py` (`load_scan`, `scan_response`, `can_process`, `scan_lock`, `start_processing`) and queues the same job, `worker.run_scan(scan_id, process_xr_scan)` |
| `schemas.py` | response shapes and `http_error` |
| `errors.py` | the exception handlers: `store.NotFound` → 404 with the code of its kind (`scan_not_found`, `comparison_not_found`, `bundle_upload_not_found`), `bundle.BundleError` → its status and code, `worker.Busy` → 503 `busy`; so routes need no try/except to translate them |
| `store.py` | status files (`<scan dir>/status.json`, `<COMPARISONS_DIR>/<id>.json`, the twin's comparisons; no database; every write atomic, `store.write_atomic`), bundle import and the part uploads |
| `bundle.py` | the scan zip: export manifest, import checks |
| `worker.py` | one background thread: jobs run one at a time, since COLMAP uses every core; runs reconstruction (classic and AR), video splitting, comparisons and the twin's jobs ([below](#jobs)) |
| `prepare.py` | works on a scan's frames while they still arrive (below) |
| `config.py` | the directories, ids and switches (below): `config.flag(name)` reads any switch, `config.compare_options()` the comparison's |
| `admin.py` | the admin token check of `GET /api/scans` and `DELETE /purge` |
| `ratelimit.py` | the rate limits per client address and for the whole server ([below](#rate-limits)), an ASGI middleware in `main.py` |

### Jobs

`worker.enqueue(key, job, ...)` queues every background job under a key (`scan:<id>` for a scan's
processing, whichever pipeline; `comparison:<id>`; `twin-scene:<id>`; `twin-comparison:<id>`) and
keeps the keys of those queued or running in this process (`worker.is_active`):

- **A job never ends `processing` forever.** The whole of each job is wrapped: an exception that is
  not one of the expected failures (those keep their codes: `video_unusable`, `alignment_failed`,
  the twin's) ends it `failed` with `internal_error`, written as far as the disk allows, and is
  logged. A scan with `internal_error` can be processed again.
- **A scan `processing` with no job** (only a crash that could not even write its status leaves one;
  a restart marks them failed) can be deleted: `DELETE` refuses only while its job is queued or running.
- **Nothing runs twice.** A key already queued or running is not queued again: a twin scene being
  built is not built again, and `POST /api/comparisons` answers the comparison under way (or done)
  for the same pair.
- **The line is capped** at 20 jobs (`worker.MAX_QUEUED`, an hour or more of work): beyond, starting
  a scan, a comparison or a twin job is 503 `busy` (`Retry-After: 120`), and nothing changes (the
  scan keeps its status, no comparison is made).

**A comparison** (`worker.run_comparison`) loads both models, aligns them with
`changes.align` (in metres when both scans are AR, that is have `model_info.json`) and runs
`changes.compare` with that transform and the twin's named objects where the twin has built both
scenes. Its one option comes from `CHANGES_FLOOR_PLANE`.

**While the frames arrive** (`prepare.py`). Every 10 frames stored (`POST .../frames`, AR keyframes,
a video split on the server into at most 300 frames), the scan's new frames get the work processing
would do on them anyway (`reconstruction/prepare.py`: features, matches with the next frames), so
"Finish" leaves less: about 10 s less for 120 frames, half the time for an AR scan. It runs in a
thread of its own, one scan at a time, on 4 cores, so it holds up neither the processing queue nor
the uploads. `process` (and `DELETE`) stop a prepare running on the scan after its current step (a
few seconds at most) and wait for it: both write the scan's `database.db`. A prepare that fails is
logged and changes nothing. Live scans are not prepared (the live session keeps the cores busy).

### Configuration

| Variable | Default | What |
|---|---|---|
| `SCANS_DIR` | `data/scans` (image: `/data/scans`) | one directory per scan, shared with the live service |
| `COMPARISONS_DIR` | `data/comparisons` (image: `/data/comparisons`) | one JSON file per comparison |
| `CORS_ORIGINS` | `*` | comma-separated origins; the deploy sets the frontend's |
| `ADMIN_TOKEN` | not set | the token of the [admin routes](#admin-routes); not set or empty: they answer 404 |
| `TWIN_ENABLED`, `TWIN_PERCEPTION`, `TWIN_DEVICE`, `MODELS_DIR` | on, `rfdetr-seg-nano`, `auto`, `data/models` | the twin ([twin](../twin/README.md)) |
| `CHANGES_FLOOR_PLANE` | on | the comparison's switch ([changes](../changes/README.md#options-and-switches)); `0` keeps unmatched floor points, as before it |
| `RATE_LIMIT_ENABLED` | on | the [rate limits](#rate-limits); `0` turns them all off |
| `RATE_LIMIT_UPLOAD`, `RATE_LIMIT_READ`, `RATE_LIMIT_ACTION`, `RATE_LIMIT_START`, `RATE_LIMIT_ADMIN` | `20/s,100`, `40/s,400`, `10/s,50`, `30/m`, `10/m` | each route class's limit per client address: `<n>/<s\|m\|h>[,<burst>]` (burst defaults to n), or `off` |
| `RATE_LIMIT_GLOBAL` | `200/s,1000` | the whole server's limit, all clients together; same format |
| `RATE_LIMIT_TRUSTED_PROXIES` | `127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7` | proxies whose `X-Forwarded-For` / `X-Real-IP` names the client (the cluster's ingress); empty: none |
| `RATE_LIMIT_MAX_CLIENTS` | `10000` | client addresses remembered at most; the least recently seen go first |

Switches are read on every call (`config.flag`) and are on unless set to `0`, `false`, `no` or `off`.
`CHANGES_FLOOR_PLANE` becomes the comparison's `CompareOptions` in `config.compare_options()`
(`config.COMPARE_SWITCHES`: option → variable). The other `CHANGES_*` switches,
`PREPARE_WHILE_RECORDING` and `XR_ENABLED` were removed on 9 Dec 2026: what they turned on is always
on.

### Rate limits

Every request takes a token from two buckets (`ratelimit.py`, an ASGI middleware inside the CORS
one, so its 429 carries the CORS headers): its client address's bucket for the route's class, and
the server's global one. A request that finds an empty bucket is answered **429 `rate_limited`**,
with `Retry-After` (seconds until the next token), `RateLimit-Limit`, `RateLimit-Remaining: 0` and
`RateLimit-Reset`, and is not handled at all, so it may be sent again as it is. A request refused
by its own bucket takes nothing from the global one. `/healthz`, `/live/healthz` and `OPTIONS` are
never limited. Why these numbers: design decision 32.

| Class | Routes | Per address |
|---|---|---|
| `upload` | frames (`POST /api/scans/{id}/frames`, `/api/xr/scans/{id}/frames`, `/live/http/scans/{id}/frames`), parts (`PUT /api/scans/{id}/video`, `/api/scans/bundle/uploads/{id}`) | 20/s, 100 at once |
| `read` | every `GET` but the admin ones: statuses, previews, models, photos, live messages | 40/s, 400 at once |
| `action` | the other writes: AR session report and room map, live start, finish and cancel, zip finish and drop, `DELETE` a scan | 10/s, 50 at once |
| `start` | what starts work: `POST /api/scans`, `/api/xr/scans`, `/api/scans/bundle`, `/api/scans/bundle/uploads`, the three `.../process`, `POST /api/comparisons`, `/api/twin/comparisons`, `/api/twin/scans/{id}/scene` | 30 a minute, 30 at once |
| `admin` | `DELETE /purge`, `GET /api/scans`, `GET /api/comparisons` without a filter, `/api/admin/...` | 10 a minute |
| global | everything, all addresses together | 200/s, 1000 at once |

**The client address** is the connection's. Only when the connection comes from a trusted proxy
(`RATE_LIMIT_TRUSTED_PROXIES`, by default loopback and the private ranges the cluster's ingress
reaches the pod from) is it the right-most address in `X-Forwarded-For` that is not a trusted proxy
itself (else `X-Real-IP`). A client sending its own `X-Forwarded-For` straight to the server is
ignored; through the ingress, the addresses it made up stand left of the one the ingress appends and
are never reached. uvicorn's own `--proxy-headers` trusts only `127.0.0.1` (`FORWARDED_ALLOW_IPS`),
so behind the ingress it leaves the connection's address alone and this does the work; if
`FORWARDED_ALLOW_IPS` is widened, uvicorn has already put the client there, which is not a trusted
proxy, and it is taken as it is. IPv6 clients count by their /64 network.

**Memory:** in this process (one worker, one replica), like the job queue; a client's buckets are
dropped once they are full again (a sweep every 30 s), and at most `RATE_LIMIT_MAX_CLIENTS`
addresses are kept, the least recently seen going first. Several replicas would each count alone.

**The page** (`frontend/src/api/rateLimit.js`) sends a request refused with `rate_limited` again
after `Retry-After` (plus up to a quarter, so they do not all come back together), up to 4 times
(`http.js`; the zip and video parts 6 times, `partUpload.js`, `library.js`). Status polls skip a
tick instead of failing; the Live session skips frames and polls until `Retry-After` has passed
instead of closing; AR frames wait in their upload queue, where depth-only frames are dropped first.

## Running and testing

```bash
cd backend
pip install -r requirements.txt -r reconstruction/requirements.txt -r changes/requirements.txt
uvicorn main:app --reload --port 8000
python -m pytest api/tests -v      # COLMAP is replaced by a fake, change detection is real
```

`tests/`: scans and statuses (`test_scans.py`), ids old and new (`test_ids.py`), the admin routes and
the admin list of comparisons (`test_admin.py`), comparisons and the metric path
(`test_comparisons.py`, `test_metric_comparisons.py`), bundles and the part uploads
(`test_bundle.py`), video parts (`test_video_upload.py`), prepare (`test_prepare.py`), AR routes and
the switch (`test_xr.py`), twin routes (`test_twin_api.py`), rate limits (`test_ratelimit.py`; the
other tests run without them, `backend/conftest.py`).

## Known limits

- **Jobs live in this process.** A restart (also every deploy) kills them; on startup they are marked
  `failed` (`internal_error`). A prepare killed with them leaves only complete entries, which
  processing reuses. Several replicas would each run their own queue and need a shared one.
- **Do not process a scan while its live session is still open**, and do not send frames while it is
  processing. The status check makes this unlikely but not impossible: frames are not locked
  against processing. Processing itself is: the process endpoints (`POST .../process`,
  `.../video/process`, `/api/xr/scans/{id}/process`) and `DELETE` hold a per-scan lock
  (`scans.scan_lock`) from the status check to the queued job, so a double POST queues one job and
  the second answers 409 `scan_not_processable`. The lock is per process, like the queue.
- **No accounts.** Anyone with a scan id can read, compare or delete it
  (design decisions 28–29).
  Only the [admin routes](#admin-routes) need a token.
- **Request bodies over 8 MiB fail at the deployed ingress** (8,388,608 bytes accepted, one more
  refused, measured 8 Dec), although `helm/values.yaml` asks for 512 MB. Its 413 has no CORS header,
  so the page sees only a failed request. Hence videos and scan zips go up in parts. The whole story:
  design decision 22.
- **Live sessions share the process** with the processing worker: COLMAP in both at once makes both
  slower.
- The Upload pairs and My scans (names, which scans a person keeps) are kept only in the browser; the
  API has no list of pairs and no creation time for scans.
