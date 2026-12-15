# Benchmarks

How well alignment, change detection and the twin's labels work, against known truth. Nothing here
runs in the app. Run every command from `backend/` with the
[backend dependencies](../README.md); outputs go under `backend/data/` (not
committed). Alignment and change detection are timed; scoring, camera checks and reports run outside
the timer.

| Script | What it scores | Truth |
|---|---|---|
| `demo_comparisons.py` | the shipped demo comparisons against the current code | the shipped files |
| `alignment.py` | alignment and changes on the demo rooms and seminar walks, per ICP limit | `demo_truth.json` (scripted layouts) |
| `verify_changes.py`, `verification.py`, `camera_visibility.py` | camera and floor checks of the change candidates (experimental) | as above |
| `synthetic_moves.py` | changes injected into real AR scans | exact (injected) |
| `move_pairing.py`, `synthetic_walks.py` | move pairing variants on identical clusters: change locations and links (experimental) | `demo_truth.json`, scripted layouts |
| `endpoint_verification.py`, `endpoint_suite.py`, `endpoint_walks.py`, `endpoint_real.py` | camera verification of every change end, scored by location and by link (experimental) | as above, generated walks, `real_pairs.py` truth files |
| `real_pairs.py` | both detectors on real before/after pairs | paper notes (`real_truth/`) |
| `objects.py` | the twin's object labels | demo furniture, hand counts (`object_truth/`) |

Tests: `python -m pytest benchmarks` (scoring, placement, camera visibility, verification,
synthetic moves, real pairs, objects, and the demo check below).

## Shipped demo comparisons

`frontend/public/demo/<room>/comparison.json` and the counts in `frontend/src/mocks/demoRooms.json`
are results the frontend shows without a server. `demo_comparisons.py` re-runs them with the current
code (as `api/worker.py` does: classic pairs, default options), then verifies every end of every
change with the other scan's cameras (`demo_verification.py`, the `endpoints-relaxed` variant of
[the 9 Dec experiment](#verification-and-move-pairing-experiments-9-dec); the examples only, never
the API), and lists every difference, labels and `uncertain` included; `test_demo_comparisons.py`
fails while they differ. After a change that is meant to alter them:

```sh
.venv/bin/python -m benchmarks.demo_comparisons           # check; exit status 1 if stale
.venv/bin/python -m benchmarks.demo_comparisons --write   # rewrite the shipped files, then commit them
```

## Alignment runs

```sh
.venv/bin/python -m benchmarks.alignment
open data/alignment-benchmark/report.html
```

The report compares 35, 60, 100 and 150 ICP iterations (`--iterations`) on the four shipped rooms.
Select a room and two limits, or click **Inspect in 3D**. The adjacent `results.json` holds
positions, matches, misses and timings. Rounded exported points can differ slightly from the
historical shipped comparison. One room, repeated, in its own directory:

```sh
.venv/bin/python -m benchmarks.alignment --rooms lecture-hall --iterations 60 100 150 \
  --repeats 3 --out data/lecture-recheck
```

Demo results at 100 iterations (classic pairs, default options; strict hits / false alarms;
`e4aee50`, re-run with the same result on `8dc4b07`, 9 Dec): seminar 1 / 3, lecture hall 2 / 3,
lounge 0 / 0, event tent 3 / 4. These were the rooms filmed on one small lap looking out, which
never saw the middle of the room.

On 10 Dec the rooms were filmed again on `demo_geometry.DEMO_WALKS` (a lap near the walls looking
in, a turn, the small lap looking out; 270 frames, all placed). Every end of every move, removal
and addition is found, but no true move is linked: the chairs and tables show as a `missing` and a
`new` end, and in the lecture hall the removed chair is linked to the lectern's new place (a wrong
move, both of whose ends are real changes, so verification keeps it). Per end (a move is an old and a new end, 30 cm margin; true ends found / false ends):

| | API (as a real pair would be) | shipped, verified |
|---|---|---|
| seminar room | 5/5 · 2 | 5/5 · 0 |
| lecture hall | 4/4 · 3 | 4/4 · 1 |
| student lounge | 0/0 · 0 | 0/0 · 0 |
| event tent | 5/5 · 8 | 5/5 · 0 |

`endpoints` (a 15% patch) also withheld two seminar chair ends, at 12% and 14%. Verification uses the cameras
the frontend ships (every 3rd frame, `export-demo.mjs --photo-every 3`): with every 6th it also
withholds a seminar chair end.

## Change verification (experimental)

Robin's camera and floor checks of the change candidates. They run after move pairing, on standalone
`new` and `missing` reports, in the benchmark only.

- **Camera** checks a new cluster in the before scan and a missing cluster in the after scan. Each
  supported point needs depth behind it from two directions at least 12° apart, each with ≥ 3
  consistent depth pixels in a 5×5 window at quarter resolution. Independent same-depth evidence
  cancels that point's vote. A connected patch of ≥ 6 points covering ≥ 15% of the cluster confirms
  the change; otherwise it is **uncertain**.
- **Floor** fits a gently sloping surface around each point in both scans (radius 3 clustering
  cells, height tolerance 0.3 cells). Agreement at every point yields **same local surface**; partial
  support is shown as a count. Local fits allow stairs.
- **Both** use the camera verdict unless the floor explains the whole cluster: then **same local
  surface**, or **uncertain** if the camera also confirms a change.

With the shipped seminar scans (no API server needed):

```sh
.venv/bin/python -m benchmarks.alignment --rooms seminar-room --iterations 100 \
  --camera-visibility --out data/seminar-baseline
.venv/bin/python -m benchmarks.verify_changes data/seminar-baseline/results.json \
  --room seminar-room --output data/verification-demo/results.json
```

### The 3D debugger

From `frontend/`, `npm ci` once, then `npm run debug:alignment`, and open
http://127.0.0.1:18301/debug/alignment (dev server only). Choose **Verification · shipped seminar**
under **Benchmark**, then **100 iterations**; toggle **Camera verification** and **Floor check**.
Select a prediction for its verdict, or **Show withheld markers** to see withheld candidates in grey.

- **Load latest run** opens the newest [registered report](debug_reports.json); **Other results**
  opens a shared or unlisted `results.json`.
- **Ground truth** shows expected bounds, **Detector predictions** the source points (cyan before,
  orange after); switch between **Overlay points**, **Before** and **After**. **Inspect a pair**
  shows accepted, rejected or ambiguous move partners. Shipped comparisons contain final predictions
  only.
- **Require "moved"** scores by change kind and distance to expected bounds (default `--margin`
  20 cm), at both ends for a move. With it off, `missing` at the old location and `new` at the new
  one earn a full match together or partial credit individually (an asterisk marks endpoint credit).
  Each report counts once. The CLI gives strict scores and lists complete endpoint pairs.
- A marker is identified by **room, direction, iteration limit and marker number**. Ground truth
  comes from the scripted layouts: update [demo_truth.json](demo_truth.json) when a fixture changes.
  The known camera walk places predictions in room metres for scoring.

### The two seminar walks

Both walks record two chair moves and one crate addition. The **inward** walk (`furniture`) films the
centre for 120 frames; the **perimeter** walk adds a 30-frame turn and 120 frames facing the edges.
Start a local API (`.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 18303`), then:

```sh
for walk in furniture perimeter; do
  room="seminar-room-$walk"
  capture="data/seminar-$walk"
  results="data/$walk-benchmark"
  .venv/bin/python -m reconstruction.demo_rooms run "$capture" --rooms "$room" \
    --api http://127.0.0.1:18303 --workers 4
  .venv/bin/python -m benchmarks.alignment --capture "$capture" --rooms "$room" \
    --iterations 100 --camera-visibility --out "$results"
  .venv/bin/python -m benchmarks.verify_changes "$results/results.json" \
    --room "$room" --manifest "$capture/manifest.json" --output "data/verification-$walk/results.json"
done
```

With existing baseline reports, run only the last command per walk. Add `seminar-room` to `--rooms`
for a shipped reference. **Replay** uses saved clusters; replace `--output …` with `--reverse` to
score the crate as missing; add `--fresh` to refit alignment and regenerate candidates; use a new
capture directory to repeat reconstruction.

**Camera evidence** for a saved run (omit `--manifest` for shipped rooms; for a walk, repeat with
`--layout seminar-room` to add the **Known layout** reference):

```sh
.venv/bin/python -m benchmarks.camera_visibility data/perimeter-benchmark/results.json \
  --room seminar-room-perimeter --manifest data/seminar-perimeter/manifest.json \
  --output data/perimeter-benchmark/results.json
```

Each column is a share of cluster points evaluated in the opposite scan, at both ends for moves. A
camera contributes when ≥ 5% of the cluster is in frame; depth tolerance is 8 cm + 3% of the
camera depth.

| Column | When a point counts |
|---|---|
| In frame | at least one contributing camera includes it |
| Free | at least two frames see farther, and farther votes exceed same-depth votes |
| Same | same-depth votes exceed farther votes and equal or exceed nearer votes |
| Blocked | every available depth stops in front |
| No depth | in frame, with no depth in any contributing view |
| Reached | at least one observation reaches or passes it |

**Results: strict false alarms at 100 iterations** (6 Dec, `9fe864e`, before the floor band; saved
rows replay historical clusters; fresh rows refit each direction):

| Walk and direction | Baseline | Camera | Floor | Both |
|---|---:|---:|---:|---:|
| Saved inward, addition | 18 | 3 | 16 | 3 |
| Saved perimeter, addition | 14 | 4 | 13 | 4 |
| Fresh inward, addition | 15 | 2 | 13 | 2 |
| Fresh inward, removal | 12 | 2 | 10 | 2 |
| Fresh perimeter, either direction | 14 | 4 | 13 | 4 |

On `e4aee50` (with the floor band, `floor_plane`) the fresh perimeter run gives 7 baseline and 4 with
both checks: the floor band removes seven floor-level clusters before clustering. The saved replays
cannot change; the fresh inward rows were not re-run.

- **Crate.** Camera verification kept the perimeter crate and withheld the inward crate in both
  directions; floor alone kept both. On saved inward #11, **Free** was 38% with sparse depth and 97%
  with the known layout.
- **Floor.** Fourteen of the 18 saved inward false alarms were within 1.2 cm of floor height at their
  centres; layout rays reached every sampled point on 11 patches, yet free-space support rounded to
  0% on all 14. Each check withheld perimeter floor #8 (84/84 points supported by the floor, 82/82
  after refitting).
- **Chairs.** Neither walk produced a paired move. With both checks on and **Require "moved"** off,
  saved perimeter matched the crate (#10) and both moves via endpoints; saved inward matched the
  window-side chair (#5 + #15), credited the opposite chair's old location (#1), and withheld its
  destination (#8) and the crate (#11). Both walks scored zero false alarms in this mode.
- **Upstream.** Point-to-plane alignment (`8bd184e`) gave the same strict counts in all four fresh
  runs; all registered cameras belonged to the main group, so the detached-frame filter (`5b2bb5f`)
  drops none here.

Ideas for improving it are in [changes](../changes/README.md#open-questions-and-ideas).

## Move pairing variants (experimental)

`move_pairing.py` aligns and clusters each case once with the production defaults, then pairs the
same clusters with each matcher in `VARIANTS`. Only `baseline` (production) is left: `exact-only`
(production without partial moves) went with the `CHANGES_PARTIAL_MOVES` switch on 9 Dec 2026; to
try another matcher, add a name there and branch on it in `run_variant`. It gives two scores per
variant:

- **Detection**: every move, in truth and in the reports, counts as a disappearance at the old
  place and an appearance at the new one; these ends are matched one to one by side and position
  (`--margin`, 20 cm), whatever was paired. Hits, misses, false alarms, and with `--verify` the
  reports withheld by the camera and floor checks.
- **Association**: each reported move is correct (its ends hit the two ends of one true move) or
  wrong; a true move with both ends found but no link is unresolved (`split`).

With `--verify`, every cluster gets a camera + floor verdict independent of pairing: `today` lets
a link bypass verification (as `verify_changes.py` does), `per_end` keeps a link only if both of
its ends are confirmed.

```sh
.venv/bin/python -m benchmarks.move_pairing --cases shipped --verify --out data/move-pairing/shipped.json
.venv/bin/python -m benchmarks.move_pairing_table data/move-pairing/shipped.json --variants baseline --rules raw per_end
```

Other cases: `walks` (the two seminar walks, from `--inputs`, a directory with their manifests and
scans) and `synthetic:all` or `synthetic:<layout>/<walk>` (`synthetic_walks.py`: scripted layouts
seen by ray casting from a camera walk, with occlusion, an uneven pace or a skipped corner, but
without SfM's sparsity; generated once under `--captures` from fixed seeds).
A real pair: `real:<truth.json>` with `--scans-dir`, for a `real_pairs.py` truth file whose changes
have `position` (and `previous_position`) in the first before scan's coordinates and `size` in
metres; classic scans also need `to_metres`. AR pairs are aligned as metric pairs, as the worker
does. Reports are placed with the detector's own forward alignment, and a direction the detector
refuses to align runs with the inverse of the other one (printed as forced). With
`--debugger <variant> <results.json>` the forward run is also written for the 3D debugger (**Other
results**; both scans' points are embedded, so no manifest is needed).

## Verification and move-pairing experiments (9 Dec)

Two experiments on `e4aee50`, run on 8–9 Dec; their harnesses are the `endpoint_*.py` and
`move_pairing*.py` scripts. Both score **detection** (every move counts as an old and a new end,
matched one to one by side and place) apart from **association** (each reported move link correct,
wrong, or both ends found but not linked). Nothing in production changed.

**Verifying every end of a move** (`endpoint_verification.py`). Today's benchmark verifies only
standalone `new` and `missing` reports; a move's ends pass unchecked. Variants: `today`;
`endpoints` (the same camera + floor rule on every end); `relaxed` (4° separation, 2 depth pixels,
a 10% patch); `endpoints-relaxed` (both).

| | today | endpoints | relaxed | endpoints-relaxed |
|---|---:|---:|---:|---:|
| Synthetic, 24 fresh cases: end hits | 41 | 28 | 56 | 49 |
| false alarms | 7 | 0 | 7 | 0 |
| wrong / correct links | 7 / 4 | 0 / 0 | 7 / 4 | 0 / 0 |
| Real desk pair, unchanged (AR, 4 runs): false alarms | 5, 2, 5, 2 | 3, 2, 4, 2 | 6, 4, 7, 5 | 4, 4, 6, 5 |
| ETH meeting room (classic), false alarms forward / reverse | 27 / 20 | 21 / 18 | 36 / 25 | 31 / 23 |
| ETH meeting room: wrong links shown | 5 | 0 | 5 | 0 |

- Without any verification the desk pair shows 28–29 false ends per run.
- On stuz2 (AR) the cabinet's new place is kept with the phone's depth in every variant, and withheld
  with the other scan's splatted points, which give no coherent depth in a 29 m hall.
- The relaxed thresholds add false alarms on two of the three real pairs and no hit on any.
- `endpoints` removes every wrong link, but on the shipped event tent it also withholds the
  correctly linked tables.
- No default was changed. `endpoints` is the candidate to test again once a real pair has a
  correctly linked move, together with showing a move whose ends cannot be verified as `uncertain`.

```sh
.venv/bin/python -m benchmarks.endpoint_walks data/endpoint/generated      # generated walks, once
.venv/bin/python -m benchmarks.endpoint_suite --groups shipped shipped-fresh seminar generated reserved \
  --variants baseline today endpoints relaxed endpoints-relaxed --generated data/endpoint/generated --out data/endpoint/suite
.venv/bin/python -m benchmarks.endpoint_real --truth <truth dir> --scans-dir data/scans --reverse --depth phone --out data/endpoint/real
```

`endpoint_suite.py` reads the seminar walks' saved reports and manifests from
`data/overnight-inputs/` (made by [the two seminar walks](#the-two-seminar-walks)).

**Pairing look-alike moves** (`move_pairing.py`, 48 synthetic case-directions; correct / wrong /
unresolved links):

| | pairing only | per-end verified |
|---|---|---|
| production | 18 / 24 / 39 | 14 / 0 / 26 |
| fragment and ghost steps (`partial_moves`) off | 12 / 4 / 60 | 10 / 0 / 30 |

- The fragment and ghost steps add 6 correct and 20 wrong links; 19 of the wrong ones are on the
  ray-cast layouts (no SfM sparsity there). Per-end verification removes all 20.
- Tried and not kept: a flat-patch gate (no effect on the synthetic and AR pairs, one link on the
  ETH room) and yaw or displacement priors for choosing between partners (more correct but also more
  wrong links on the synthetic walks). Neither gave a correct link on any real pair.

**The ETH meeting room** (two classic video scans, one chair moved by about 1.2 m, one bag added;
truth placed from the photos, not committed):

- The detector never links the chair. Forward, its old place has no `missing` cluster: the before
  model has 15 points there (a glossy black chair), the after model 1,771. Every move link the
  detector reports there is wrong; per-end verification removes them all and keeps 3 of the 6 true
  ends over both directions.
- The classic alignment is 11–24 cm off forward and 35–58 cm off in reverse on three whiteboard
  landmarks, and the two directions disagree in scale by 9%: on this pair alignment, not
  verification, limits the result.
- `candidates.metres` estimates 0.83 m per model unit for this scan; the chair gives about 0.56,
  so metre-based limits (partial moves, size names) are about 50% too large here.

## Synthetic changes in real scans

`synthetic_moves.py` injects known changes into real AR models, so the scene and its noise are real
and the truth is exact. It needs the scans' `room_model.json` files, which are not in the
repository:

```sh
.venv/bin/python -m benchmarks.synthetic_moves --scans-dir data/scans --out data/synthetic-moves \
  [--scenes desk stuz2 hge5 aa159e03 ba9b73b8 office] [--pairs same pair pair_forced] [--seeds 4] [--k 3 4 5] [--switches]
```

- **Pairs.** `same`: the model against an independent copy of itself (85% of the points, 1 cm noise,
  a smooth 4 cm warp, about the desk pair's measured disagreement). `pair`: a real before/after pair
  with the change injected into both. `pair_forced`: the same with a given transform (stuz2, whose
  classic alignment fails).
- **Changes.** Moved (0.2–3 m, random yaw, optional ghost left behind), missing, new. Objects are
  boxes sampled at the scan's own spacing (crate, chair, cabinet) or real segments of the scan.
  Knobs: point noise (2, 5, 10, 25 cm), density, one-sided visibility, thickening,
  `point_errors`/`point_tiers` tags.
- **Scenes.** `office` is an AR scan of a seminar/office room from 8 Dec, in a directory named
  `ar-2026-12-08` under `--scans-dir`.
- **Detector.** As `api/worker.py` runs it (`changes.compare`, in metres), with k (`ERROR_SIGMAS`)
  3, 4, 5; or with `--switches`, at k = 3: `all` (the defaults) and `no floor_plane`, the one
  switch left. Scoring is `real_pairs.score_pair` in positions mode with a 30 cm margin.
- **Removed switches.** The off sides of `CHANGES_POINT_ERRORS` (`off` below), the switches after
  it (`main`, `no <switch>`) and `CHANGES_METRIC_ALIGNMENT` (`classic alignment`) were removed on
  9 Dec 2026, so the script no longer runs them; the tables below are the results that decided it.
- **Output.** `results.json` (every case, truth and reports) and `summary.md`.

**Point errors and k** (8 Dec, 4 seeds, 1,120 cases; `off` no longer runs):

| | off | on k=3 | on k=4 | on k=5 |
|---|---:|---:|---:|---:|
| Injected change found (885 cases) | 65.0% | 65.8% | 62.5% | 57.6% |
| At least one end found | 92.7% | 91.1% | 86.3% | 82.8% |
| No-change false alarms: desk same | 41.0 | 17.8 | 5.8 | 0.5 |
| desk real pair | 73.0 | 56.0 | 36.0 | 24.0 |
| aa159e03 / ba9b73b8 / hge5 same | 47.0 / 27.8 / 13.5 | 32.8 / 27.8 / 13.5 | 10.5 / 6.0 / 10.8 | 2.0 / 0.8 / 1.2 |
| stuz2 forced pair: change found / an end found | 26% / 73% | 27% / 64% | 11% / 31% | 3% / 8% |

k = 3 keeps the hits and cuts false alarms; larger k hides real changes where the pair noise is large
(stuz2's is 21 cm, so k = 5 makes the tolerance about 1 m).

**The switches after `point_errors`** (`--switches` as of 8 Dec, k = 3, with `office`, 4 seeds, 1,260
cases; `main` no longer runs):

| | main | all on |
|---|---:|---:|
| Injected change found (1,020 cases) | 68.5% | 79.4% |
| Moved, reported as moved (571) | 51.7% | 72.3% |
| Moved, 30% ghost left behind (34) | 0% | 61.8% |
| Moved into tier-1 gap fill (32) | 0% | 15.6% (uncertain) |
| Missing / new | 89.3% / 90.7% | 87.5% / 89.3% |
| No-change false alarms: desk same / pair | 17.8 / 56.0 | 16.5 / 45.0 |
| aa159e03 / ba9b73b8 / hge5 / office same | 32.8 / 27.8 / 13.5 / 23.0 | 30.8 / 25.0 / 11.8 / 19.8 |
| stuz2 same / forced pair | 0.0 / 25.0 | 2.5 / 33.0 |
| stuz2 same: change found | 48% | 99% |

Each switch off (1 seed, 315 cases; `all` with one switch off; only `no floor_plane` still runs):

| | main | all | no metric_cells | no floor_plane | no partial_moves | no uncertain_gap_fill |
|---|---:|---:|---:|---:|---:|---:|
| Change found | 69.8% | 78.0% | 73.7% | 80.4% | 74.9% | 78.0% |
| Moved as moved | 52.8% | 70.8% | 63.9% | 72.9% | 63.2% | 70.8% |
| False alarms: desk pair / hge5 / office | 56 / 16 / 37 | 45 / 13 / 31 | 45 / 13 / 31 | 55 / 16 / 36 | 49 / 13 / 31 | 45 / 13 / 31 |
| stuz2 same found / forced pair false alarms | 53% / 25 | 97% / 33 | 62% / 24 | 100% / 33 | 91% / 33 | 97% / 33 |

- **stuz2** is the one scene where false alarms rise: its cell drops from 42 to 25 cm, which finds
  the injected objects in the hall but also more of the forced pair's 21 cm disagreement.
- `floor_plane` costs a few detections for fewer false alarms (on the demo rooms most of the drop);
  it stays a switch until Robin decides. `uncertain_gap_fill` only acts on gap fill.
- **Removed on 9 Dec 2026**, on this evidence: `metric_cells` (stuz2 same found 62% → 97%, at the
  forced pair's false alarms 24 → 33, a trade-off kept), `partial_moves` (moved as moved 63% → 71%),
  `uncertain_gap_fill` (moves into gap fill 0% → 16%), `size_names` (names only).
- **Ghosts of real segments** stay unpaired: the ghost overlaps the scene around it.

## Metric alignment (two AR scans)

`api/worker.py` aligns pairs of AR scans (since 9 Dec 2026 always; before, unless
`CHANGES_METRIC_ALIGNMENT=0`) with `changes.alignment.fit_metric`
([changes](../changes/README.md#how-it-works)); classic pairs, the demo rooms included, keep the
classic alignment and their results.

Real AR pairs: the desk pair aligns as before (yaw −1.22° against −1.48°, same fit: pair noise
2.64 → 2.59 cm); **stuz2**, refused by the classic alignment, aligns at yaw 50.1°, shift
(−9.07, 2.37) m. The brute-force pose (1° and 10 cm grid) is 27 cm away; the found pose matches 47% more wall
points within 10 cm (1,271 + 811 against 827 + 591), so it is the better fit.

Stress set (real scans aligned to themselves cut in half, two real pairs, 24 pairs of different
rooms; desk, aa159e03, ba9b73b8, HG E5, stuz2, office):

| | classic | metric |
|---|---|---|
| Right placement (2 real pairs, 8 halves) | 1 | 7 (the other 3 refused) |
| Wrong placement, known truth | 1 (stuz2 half, 16 m off) | 0 |
| Different rooms aligned (24 pairs) | 0 | 0 |
| ba9b73b8 against the two desk scans (no truth) | both refused | one aligned (217°, looks wrong), one refused |

Alignment only, on `synthetic_moves.py` cases (2 seeds; correct = within 20 cm and 3°): `same`,
6 scenes, 394 of 394 correct either way; desk pair 62 of 62 either way; **stuz2 pair with an injected
change: classic 61 refused and 5 wrong (9.6–12.4 m off), metric 38 correct, 28 refused, 0 wrong**.
Median 1.3 s per alignment classic, 3.4 s metric.

**Together with the switches of !105** (`--k 3`, 2 seeds, 630 cases, every switch on):

| | classic alignment | + metric alignment |
|---|---:|---:|
| Injected change found, all 570 cases | 71.1% | 73.2% |
| Moved reported as moved, all cases | 65.3% | 66.2% |
| Found / moved as moved, the 510 cases both aligned | 79.4% / 72.8% | 79.6% / 73.2% |
| Alignment refused | 59 | 28 |
| stuz2 pair: found / moved as moved (64) | 0% / 0% | 18.8% / 5.6% |
| No-change false alarms: desk same / desk pair | 20.0 / 45.0 | 13.5 / 51.0 |
| aa159e03 / ba9b73b8 / hge5 / office same | 26.0 / 22.5 / 13.0 / 24.0 | 26.5 / 27.5 / 12.5 / 25.0 |

Real pairs as the worker runs them: desk 46 reports classic, 52 metric (same fit); stuz2 refused
classic, 28 reports metric (12 missing, 16 new), but the cabinet is not among them: it is barely in
the models. Scans without walls stay a weak point.

## Real pairs

`real_pairs.py` scores both detectors (`changes`, `twin`) on real before/after pairs against truth
written from paper notes (template: [real_truth/example.json](real_truth/example.json); the
docstring has every field):

```sh
.venv/bin/python -m benchmarks.real_pairs --truth benchmarks/real_truth --scans-dir data/scans \
  [--detectors changes twin] [--out data/real-pairs-benchmark]
```

Each room has two befores (nothing changed: the false alarms) and an after. Positions, if marked in
the viewer later, score by place (`--margin`, 30 cm); otherwise counts by kind.

### Filming real rooms

Per room: three recordings, one paper sheet, about 10–15 minutes.

- **Bring** a charged phone and a power bank; Android with Chrome and Google Play Services for AR for
  the **AR** mode (model in metres; an iPhone falls back to **Live**: no metres, lengths estimated);
  paper and pen; a tape measure, or the floor tile size.
- **Privacy:** empty rooms only, no people in any frame; nothing personal on screens, whiteboards or
  noticeboards. Anyone who has a scan's id (its address) can open and download it; only listing
  every scan needs the admin token. Film nothing you would not publish.
- **Per room:**
  1. Sheet: room name (e.g. `HG E21`), date, phone, mode, tile size; sketch walls, door, windows, rows
     of tables and where you start.
  2. Count what is there: chairs, tables, monitors, bins, plants, bags, ...
  3. Record **before 1**: walk the whole room slowly along one path you can repeat (e.g. from the
     door, clockwise along the walls, phone facing into the room). Save it to My scans.
  4. Note which scan it is: rename it on its page (e.g. `HG E21 – before 1`) and write down the id
     from the address (`.../scans/<id>`) and the time.
  5. Record **before 2**: change nothing, same path. This pair shows the false alarms.
  6. Make 2–3 changes; for each, write *before filming*: moved / turned / removed / added, which
     object ("window row, 3rd chair from the front"); for a move, from where to where as an arrow
     on the sketch and how far (tiles × tile size, or tape, centre to centre); for a turn, how far.
  7. Record **after**, same path. For important rooms also the same walk as a plain camera video.
  8. Put the room back.
- **Good changes:** a chair moved about 1.5 m across open floor (not into a row of identical chairs);
  a chair turned 90° in place; a bin taken out of the room; a backpack or box added on open floor.
  Keep changed objects at least 1 m apart and visible from your path, one change per object. The
  object detector knows chair, table, sofa, monitor, laptop, plant, bag (backpack), suitcase, bottle,
  book; a bin or a box can only be found as an unnamed object.
- **Avoid:** people walking through, mirrors and glass walls, very dark rooms, fast turns, a door or
  blinds open in one recording and closed in another.

## Object labels

`objects.py` scores the labels in each scan's cached twin scene (`<scan>/twin/v1/scene.json`); it
only reads the scans. A scene built by older twin code is still scored and listed under
`stale_scenes`; opening the scan's **Objects** tab (or `twin.pipeline.ensure_scene(<scan dir>)`)
builds a missing or stale one.

```sh
.venv/bin/python -m benchmarks.objects
.venv/bin/python -m benchmarks.objects --scans-dir data/scans --out data/object-benchmark
```

Labels are compared in the classes of `object_vocabulary.json` (the objects we want to name in a
university room); `twin_labels` maps twin labels that mean the same thing. Other twin labels stay as
they are and are always wrong; "object" means unnamed.

- **Demo rooms:** the truth is every piece of furniture in the before and after layouts of
  `reconstruction/demo_rooms.py` (one box per table, chair, sofa, plant, bookcase, cabinet, lectern,
  desk row, seat row and bar; a stack of crates is one object; no wall decor), mapped by
  `demo_types`. Each scan's cameras are fitted to the known walk, which places its objects in room
  metres. Matching is one to one (Hungarian): 3D IoU at least 0.1 (`--min-iou`) or the centre within
  20 cm of the truth box (`--margin`); labels are not used for matching. Per room and in total:
  found (right, wrong or unnamed), missed (or merged into a larger object), extra (fragment or
  nothing), name precision and recall, the confusion table and the mean confidence of right, wrong
  and extra names.
- **Real rooms:** one file per scan in `object_truth/`, the objects counted on paper:
  `{"scan": "<scan id>", "room": "HG E21", "objects": {"chair": 24, "desk": 12, "whiteboard": 2}}`.
  Class names must be in `object_vocabulary.json`; count everything you can see; files named
  `example*.json` are skipped. Per class, hits are the smaller of count and labelled objects; count
  recall is hits / counted objects, count precision hits / scene objects with a vocabulary label.
  Counts do not show where an object is, so two errors in one class can cancel out.
