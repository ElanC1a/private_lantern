# Reconstruction

Frames of a room in, a 3D model out. Owner: Vincent. Two pipelines write the same outputs, so the
API, the viewer and the comparison treat every scan alike:

- **Classic** (Live and Upload scans): plain photos; [COLMAP](https://colmap.github.io) through
  `pycolmap` works out where each was taken. Model in arbitrary units.
- **AR** (`xr/`, the AR mode of New scan): the phone tracks itself with WebXR and sends poses, lens
  and depth; the server triangulates from those poses and fuses the depth. Model in metres, with an
  error and a tier per point.

Why it is built this way: design decisions 4–11.

## Output

| File | What |
|---|---|
| `room_model.json` | the `RoomModel` (`backend/models.py`): up to 100,000 points on the room's surfaces; AR scans also `point_errors` (standard error, metres) and `point_tiers` (0 core, 1 gap, 2 last resort), in the same order; other scans have None |
| `points.ply` | the same points with colours and normals (AR: also `tier` and `error`), for MeshLab, CloudCompare or Blender |
| `model/` | the COLMAP model with camera poses (opens in the COLMAP GUI) |
| `cameras.json`, `photos/` | position, direction and lens of every placed frame, and each frame at 640 px (`photos.py`): a viewer that puts its camera there sees the model as the photo shows the room |
| `preview/` | the newest preview of the model while processing, and the final one with colours and normals (`preview.py`, format in the [API README](../api/README.md#watching-the-model-being-built)) |
| `model_info.json` | AR only (`XrModelInfo`): metres, +y along gravity, the room's size and wall coverage, seconds per stage, `pose_check`, `depth_calibration`, the phone's own report |

- **+y is up** (as in three.js), centred on the median point.
- **Units:** classic models are not in metres. Two classic scans differ by a scale, a turn about the
  vertical and a shift; two AR scans only by a turn and a shift.
- **Colours** are the median over the frames that see a point (one frame with a reflection or a
  person walking by does not tint it); **normals** are fitted to the 16 nearest points and turned
  towards the cameras.
- **Filters (classic):** points seen in fewer than 3 frames or with a reprojection error over 2 px
  are dropped, as are far outliers and stray points (mean distance to the 8 nearest more than 3
  standard deviations above average; 2 dropped 40% of the far-wall points instead of 15%). Looser
  limits tripled the points more than 10 cm off in the lecture hall. AR scans keep triangulated
  points from 2 views and 3 px.

## Interface

The API calls it like this (layout of a scan directory: `scan.py`, AR additions: `xr/capture.py`):

| API | Call |
|---|---|
| `POST /api/scans/{id}/frames` | `Scan(path).add_frame(image_bytes, heading=..., tilt=...)`; raises `FrameError` (`.error` is a `ScanError`, answered as 422). |
| `PUT .../video`, `POST .../video/process` | `Scan(path).add_video(video_path)` in the worker (`video.py` has the rules; `VideoRequirementError` carries the message). |
| every 10 frames stored | `prepare_scan(path)` (`prepare.py`), see [below](#while-the-frames-arrive). |
| `POST /api/scans/{id}/process` | `process_scan(path, on_progress=...)`: blocks for minutes, uses all cores, never raises; returns a `ReconstructionResult`. |
| `POST /api/xr/scans/{id}/frames`, `/map`, `/process` | `XrScan(path).add_frame(...)`, the room map into `xr/room_map.json`, `process_xr_scan(path)` (`xr/__init__.py`). |
| `GET /api/scans/{id}` | the last `ProcessingProgress`, then the result's status, `error` and counts |
| `GET .../preview`, `/model`, `/cameras`, `/frames/{name}` | `preview_file(Scan(path))` and `load_preview_info`, `Scan(path).load_model()`, `cameras_path`, `photos_dir / name` |

```python
from reconstruction import FrameError, Scan, process_scan

scan = Scan(scans_dir / scan_id)
scan.add_frame(jpeg_bytes, heading=87.5, tilt=-3.0)   # per uploaded frame
result = process_scan(scan.root)                      # ReconstructionResult
model = scan.load_model()                             # if result.status == "ok"
```

| Status | Code | When |
|---|---|---|
| `incomplete` | `too_few_frames` | fewer than 20 frames (AR: 15) |
| `incomplete` | `partial_coverage` | fewer than half of the frames placed (frames `consistency.py` drops count as not placed) |
| `failed` | `no_reconstruction` | no model at all |
| `failed` | `internal_error` | a bug: logged, can be processed again |

`incomplete` means more frames can fix it: upload more, then process again; only the new frames cost
extra time. Frame rejections: `unreadable_frame`, `frame_too_small` (under 360p; AR depth-only
photos under 64 px), `invalid_metadata`, `scan_full` (900 frames; AR 2,000).

All settings are dataclasses: `Options` (`FrameOptions`, `SfmOptions`, `PointCloudOptions`) for the
classic pipeline, `XrOptions` (`TriangulationOptions`, `DepthOptions`, `RoomOptions`) for AR. The
server has no switch for this module: AR is always on (`XR_ENABLED` and `VITE_XR_ENABLED` were
removed on 9 Dec 2026; to take it out, see [below](#removing-ar)).

## Scanning the room

What the person scanning has to do. 1–3 are checked and answered with a code and a hint; the live
service and the AR guidance give feedback on most of the rest.

1. **20 to 900 frames** (videos: 2 s to 30 min, best 30 s to 5 min; `video.py`).
2. **At least 360p**, ideally 720p or 1080p.
3. **Most frames usable:** if under half can be placed, the scan is incomplete, with a hint.
4. **The normal 1× camera**, no zooming: the classic pipeline starts from a phone main camera's lens.
5. **Walk, don't just turn**: turning on the spot gives no depth.
6. **Upright and steady**, portrait or landscape: "up" comes from how the phone was held.
7. **Every wall, and end where you started**: closing the loop keeps the model from bending.
8. **Texture in view**: blank walls filling the frame, windows, mirrors and people walking through
   are not.
9. **Good, even light.**

For a before/after pair: same phone, similar path.

## Classic pipeline

### Where the frames come from

| Source | Frames stored |
|---|---|
| Live mode (`backend/live/`) | frames the phone keeps (sharp, a new view), at most about 2 a second; frames the live service skipped are stored too |
| Upload, a video the browser plays | the browser picks at most one per stretch (3 a second, up to 10 in videos under 20 s, at most 900), the sharpest moment of each, without dark, blank, badly blurred or repeated views (`video.py` has the rule) |
| Upload, a video the browser cannot play (or `VITE_FRAME_SPLIT=server`) | the whole video in 8 MiB parts; `Scan.add_video` picks the same frames on the server |
| CLI (`python -m reconstruction video.mp4 out/`) | `frames.py`: up to 150 equal time windows, the sharpest frame of each |

Every frame is checked, downscaled to 1280 px on its long side and stored with its sharpness. With
more than 300 frames (`SfmOptions.max_mapped_frames`) processing maps the sharpest frame of each of
300 stretches; up to 300, every frame is mapped, blurry ones too. With the earlier bound of 150, the
ETH meeting room's 5 and 7.4 minute videos came out `incomplete` and scattered; with 300 both closed
the loop (296 and 278 of 300 frames placed) in 1.8× the time.

### Steps

| Step | File | What | Time\* |
|---|---|---|---|
| Select | `frames.py` | at most 300 frames, the sharpest of each stretch | < 1 s |
| Features | `sfm.py` | SIFT, 4096 per frame, one shared `SIMPLE_RADIAL` camera, in batches of 16 for progress; skips frames already extracted | 7–15 s |
| Matching | `pairs.py`, `sfm.py` | each frame with its next 8 and the 12 most alike (image retrieval, below); every pair under 40 frames; skips pairs already matched. If mapping places under 80% of the frames, the remaining pairs are matched and mapping runs again (`retry_exhaustive_below`) | 11–26 s for 120 frames (46–61 s for every pair) |
| Lens | `sfm.py` | one quick mapping pass on about 50 of the sharpest frames (from 100 frames up), longest tracks only; starts from the live model's lens (`reuse_live_lens`), else 0.8 × the long image side; a result more than 15% off that guess is not used | 6–14 s |
| Mapping | `sfm.py` | COLMAP global SfM: all cameras at once, lens refined; again from the new lens if it moved by more than 2% (at most 3 passes) | 22–47 s per pass |
| Consistency | `consistency.py` | drops frames the model does not hold in place: fewer than 10 shared points with the main part *and* a camera outside the room, or held only by points seen at another scale (100× off). The global mapper once placed a weakly linked corridor stretch far away (15% of the points), and once shrank most of a hall's frames 30,000× next to a full-size stretch | < 1 s |
| Cleanup | `pointcloud.py` | filters, upright from the cameras' average "up", centred; normals and median colours | < 1 s |
| Photos | `photos.py` | `cameras.json` and 640 px frames | < 1 s |

\* 130–150 frames on 16 cores, CPU only (no CUDA here). Every stage is timed and logged at the end:
`reconstruction done: ... seconds per stage {...}`.

**Image retrieval** (`pairs.py`): a vocabulary of 1,024 visual words learnt from the scan itself
(k-means on RootSIFT, about 2 s for 120 frames), a tf-idf histogram per frame, compared. Nothing is
downloaded. Against every pair on earlier scans it keeps 25–26% of the pairs and 91–96% of the
inliers (demo rooms); whole demo-room runs went from 119–132 s to 70–96 s at the same accuracy
(4 Dec). On a room where every surface looks alike it picks nearly at random beyond the neighbours,
but the loop still closes. A real 31-frame scan matches every pair; a 53-frame one got 1–2 s slower.
`SfmOptions(matching="exhaustive")` restores the old behaviour.

**Why these defaults:** decision 4.
Starting from the live lens or the quick pass saves the second mapping pass (31–48% less time, same
accuracy). The quick pass uses the sharpest frames: on the blurred demo room every 2nd frame gave
anything from 156 to 1,700 px.

### Progress and previews

`process_scan(path, on_progress=...)` reports a `ProcessingProgress` at every step (`stage`:
`features` → `matching` → `mapping` → `finishing`, a `message`, `done`/`total` during `features`);
the API stores it in the scan's status. `preview.py` writes a preview whenever the model gets better:
the live service's rough model right away, then after each step of the global mapper (cameras
placed, bundle adjustment, points added) in the lens estimate and every mapping pass, and the final
model. Previews of one run share one frame. AR scans show the phone's raw depth within a second (up
to 4.5 m, `PREVIEW_MAX_DEPTH`), then the fused model.

### While the frames arrive

`prepare_scan(path)` (`prepare.py`, called by `api/prepare.py` every 10 stored frames, at most 20
frames per call, 4 cores) does on the new frames what processing would do anyway, into the same
`database.db`: full-size SIFT and the matches with the next 8 frames (classic), SIFT with the
phone's lens (AR; none on depth-only frames). Same model either way. Live scans are not prepared,
nor classic scans over 300 frames (`max_mapped_frames`). A call stopped half-way leaves complete entries only.

End to end through the API (16 cores shared with other jobs), frames uploaded at 2 a second, then
`process`:

| | prepared | not prepared |
|---|---|---|
| classic, 120 frames: whole processing | 63, 69 s | 77, 90 s |
| AR, 112 frames: whole processing | 9.4, 9.6 s | 16.5, 17.4 s |

Same models (classic 120 of 120 frames placed and the same points; AR points within 1.5%, as between
two runs). Uploads were not slower.

## AR pipeline (`xr/`)

The phone runs WebXR (Chrome on Android with ARCore) and does everything that must happen while
filming; the server never estimates poses. An AR scan is an ordinary scan directory (frames in
`frames/`, the WebXR data in `xr/`), so the viewer and comparisons work on it unchanged.

| Where | Step |
|---|---|
| phone | WebXR pose of every camera frame, in metres and upright |
| phone | **keyframes** (`components/xr/keyframes.js`): no earlier keyframe within 12 cm and 5°, tracking good, turning under 90°/s, walking under 1 m/s, sharpness at least 0.4 of the recent median; at most 800 |
| phone | **depth-only frames** (`components/xr/capture.js`, with depth): about 4 a second between keyframes while tracking is good, turning under 120°/s, walking under 1.5 m/s, moved 4 cm or turned 2°; no blur check; at most 1,200 |
| phone | guidance from its own room map (`roomMap.js`): coverage wall by wall from WebXR's detected planes, else in 16 directions; one instruction at a time; the dots (decision 12) |
| phone | upload over plain HTTP (`api/xr.py`): per keyframe JPEG + pose + lens + sharpness (+ depth, 160 px on the long side), ~115 kB; per depth-only frame its depth and the 160 px copy as photo, ~27 kB; the session report and room map at the end |
| server | `xr/triangulate.py`: SIFT with the phone's lens, matching only frames whose views overlap (`xr/pairs.py`), triangulation with the poses fixed |
| server | **drift correction**: one bundle adjustment (poses and focal length free), back into WebXR's world (tilt from gravity, heading, scale and shift fitted to the tracked path), triangulated again; kept only if the depth maps agree with it ([below](#drift-correction-checked-against-the-depth)) |
| server | keyframes much blurrier than their 10 neighbours (below 0.4 of their median) become depth-only (without depth: dropped; never below 15 frames) |
| server | `xr/calibrate.py`: the depth's distance-dependent bias measured against the triangulated points and taken out, only if that predicts held-out points better ([below](#depth-calibrated-against-the-triangulated-points)) |
| server | `xr/depth.py`: the depth maps (up to 6 m) fused along their rays (TSDF) in three tiers ([below](#depth-fusion-in-three-tiers)); at most 600 depth-only frames, evenly over time |
| server | `xr/roommap.py`: points outside the room or under its floor dropped; share of the walls covered |
| server | outputs as above, plus `model_info.json` (`method`: `combined`, or `triangulate` without depth) |

### What the phone sends besides poses and depth

| Data | Sent as | Used for |
|---|---|---|
| sharpness (Laplacian variance of a 160 px copy) | `sharpness` in the frame's `meta` | blurry keyframes become depth-only (`XrOptions.blur_ratio` 0.4) |
| the room map: 10 cm top-down cells, WebXR's planes, the walls with their filmed strips, the path | `POST /api/xr/scans/{id}/map` → `xr/room_map.json` | the room's outline and floor, `room.coverage` (share of the walls with model points within 15 cm) |
| WebXR plane detection (optional feature; may need `chrome://flags` → WebXR Incubations) | in the room map | guidance wall by wall (50 cm strips, each filmed from two places 30 cm apart, done at 80%); without it: 16 directions and the map's cells |
| depth-only frames | ordinary frames with `depth_only: true` (in-between ones also `between: true`) | depth fused with the keyframes' (posed with the drift correction of the nearest keyframe); no features, not among the model's photos; `XrOptions.use_depth_frames=False` leaves out the in-between ones |
| the session report (coverage, timings measured on the phone) | `POST /api/xr/scans/{id}/session` → `xr/session.json` | returned by `GET /api/xr/scans/{id}/info` |

### Drift correction checked against the depth

Raw WebXR poses are 4–6 cm off for triangulation (1% drift and a 1% wrong focal length); one bundle
adjustment brings that to the classic pipeline's 0.3 cm, also with three times the drift. On scans
with weak texture, though, the bundle adjustment fits noise: on HG E5 it moved keyframes by 20 cm and
scattered the depth maps. So the correction is checked (`XrOptions.check_correction`,
`depth.agreement`): the mean over frame lags 1, 5 and 20 of the median share of depth pixels that
agree (within 5 cm or 2%) under each set of poses. If WebXR's poses agree better by 0.05
(`correction_margin`), the points are triangulated again from them. The values are in
`model_info.json` `pose_check`. HG E5: 0.28–0.30 corrected against 0.37 tracked → WebXR's poses,
depth pixels covered 49% → 65%, seat rows single instead of doubled. Five other phone scans: within
0.035, correction kept. Simulated rooms: correction always kept.

The correction is the same on every run of the same scan, at any `num_threads`: images are
renumbered by name (`triangulate.canonical_ids`; COLMAP numbers them in the order its extraction
threads finish), SIFT matching and the bundle adjustment run on one thread (+2–10 s), and RANSAC in
the match verification is seeded (decision 7).

What the check cannot judge: on the stuz2 halls the correction moves most keyframes 10–15 cm
(median) but a few by 0.5–1.4 m (`f7bd1155`: 10 of 119 in the old runs, 1 now, up to 84 cm). Those
frames' depth hardly overlaps their neighbours' (11% of pixels agree under either pose, 29% for
the others), so the check's median does not move. Such jumps are not drift (it changes slowly);
a per-frame limit is an open idea, not built.

### Depth fusion in three tiers

`xr/depth.py` (`DepthOptions`): TSDF on 3 cm voxels, truncation 12 cm, depth up to 6 m (`MAX_DEPTH`
in `capture.js` too); ghost surfaces that other frames see through are dropped. The grid is sparse:
blocks of 8³ cells only where depth votes (`_BlockGrid`), with exactly the dense grid's points
(bit for bit on six phone scans). Memory follows the surfaces seen, not the room's volume: stuz2
`fd9aba47`'s 30 × 9 × 16 m box is 160 M cells, of which 8 M get votes; fusing it took 6.1 GB peak
and 65–82 s with the dense grid, 1.2 GB and 20–23 s with 38 k blocks; rooms take the same time
(±5%). What the core rule drops fills the holes it leaves, flagged (`DepthOptions.tiers`, on; off
gives exactly the old points):

| tier | `point_tiers` | cells | standard error | see-through tolerance | only where nothing of an earlier tier is within |
|---|---|---|---|---|---|
| core | 0 | `min_weight` or 3 frames | 2 cm or 0.5% of the distance (TSDF votes) | 12 cm | - |
| gap | 1 | `min_weight` or 3 frames | 10 cm (measured on the depth maps) | 20 cm | 10 cm |
| last resort | 2 | 2 frames | 25 cm (measured on the depth maps) | 50 cm | 25 cm |

- Triangulated points are core with a fixed 2 cm (`xr.SPARSE_ERROR`: their reprojection error says
  2–3 mm, but in the simulated room they are 2.1 cm off).
- Errors of gap and last-resort points come from the frames whose depth is within 50 cm
  (`window`): the mean offset of the surface they measured from the point and their spread over
  √frames, plus a prior of 2 cm + 3% of the distance (`noise`).
- The see-through tolerance is twice the tier's error bound (`see_through`); with the core's 12 cm
  in every tier, HG E5's depth covered 65.4% instead of 70.6% (its black seats disagree by 10–30 cm).
- The last resort needs two frames (`last_views`): with one, HG E5 got 52k instead of 21k such
  points and 2,818 instead of 146 more than 5 cm below the floor.
- At the 100k cap the thinning keeps one point per voxel, a core point first.
- The viewer draws gap points at 0.7× and last-resort points at 0.5× the size, greyer and darker, and
  frames the view on the core points (`frontend/src/components/viewer/PointCloud.jsx`).

Real phone scans, main against tiers (8 Dec). Covered: share of the measured depth pixels (up to
6 m) with a model point within max(5 cm, 2% of the depth).

| scan | covered | points | tiers 0 / 1 / 2 | median error said, 1 / 2 |
|---|---|---|---|---|
| HG E5 (tiered hall, glossy black floor) | 64.7% → **69.7%** | 99,758 → 97,869 | 71,677 / 13,075 / 13,117 | 7.2 / 13.5 cm |
| stuz2 `fd9aba47` (20 × 30 m hall, glossy floor) | 27.2% → **43.1%** | 45,858 → 97,639 | 36,235 / 34,017 / 27,387 | 7.5 / 14.4 cm |
| stuz2 `f7bd1155` | 26.8% → **42.5%** | 45,416 → 99,838 | 40,007 / 26,785 / 33,046 | 7.2 / 13.8 cm |
| desk `3d2ce85f` | 74.8% → **76.5%** | 19,051 → 21,235 | 19,051 / 2,079 / 105 | 7.3 / 15.6 cm |
| desk `7bb6a292` | 80.3% → **81.7%** | 18,267 → 20,090 | 18,267 / 1,482 / 341 | 7.6 / 16.4 cm |
| `aa159e03` | 55.8% → **56.5%** | 35,135 → 36,983 | 35,135 / 1,548 / 300 | 6.9 / 9.5 cm |
| `ba9b73b8` | 56.4% → **60.4%** | 46,799 → 61,666 | 46,799 / 6,263 / 8,604 | 6.5 / 11.3 cm |
| office, 8 Dec | 57.2% → **59.7%** | 50,889 → 57,511 | 50,889 / 4,347 / 2,275 | 7.4 / 12.2 cm |

On the simulated demo rooms (hardly any holes) the tiers add few points: gap points are 9–15 cm off
(median, said 7.2–7.7 cm), last-resort points 27–44 cm (said 17–23 cm). So the stated errors
understate: the gap tier's points are 1.3–1.9× as far off as said, the last resort's 1.1–2.5×; the
comparison counts them twice as large. Fusion takes up to a third longer (HG E5 24 → 30 s, stuz2
75 → 99 s), for the see-through test of the candidates far from the earlier tiers.

### Depth calibrated against the triangulated points

Phone depth (depth from motion) is off by a few percent in a way that depends on the distance and
differs per scan: against its own triangulated SIFT points the seminar room's depth is 2–5% short
at 1.5–3.5 m, the office's 5–7% long at 1–2 m, the desks' within 1% (calibrate.py has the table).
Averaging frames does not remove it. `xr/calibrate.py` (`XrOptions.calibration`) measures the ratio
SIFT depth / phone depth per band of measured depth, at every observation of a well-tracked point
(track of 3+, reprojection error up to 2 px) where the depth map is smooth, and scales each depth
map by it before fusion (bands need 50 observations from 8 frames and an interquartile range of the
ratio up to 0.15; ratios within 1% count as 1).

On some scans that makes things worse (stuz2: more points below the floor), so it is checked on
points it was not fitted on, as the drift correction is checked against the depth: the points (not
their observations) are split into two random halves (seeded), the ratios fitted on one half and
the median |phone depth − SIFT depth| / SIFT depth measured on the other's observations, raw and
calibrated, both ways, averaged. The calibration fitted on all points is applied only if that
error drops by 5% (`min_improvement`) with at least 500 held-out observations in each half
(`min_heldout`). An observation's error is mostly random and averages out in fusion, so 5% of it is
much of the systematic part: on the simulated rooms unbiased depth gains 0.0% (nothing applied),
phone-like bias 6.3–27.6%; other halves move it by under a point. `model_info.json`
`depth_calibration`: `applied`, `heldout_before`, `heldout_after`, `observations`, `bands`.

Evaluation (9 Dec), each scan's fusion re-run from the same poses and depth; fitted on half the
points, measured on the other half (SIFT within 3 cm: share of those held-out points with a core
point within 3 cm); base / ungated / gated:

| scan | held-out error | applied | points >10 cm below the floor | floor offset | SIFT within 3 cm |
|---|---|---|---|---|---|
| desk a | 1.81 → 1.81% | no | 31 / 34 / 31 | +1.3 / +1.3 / +1.3 cm | 57.0 / 57.7 / 57.0% |
| desk b | 1.76 → 1.71% | no | 110 / 113 / 110 | −0.6 / −0.9 / −0.6 cm | 54.2 / 54.1 / 54.2% |
| seminar room `aa159e03` | 3.33 → 2.90% | yes | 666 / 691 / 691 | +0.5 / −1.1 / −1.1 cm | 39.9 / 44.6 / 44.6% |
| office `ba9b73b8` | 5.61 → 4.17% | yes | 7,547 / 5,359 / 5,359 | −5.4 / +0.1 / +0.1 cm | 21.1 / 25.2 / 25.2% |
| stuz2 a | 6.62 → 6.30% | no | 50,487 / 52,014 / 50,487 | +1.4 / +2.5 / +1.4 cm | 2.9 / 3.6 / 2.9% |
| stuz2 b | 5.06 → 5.00% | no | 53,680 / 54,563 / 53,680 | −5.5 / −5.7 / −5.5 cm | 3.9 / 3.8 / 3.9% |
| 8 Dec scan | 4.55 → 4.40% | no* | 9,136 / 8,918 / 9,136 | −1.0 / −0.7 / −1.0 cm | 21.2 / 21.4 / 21.2% |
| HG E5 | too few (940) | no | 1,494 / 1,164 / 1,494 | +9.1 / +10.1 / +9.1 cm | 21.1 / 23.5 / 21.1% |

\* On all its points (as the pipeline runs it) the 8 Dec scan gains 5.2% and is calibrated: 9,232
points below the floor, offset −0.7 cm, agreement 0.284 against 0.285: unchanged within noise. The
full pipeline with the check decides the same as the table on the other seven.

Simulated demo rooms, median distance of core points to the true surfaces (and points within 5 cm
of the surfaces): unbiased depth 0.88 / 0.81 / 2.27 / 1.52 cm, the same in all three variants (not
applied); `simulate.PHONE_DEPTH` (per-frame scale 2.5%, 2% per metre short beyond 1.5 m) 4.89 /
4.33 / 7.68 / 6.68 cm base, 2.96 / 2.64 / 3.06 / 2.74 cm calibrated (applied in all four; covered
70 / 69 / 51 / 56% → 89 / 88 / 78 / 85%). The desk pair (no real change) reports 12 changes base
and gated, 11 ungated. The calibration with its check costs 0.1–0.3 s per scan; fusion time is the
same.

What it cannot judge: on the seminar room the floor moves 1.6 cm down relative to WebXR's floor
plane while the held-out points agree better; the triangulated points are the reference, and
their own systematic error is what the 1% tolerance allows for. A per-frame scale (depth from
motion gets each frame's scale from a short baseline) made five of eight real scans worse and is
not used.

### The room map's cut and the floor

`xr/roommap.py` (`RoomOptions`), from the phone's room map:

- **Outline:** wall planes when they surround the walked path (13 of 16 directions, as on the
  phone), else tall cells (1.2 m of points above the floor); their convex hull with the path, plus
  30 cm.
- **Floor:** the lowest horizontal plane at least 80 cm below the phone's median height (not a
  desk) with at least a quarter of the largest such plane's area (not a stray patch, but the lowest
  tier of a lecture hall); without planes, the map's lowest point. Until 7 Dec it was the largest
  plane, which cut HG E5's front rows.
- **Cut:** points outside the outline or more than 15 cm below the floor are dropped, unless that
  would drop over 40% (then the map is wrong). Whether to trust the map is decided on the core points;
  gap and last-resort points are cut either way.
- **Floor reflections stay:** glossy floors mirror the room, and the phone's depth measures the
  mirror image consistently from every view. HG E5 keeps about 1.5k such points, stuz2 550–750, plus
  1.8–3.3k gap-fill points 5–15 cm below its floor (flagged). Why both fixes were rejected:
  decision 11.

### AR against classic: what the evaluation showed

Both pipelines on the same 120 rendered frames per demo room (2 Dec, `xr/evaluate.py`, removed on
7 Dec with the A/B button; it is in the git history). WebXR poses were the true path plus tracking
error (`xr/simulate.py`: 3 mm / 0.1° jitter, 1% drift per metre, 0.3°/m heading drift, 0.5% scale,
lens 1% off), depth the true depth made phone-like (160 px, smoothed, noise 1% of the distance plus
0.5% per m², 8% holes, 1% outliers). Point errors after the best similarity fit of the camera path;
"complete": share of the filmed surfaces with a point within 5 cm.

| Seminar room | Time | Points: median / p90 | Complete | Metric median |
|---|---|---|---|---|
| classic | 120–147 s | 0.3 / 1.3 cm | 40% | - |
| AR, poses as tracked | 20 s | 4.8 / 12.3 cm | 26% | 4.0 cm |
| AR, drift corrected | 30 s | 0.3 / 1.3 cm | 40% | 1.1 cm |
| AR, depth only | 4 s | 1.3 / 3.4 cm | 78% | 1.1 cm |
| AR, corrected + depth (what runs) | 33–63 s | 0.8 / 2.9 cm | 99% | 0.9 cm |

- **About 4× less server time** with the same frames.
- **Same accuracy once drift is corrected**; refining the focal length was the biggest single gain.
- **Metres:** scale off by WebXR's own error (0.4–1.2%), points 1–2 cm from the true surfaces
  without any scale fit.
- **Blank walls break the classic pipeline silently:** on the blank-walled seminar room it reported
  `ok` with a camera path 64 cm off and points 47 cm off; AR stayed within 2 cm. With 40% blurred
  frames both stay usable.
- **Depth fills the walls:** 88–99% complete instead of 40–52%, at 0.7–0.8 cm median in the small
  rooms and 1.6–2.5 cm in the lecture hall and tent, whose walls are 3–6 m away (7 Dec: fusion up
  to 6 m with the 3-frame rule; before, 53% and 67% complete).
- Not tested in simulation: depth getting worse on blank walls or glass (phones without a depth
  sensor estimate it from the images), and relocalisation jumps after tracking loss (those frames
  are marked `tracking: false` and left out).

### Tried and rejected

Pose priors in the bundle adjustment
(decision 7);
one looser precision for every point, a fill-only rule, a distance-relative see-through test and
plane fill (decision 8);
a room layout with walls at any angle
(decision 10); two
floor-reflection cuts (decision 11).

### The phone's share

`node scripts/bench-xr.mjs` (from `frontend/`) replays a simulated walk through the page's real
per-frame code in Node: 2.5 ms per second without depth, 9–10 ms with, on a desktop; times 4–6 for
mid-range to low-end phones: **10–61 ms per second, 1–6% of one core**. Not measurable in Node:
reading the camera texture back, JPEG encoding, drawing, uploading (about 2 Mbit/s with depth). The
page times those on the phone and sends them in `xr/session.json`.

### Removing AR

The classic pipeline never reads anything the AR pipeline writes. AR has no switch (the server's
`XR_ENABLED` and the build's `VITE_XR_ENABLED` were removed on 9 Dec 2026: AR is the main mode and
was never turned off). To remove it altogether: `backend/reconstruction/xr/`, `backend/api/xr.py` and their tests
(`api/tests/test_xr.py`, `reconstruction/tests/test_xr*.py`), the router line in `backend/main.py`,
`frontend/src/components/xr/`, `pages/XrScan.jsx`, `api/xr.js`, `scripts/bench-xr.mjs`, and the
`xr` entry and lazy import in `pages/Scan.jsx` and the `/xr` redirect in `App.jsx`. AR scans on disk
stay viewable and comparable.

## Running it

From `backend/`:

```bash
pip install -r requirements.txt -r reconstruction/requirements.txt
python -m reconstruction room.mp4 out/        # a video → out/ as a scan directory with all outputs
python -m reconstruction.benchmark --synthetic 150 --compare   # rendered room, known camera path
python -m reconstruction.benchmark data/scans/<id> --compare   # a real scan (works on a copy)
```

`benchmark` prints frames placed, points, mapping passes, focal length, seconds per stage and (for
the synthetic room) the path error; `--compare` also runs without the lens shortcuts; a live scan
runs "fresh" and "recorded".

**Demo rooms** (`demo_rooms.py`): photo-like synthetic rooms (lecture hall, seminar room, lounge,
event tent) with painted walls, pictures, shelves, windows, wooden floors and furniture, baked
lighting; each filmed before and after something moved, on the same path. They are the frontend's
example rooms.

```bash
python -m reconstruction.demo_rooms render data/demo_rooms                            # frames only
python -m reconstruction.demo_rooms run data/demo_rooms --api http://localhost:8000   # + reconstruction and comparison
python -m reconstruction.demo_rooms check data/demo_rooms                             # alignment against the truth
```

`run` writes `data/demo_rooms/manifest.json`; then `node scripts/export-demo.mjs
../backend/data/demo_rooms/manifest.json` in `frontend/` copies the results into `public/demo/`.
Rendering takes a few minutes on 12 cores, the whole run about an hour.

### Auditing finished scans

```bash
python -m reconstruction.audit data/scans --sheets /tmp/sheets --json /tmp/audit.json
python -m reconstruction.audit data/scans --api http://localhost:8000   # also what the API serves (GET only)
python -m reconstruction.audit ../frontend/public/demo                  # the built-in examples, against their true camera path
```

reads scans without changing them and prints a table: per scan whether everything it claims is
there and right (counts in status.json against the files, room_model.json and its per-point lists,
points.ply, the final preview the viewer takes its colours from, cameras.json against photos/,
frames/ and model/, every photo against its frame, the AR xr/ frames, depth maps and
model_info.json, a bundle export that imports again), how well each photo lines up with the
model seen from its camera (`ncc` of the points' colours with the photo, the best image shift,
depth edges against photo edges, and whether a mirrored photo, a neighbour's pose or, for AR, the
phone's own pose fits better), the AR depth maps against the model (median |Δ|, share within
5 cm), and a verdict. `--sheets` draws the worst and the median camera of each scan (photo,
model from there, points over the photo, edges). Exit code 1 if a finished scan fails.

## Tests

```bash
python -m pytest reconstruction/tests -v
```

The tests render a synthetic room (a textured box with furniture, known camera path) and reconstruct
it: camera path within 3 cm RMS, upright within 5°, points on the true surfaces; a run through
`Scan.add_frame` and `process_scan` as the API does; progress and previews in order; the lens
shortcuts; normals facing into the room; colours robust to one odd frame; detached or wrongly scaled
stretches dropped (`test_consistency.py`); points projected with `cameras.json` landing where COLMAP
saw them; frame storage (`test_scan.py`), video frames (`test_video.py`), retrieval pairs, prepare.
AR: `test_xr.py` (about a minute: storage and axes, pairs closing the loop, a full run with doubled
drift: path within 3 cm and level within 1.5° without any scale fit, room size within 25 cm),
`test_xr_calibrate.py` (a distance-dependent depth bias measured and taken out; applied only when
held-out points improve, not for unbiased depth or too few observations; the split is by point and
the same on every run), `test_xr_phone_data.py` (outline from planes and from cells, the floor rule including the lowest tier
of a tiered hall, cleaning and not trusting a map that would remove most of the model, wall
coverage, blurry frames, a drift correction that scatters the depth maps), `test_xr_depth.py` (the
tiers; the sparse grid against a dense one, bit for bit). `test_xr.py` also checks that the drift
correction is the same with one thread and with four on a database numbered out of order. No
recordings are committed.

## Known limits and open ideas

- Live and Upload models have no real-world scale; the viewer shows no distances for them.
- Mapping is most of a classic scan's time ([Steps](#steps)). Ideas, not built: drop blurry and
  near-duplicate frames also in scans of up to 300 frames; extract full-size features in idle time
  while scanning live (the live service's are 640 px, so processing extracts and matches every
  frame itself, about 13 s for 120 frames); COLMAP with CUDA (local only, the cluster has no GPU).
- AR depth that disagrees with itself (glossy black floors, thin seat backs, walls beyond 6 m) is
  only gap-filled, with large errors; floor reflections stay (above).
- Fusion time grows with the depth frames; the 600-frame cap bounds it.
- The thresholds of the AR guidance (80% of a wall, the 40% cleaning limit) were set on a few real
  scans only.
