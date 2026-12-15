# Live scan feedback

Guides the user while they scan: the phone sends frames over HTTP, and the service
answers within a few seconds with how the scan is going. It shows which directions are already
filmed, what to do now (slow down, go back, keep going) and whether the scan looks complete.
Owner: Vincent.

**Status:** runs end to end, tested on the synthetic room and measured on the demo rooms (see
"Constant cost per frame"); the thresholds are not tuned on real phone scans yet. Plain HTTP only,
no WebSocket (design decision 3).

## Where it sits

```
Phone ──HTTPS──▶ API (backend/main.py)      POST /api/scans, /process, GET status/model, ...
      └──HTTPS──▶ live service (backend/live) /live/http/scans/{id}/...: frames in, feedback out
                         │
         both read/write the same scan directories (SCANS_DIR)
```

The API serves the live service under `/live` (same process). It only shares the scan
directories with the API:

- Frames of a live session are stored with `reconstruction.Scan.add_frame`, the same function
  `POST /api/scans/{id}/frames` uses, so both give the same scan on disk.
- Features and matches it computes go into its own `live/live.db` in the scan directory, found on
  the frames downscaled to 640 px (fast, enough for feedback). `process_scan` finds full-size
  features in the scan's `database.db` itself; it only starts from the rough model's lens.

## Flow

1. `POST /api/scans` on the API → scan id.
2. `POST https://be.<frontend host>/live/http/scans/{id}/start` (the API serves it) → `ready`.
3. `POST .../frames` with one frame each, about 1–2 per second, while walking through the room.
   Each answer has the `frame` ack and whatever else came up since the last request (`progress`
   whenever an analysis step finishes, `structure`, `pose`). Between frames, `GET .../messages`
   every second.
4. When `progress.complete` is true (or the user is done), `POST .../finish`: its answer ends with
   `finished`, and the session is closed.
5. `POST /api/scans/{id}/process` on the API, then poll `GET /api/scans/{id}` as before.

Do not call `process` before `finish` has answered: the session may still be writing to the
scan's COLMAP database.

| Request | Answer `{"messages": [...]}` |
|---------|------------------------------|
| `POST /http/scans/{id}/start` | `ready`. 404 `scan_not_found`, 409 `session_active` (the scan's last session is still closing), 403 for a foreign origin. Starting again replaces the scan's old session (a reload). |
| `POST /http/scans/{id}/frames`, body: one frame | the `frame` ack, plus everything that came up since the last request (`progress`, `structure`, `pose`) |
| `GET /http/scans/{id}/messages` | what came up since the last request; the page asks every second |
| `POST /http/scans/{id}/finish` | the last `progress`, `structure`, `pose`, then `finished`. The session is closed. |
| `DELETE /http/scans/{id}` | closes the session without a last analysis |

A session nobody asked about for 60 s is closed.

## Messages

Defined in `protocol.py`.

**Client → server**

| Message | Content |
|---------|---------|
| body of `POST .../frames` | one frame: 4-byte big-endian header length, a UTF-8 JSON header `{"heading"?, "tilt"?, "captured_at"?}`, then the JPEG |
| `POST .../finish` | the user is done |

**Server → client** (JSON, in the `messages` list of every answer)

| `type` | Fields |
|--------|--------|
| `ready` | `scan_id`, `frames` (already stored, for reconnecting) |
| `frame` | `accepted`, `name`, `error` (a `ScanError` if rejected), `captured_at` (echoed, to measure latency) |
| `progress` | `frames`, `registered` (null before the first rough model), `points`, `coverage` (12 booleans, 30° each), `coverage_source` (`heading`, `model` or `none`), `complete`, `hints` (`[{code, message}]`, most urgent first) |
| `structure` | after each rebuild of the rough model: `version`, `frames`, `points` (a sample, at most 3000), `colors`, `cameras` (centres of the placed frames), `latest` (a `CameraPose`). Replaces the previous structure: every rebuild has its own coordinate frame. |
| `pose` | after each step that placed the newest frame: `version` (of the structure it belongs to), `pose` (a `CameraPose`), `inliers`, `points` (triangulated since the last `pose`; add them to that structure) |
| `finished` | `frames`, `complete` |
| `error` | `error` (a `ScanError`): the session cannot go on. |

`CameraPose` is `{name, cam_from_world, width, height, fx, fy, cx, cy}`: `cam_from_world` is the
3 x 4 matrix `[R | t]` in COLMAP's camera convention (x right, y down, z forward), intrinsics in
pixels of the stored frame. Drawing the structure from that pose (three.js: invert, then rotate
180° about x) overlays it on the camera image; `frontend/src/components/live/StructureOverlay.jsx`
does exactly that.

Hint codes: `tracking_lost`, `blurry`, `partial_coverage`, `uncovered_directions`, `keep_going`.
Frame rejections use the codes of `Scan.add_frame` (`unreadable_frame`, `frame_too_small`,
`invalid_metadata`, `scan_full`) plus `malformed_message`. Session errors: `scan_not_found`,
`session_not_found`, `session_active`, `origin_not_allowed`.

Sending a frame from the browser:

```js
const base = `${API_URL}/live/http/scans/${scanId}`;

async function sendFrame(blob, { heading, tilt } = {}) {
  const header = new TextEncoder().encode(JSON.stringify({ heading, tilt, captured_at: Date.now() }));
  const prefix = new DataView(new ArrayBuffer(4));
  prefix.setUint32(0, header.length); // big-endian
  const res = await fetch(`${base}/frames`, { method: "POST", body: new Blob([prefix, header, blob]) });
  for (const message of (await res.json()).messages) {
    if (message.type === "progress") updateGuide(message); // filmed directions, hints, complete
  }
}
```

`frontend/src/api/live.js` does this, plus `start`, the poll and `finish`.

## How the feedback is computed

Each step runs over the frames that arrived since the previous step. If frames come in faster than
they can be analysed, a step skips to the newest frame (see "Constant cost per frame"): no frame is
lost, every frame is stored and acknowledged right away, and processing uses them all.

| Signal | How | Cost |
|--------|-----|------|
| blurry | sharpness of the newest frame below 0.4 × the scan's median | none (computed on upload) |
| coverage | phone headings binned in 12 sectors, or camera directions in the rough model | none / from the model |
| tracking_lost | newest frame has < 30 verified matches with each of the 3 before it | SIFT at 640 px + matching with fixed partners, 0.4–0.5 s per step (see below) |
| registered, points, partial_coverage | rough sparse model (COLMAP global mapping) of at most 60 frames | 1–25 s in the background, every 10 frames |
| complete | ≥ 40 frames, ≥ 80% in the rough model, ≥ 10 of 12 directions | none |

Thresholds live in `CompletenessCriteria` and `MapperOptions`.

### The real-time overlay

The rough model is rebuilt only every `map_every` frames (global mapping takes seconds), so it
runs in a background thread on a snapshot of the database, on half the cores. Every frame in
between is placed against the current model right after its features are matched
(`LiveMapper.localize`, 10-50 ms): its matches with recently placed frames give 2D-3D
correspondences, PnP + RANSAC gives the pose. Its remaining matches are then triangulated with the
frames placed just before it, so the next frames still find 3D points when the camera turns into
unmapped parts of the room, and those points go to the phone with the pose.

This is visual odometry without bundle adjustment, so it drifts: about 1.5% of the room's size
per frame on the synthetic test (9° of turn per frame); each rebuild resets it. When a rebuild
arrives, its newest frames are already a rebuild's time behind the camera, so the frames analysed
meanwhile are placed in it first (`LiveMapper.catch_up`, 10–50 ms each) and the chain carries on
in the new model.

### Constant cost per frame

A scan can run for minutes, so nothing per frame may grow with its length:

- **Features:** only the new frames are extracted, on the frame downscaled to 640 px
  (`MapperOptions.sfm`). COLMAP runs SIFT on one frame on one core: 0.3 s at 640 px, 0.6 s for
  the full 960 px demo frame (more for 1280 px phone frames). Keypoints and lens stay in the
  frame's pixels.
- **Matching:** each new frame with a fixed list of earlier frames (`_partners`): the 5 before it
  and those 8, 16, 32, ... before it. About log2 of the scan's length, 12 pairs at frame 600.
- **Rebuilds:** at most 60 frames (`max_mapped_frames`): the 10 newest, and before them every 2nd,
  4th, 8th, ... frame (`_subset`; frames a power of two apart were matched, so the subset stays
  connected). Cameras are placed from the longest tracks only, at least 300 per frame
  (`rebuild_tracks_per_frame`), then the other points are added back. Half the cores.
- **Falling behind:** with more than 2 new frames, a step analyses only the newest one
  (`LiveOptions.max_frames_per_step`), so the overlay stays within a few frames of the camera.
  Skipped frames are still stored, and processing uses them.
- **Placing a frame:** against the frames it was matched with that are placed (the last 10 and the
  older partners), so a pose can come from frames well behind it.

Replaying the seminar demo room as a continuous two-lap walk (240 frames, one sent every 0.5 s,
16 cores; the same recording twice: `python -m live.benchmark data/demo_rooms/seminar-room/before
data/demo_rooms/seminar-room/before`; two runs, the global mapper is randomised):

| Frames | Placed | Pose lag, median | Step, median |
|--------|--------|------------------|--------------|
| 1–40 | 60% | 0.6–0.7 s | 0.5 s |
| 41–80 | 52–68% | 0.4–0.5 s | 0.4 s |
| 81–120 | 52–75% | 0.7–0.8 s | 0.5 s |
| 121–160 | 75–80% | 0.9 s | 0.5 s |
| 161–200 | 95–100% | 0.4–0.6 s | 0.4 s |
| 201–240 | 100% | 0.6–0.7 s | 0.5 s |

Rebuilds take 0.5–7 s (at most 60 frames; up to 72 s when every frame was mapped), and the last
step when the user taps Finish 6–7 s (140 s before the caps). 95–100% of the frames are analysed.
"Placed" counts all frames sent; the misses are frames after a fast turn, until the next rebuild.
The 640 px live features halve the step against full-size ones (0.7–1.1 s, pose lag 1.2–1.7 s).

The cost is in processing: it extracts and matches every frame itself (the seminar room recorded
live: 93 s instead of 80 s), while Finish is 11 s shorter, so the time from Finish to the model is
the same. The rough model's lens was within 2% of the true one, and processing starts its lens
estimate from it.

## What the phone does itself

The Live mode of the New scan page does the fast part of the feedback on the phone and
sends the server only frames worth keeping (`frontend/src/components/live/frameGate.js`): it
checks each camera image ~8 times a second for light, texture, blur (against the scan's recent
sharp frames), turning speed (gyroscope) and whether the view is new (turned at least 6°, or the
image changed), and keeps at most ~2 frames a second. Hints for those come at once; the server's
hints (coverage, tracking lost) come after them. The overlay follows the gyroscope between
`pose` messages (`motion.js`): the server's last camera, turned by how far the phone turned since
that frame's `captured_at`. When a new `pose` disagrees with where the gyroscope had the camera,
the difference is spread over a quarter second instead of a jump; new points fade in, a rebuilt
model cross-fades, and hints show only after they lasted 0.3 s and stay at least 1.5 s.
Walking still shows the server's delay (see "Constant cost per frame"); the AR mode tracks on
the phone and has none. A heading-up map at the bottom (`LiveMinimap.jsx`, drawn by the shared
`components/scan/CoverageMap.jsx`) shows the rough model from above, the path with each placed frame,
and which of the 12 directions are filmed. The screen is the same as the AR mode's
(`components/scan/ScanHud.jsx`): the server's model is drawn as blue dots, points triangulated since
the last rebuild as green ones (`components/scan/dotStyles.js`; Live has no amber, the phone sees no
3D), and a kept frame flashes the screen's edge.

## Running it

The API serves it under `/live` (`backend/main.py` mounts it): same process, same `SCANS_DIR`,
no hostname or volume of its own. Run the API as in the root README; then:

```bash
cd backend
python -m pytest live/tests -v      # about 2 minutes, mostly COLMAP on the synthetic room
python -m live.benchmark data/demo_rooms/seminar-room/before   # replay a recording at the phone's pace
```

## Open questions and ideas

- **Keeping up while walking** (none built): rebuild the rough model every 5 frames instead of 10
  (more CPU for the loop); cap COLMAP's threads per live session, so live and processing share the
  pod instead of fighting; push answers with server-sent events instead of the 1 s poll (the proxy
  must not buffer them: `X-Accel-Buffering: no`). Tracking on the phone is the AR mode; iPhones have
  no WebXR, so for them that would need WebAssembly SLAM.
- **Thresholds on real phones:** tune the frame gate at the top of
  `frontend/src/components/live/frameGate.js`.
- **Scan status:** the service only checks that the scan directory exists, not that the scan is
  still `collecting` (the API's `status.json`, see `api/store.py`).
- **Several replicas:** "one session per scan" is only enforced within one process.
- **Heading vs. model coverage:** how to combine them, and what `tilt` means exactly.
- **Load:** feature extraction uses all cores in every session (rebuilds half), and inside the
  API it competes with the processing worker. Several scans at once will need a thread cap.
