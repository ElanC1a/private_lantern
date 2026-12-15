# Change detection

Compares two room models and returns what **moved**, what is **missing** and what is **new**, in the
before scan's coordinates. Owner: Robin. Pure numpy/scipy on point clouds: nothing here looks at
images. The API runs it for every comparison (`api/worker.py`); the Changes tab shows the result.
The object-by-object comparison of the Objects tab is the [twin](../twin/README.md).

## How it works

`compare(before, after, *, after_to_before=None, options=CompareOptions(), metric=False, named=...)`
in `__init__.py`:

1. **Align** (`alignment.py`), unless the caller passes the transform (the worker aligns first and
   passes it, so a pair is aligned once):
   - **Classic pairs** (any pair with a Live or Upload scan): yaw, scale and shift by point-to-plane
     ICP in both directions (normals from the 12 nearest samples), coarse to fine: 5 rounds from each
     of 16 yaw seeds, then the 3 most promising to convergence (30 rounds). Up to 3,000 samples per
     scan; distances are fractions of the before scan's radius. Accepted only if at least 60% of the
     points land within 7.5% of the radius, and refused when two different placements fit equally
     well. On the four demo pairs 0.8 s instead of 6–8 s with point-to-point ICP, at the same or
     better accuracy.
   - **Metric pairs** (both AR, `metric=True`, `fit_metric`): scale 1, every yaw in 2° steps with its
     best shift from cross-correlating the two floor plans (15 cm cells), ICP on yaw and shift from
     the 16 best yaws on the best 80% of matches; scores in metres from wall and furniture points
     (30 cm above the floor to 20 cm below the top), a match within 3 × the pair noise (10–30 cm)
     with normals within 25°; accepted only if it beats the best different placement (0.5 m apart)
     by 1.5, matches at least 11% of those points and puts both floors within 15 cm.
   - Only core points (tier 0) take part.
   - `AlignmentError` ("Not enough shared structure to align the scans.", "Multiple placements fit
     the scans equally well.") becomes a failed comparison with `alignment_failed`.
2. **Find unmatched points** (`candidates.py`): a point is unmatched when the other scan has no point
   within the tolerance: max(cell, 1.5 × the local point spacing), and also beyond 3 × the combined
   standard error of the two points (each at least the pair's noise / √2; gap fill's own errors count
   twice). Models without point errors use the pair's noise. The cell is 3% of the room's radius;
   for metric pairs, max(2 × point spacing, 4 × pair noise) within 3–25 cm, never coarser than 3% of
   the radius (stuz2 42 → 25 cm; the desk room and HG E5 unchanged). The **pair noise** is 1.4826 × the median point-to-plane distance between
   the aligned scans (the smaller of the two directions).
3. **Leave out the floor** (`planes.py`, `floor_plane`): unmatched points within a cell (at most
   10 cm) of the floor under them, or below it. The floor is local: per 50 cm column, the 10%
   height quantile of both scans, the lowest column within one column around a point.
4. **Cluster** connected unmatched points on a grid of the cell; clusters under 10 points are
   dropped.
5. **Keep only the shared area** (`coverage.py`): a cluster stays only if at least half of it lies on
   the floor plan both scans covered (each footprint closed by 2 cells, narrow strips only one scan
   reached count as shared, plus a 1-cell margin). Gap fill counts as seen with less weight.
6. **Pair moves** (`matching.py`): a missing and a new cluster become `moved` only when each has
   exactly one plausible counterpart: spreads within 20% (turn-invariant footprint and vertical
   spread), and at some turn about the vertical (24 steps of 15°) at least 80% of points both ways
   within 0.35 of the smaller cluster's size. Clusters left over are paired
   once more as a fragment of the other, or with a "faded" place where the after scan kept a thin
   ghost, if unique, at most 2 m and the object not too small (RMS radius ≥ 25 cm).
7. **Describe** (`__init__.describe`): `uncertain` when a change is made mostly of gap fill
   (reported, not dropped), and a `label` (`names.py`): the twin's class where the twin
   named an object there, else "Small item" (under 35 cm), "Chair-sized object" or "Large object"
   (over 1.2 m), by the larger end of a move.

Classic models have no scale: lengths in metres (partial moves, size names) use the scan's height
as 2.6 m (`candidates.metres`; within 40% on the demo rooms).

## Interface

```python
from changes import compare, align, CompareOptions
from changes.alignment import AlignmentError

transform = align(before, after, metric=both_ar)                      # Alignment(scale, rotation, translation)
changes = compare(before, after, after_to_before=transform, options=options, metric=both_ar)
# [Change(kind="moved"|"missing"|"new", position, previous_position, label, uncertain), ...]
```

`Change` is in `backend/models.py` (shared types; a change there needs every backend owner's
review). `Alignment.apply(points)` maps after points into the before scan:
`p_before = scale * rotation @ p_after + translation`.

### Options and switches

`CompareOptions` (`options.py`) has one switch: `floor_plane` (`CHANGES_FLOOR_PLANE`, read in
`api/config.py`, on unless `0`, `false`, `no` or `off`), unmatched points on or below the floor are
no change. Off gives that part exactly as before it: it finds more changes but also raises more
false alarms, and it stays a switch until Robin decides.

The other switches were removed on 9 Dec 2026. What they turned on, by default, is now the only
behaviour; the numbers that decided it (`benchmarks/synthetic_moves.py`):

| Former option (variable) | Always on now | Evidence |
|---|---|---|
| `point_errors` (`CHANGES_POINT_ERRORS`) | `RoomModel.point_errors` and `point_tiers` (AR scans): core-only alignment, per-point tolerance (`ERROR_SIGMAS = 3`), gap fill weighs less in the shared area | false alarms on the unchanged desk copy 41.0 → 17.8 |
| `metric_alignment` (`CHANGES_METRIC_ALIGNMENT`) | two AR scans aligned in metres (`fit_metric`) | 0 wrong alignments (was 5); refused 59 → 28 |
| `metric_cells` (`CHANGES_METRIC_CELLS`) | AR pairs: the cell from point spacing and pair noise | stuz2 hall: injected changes found 62% → 97%, but its forced pair gets more false alarms (24 → 33) |
| `partial_moves` (`CHANGES_PARTIAL_MOVES`) | fragments and ghosts paired into moves | moves reported as moves 63% → 71% |
| `uncertain_gap_fill` (`CHANGES_UNCERTAIN_GAP_FILL`) | clusters made mostly of gap fill reported with `uncertain` instead of dropped; gap fill's errors counted `GAP_ERROR_SCALE = 2` times | moves into gap fill found 0% → 16% |
| `size_names` (`CHANGES_SIZE_NAMES`) | `Change.label` from the twin or the size | names only |

Why these defaults: design decisions 16–19.

## Tests

```bash
cd backend
pip install -r requirements.txt -r changes/requirements.txt
python -m pytest changes/tests -v
```

`test_alignment.py`, `test_candidates.py`, `test_coverage.py`, `test_matching.py`: the steps on small
synthetic rooms. `test_object_poses.py`: objects turned, moved and turned, fallen over, upside down,
swapped with an identical one, several changes at once; strict `xfail`s mark what the matcher does
not handle (fallen or upside-down objects as one move, a tipped object paired with its only
candidate: matching only tries turns about the vertical). `test_point_errors.py`,
`test_metric_alignment.py` (both paths give the same transform where the old one was right),
`test_rules.py` (metric cells, the floor band and its switch, partial moves, uncertain gap fill,
names; scenes in `scenes.py`). The benchmarks and the shipped demo check
are in [benchmarks](../benchmarks/README.md).

## Where it stands (8–9 Dec)

- **Demo rooms** (classic pairs, `benchmarks.alignment` at 100 iterations; strict hits / false
  alarms, `e4aee50`, the same on `8dc4b07`, 9 Dec): seminar 1 / 3, lecture hall 2 / 3, lounge 0 / 0,
  event tent 3 / 4.
- **Synthetic changes injected into real AR scans** (`benchmarks/synthetic_moves.py`, every rule
  on, k = 3): change found 79.4%, moves reported as moved 72.3% (51.7% without the rules of !105);
  with metric alignment 73.2% of all injected cases found, 28 of 570 refused.
- **Real pairs:** desk 45–52 reports, of which some are real (bottles and headphones moved); stuz2
  aligns (yaw 50.1°) with 28 reports but misses the moved cabinet, which is barely in the models.

Numbers and how to reproduce them: [benchmarks](../benchmarks/README.md).

## Findings of 8 Dec and what was done

From the first real AR scans (desk, stuz2, HG E5), the point errors (!93) and synthetic changes in
real scans (!99). Numbered as code comments cite them.

| # | Finding | Status |
|---|---|---|
| 1 | Classic tolerances scale with the room, not the noise: 1.37 m in stuz2, where a wrong placement outscores the right one | fixed for AR pairs (A1) |
| 2 | None of the 16 yaw seeds reaches stuz2's right yaw | fixed for AR pairs (A2) |
| 3 | The 0.60 overlap threshold sits at a wrong placement's score | fixed for AR pairs (A3) |
| 4 | Fixing scale to 1 alone makes it worse | scale 1 only with A1–A3 |
| 5 | stuz2 shares only one wall: refusing can be right | the margin and minimum score decide |
| 6 | Alignment uses only core points (since !93) | - |
| 7 | The cell (3% of the radius) is 42 cm in stuz2; a cabinet against a wall merges with it | C1: metric cells; separating objects from walls still open |
| 8 | Pair noise 2–3 cm typical, 8.5 cm p90 (desk); unchanged surfaces in parallel bands | per-point tolerance, k = 3 (!93) |
| 9 | Short moves suffer: 0.2 m found 54% off, 43% at k = 3 | open |
| 10 | Some desk "false alarms" are real | - |
| 11 | Fragments of different shape are never paired (stuz2 cabinet: 21 + 16 points) | M1: partial moves |
| 12 | A 30% ghost at the old place blocks every move | M1: 0% → 61.8% moved |
| 13 | Moves into gap fill vanish (gap-fill clusters dropped) | M2: reported as uncertain (0 → 5 of 32) |
| 14 | Moves over ~2 m between look-alike boxes come out as gone + new, on purpose | - |
| 15 | Every change is called "Object" | P1: size names, twin labels |
| 16 | Shipped demo comparisons went stale (28 changes in the unchanged lounge until !89) | P2: `benchmarks/demo_comparisons.py` and its test |
| 17 | (reconstruction) the stuz2 cabinet is barely in the models: 21 of ~1040 candidate points kept | open, upstream |
| 18 | (reconstruction) glossy floors mirror the room below the floor | floor band (C1); reflections stay (decision 11) |
| 19 | (reconstruction) gap-fill tiers add points with large errors | handled by point errors and M2 |

Fixes: **A1** metric scores and fit for AR pairs, **A2** full yaw search, **A3** acceptance margin
(!107); **C1** metric cells and the floor band, **M1** partial moves, **M2** uncertain gap fill,
**P1** size names (!105); **P2** demo check (!107). Tried and dropped on the way: walls as planes
(cost demo hits: tables near the tent's wall lost their back half), one floor height for the room
(picks a row of desks in HG E5), cells finer than 3% of the radius in small rooms (split crates,
more false alarms), partial pairs without the size, flatness and uniqueness rules (paired new
objects with the floor they hide).

## Known limits

- False alarms on real pairs are still many (desk pair 45–52): two reconstructions of the same
  surface differ by 5–10 cm in patches.
- Scans without walls (the desk scans reach 1.6 m high) align poorly; metric alignment then refuses
  or, rarely, accepts a wrong yaw.
- Moves of more than 2 m between look-alike objects and objects that fell over or turned upside
  down are reported as missing + new. Objects lower than ~0.45 m could disappear into a sparse
  floor in the tests of 28 Nov (not measured again since the floor band).
- Coverage is judged on the floor plan only: an area both scans reached but one saw only partly
  (furniture hiding what is behind it) can read as a change.
- Ghosts of real segments stay unpaired (the ghost overlaps the scene around it).

## Open questions and ideas

Robin's to take, change or drop. From the earlier TODO list, the idea files and the verification
experiment; what has been done since is left out.

- **One alignment per pair.** The twin registers each pair again (`twin/registration.py`:
  gravity-aligned floor-plan search, then point-to-plane ICP, 0.1–1.4 cm on the demo pairs). Decide
  which registration both use, and whether the twin feeds the Changes tab.
- **Gone vs not filmed vs hidden.** The cameras (`cameras.json`) and the AR depth tell whether the
  other scan looked at a spot and saw empty space, something in front, or nothing at all.
  `twin/compare.py` (`_visibility_evidence`) does this for objects; the camera verification in
  `benchmarks/verify_changes.py` for clusters (strict false alarms 18 → 3 on the saved inward seminar
  walk). Moving it into the comparison is open.
- **Verification ideas** (Robin, seminar walks). Tried on 8–9 Dec with the endpoint and
  move-pairing harnesses ([benchmarks](../benchmarks/README.md#verification-and-move-pairing-experiments-9-dec)):
  - Looser camera thresholds (4° separation, two depth pixels, a 10% patch) recover the inward crate
    but add false alarms on two of the three real pairs and no hit on any: not adopted.
  - Verifying both ends of a move removes every wrong link on synthetic and real pairs, but also the
    event tent's correct table moves. Open: show a linked move whose ends cannot be verified as
    `uncertain` instead of withholding it.
  - Choosing between look-alike partners (yaw or displacement priors, a flat-patch gate): no correct
    link on any real pair; not adopted. On the real pairs the moved object's other end has no
    candidate at all (the ETH chair: 15 points in the before model).
  - Still open: partially supported floor patches (inward #14, 53/124 points) and a low box beside
    a stair riser, which no walk saw well enough to test.
- **Seminar walks** (`benchmarks/README.md`): compare the inward-looking walk with the original;
  trace the missed window-side chair move (prediction #3 missing, #6 new inside its old and new
  bounds); isolate coverage (film an object on only one walk) and occlusion (hide a floor patch under
  a new crate: expect one new crate and no missing floor).
- **Room structure** (Vincent, 4 Dec; a first layout step was reverted on thin real scans): with
  floor, ceiling and walls labelled, align on the walls first, look for changes only among the
  rest, and describe objects (footprint, height, colour) when pairing moves. The floor part is now
  the floor band; walls as planes cost demo hits.
- **Loading:** each comparison parses two `room_model.json` files through pydantic; `points.ply`
  holds the same points in binary.
