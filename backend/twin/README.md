# Digital twin: the room object by object, and what changed between two scans

Input: what a processed scan already has (points.ply, cameras.json + photos/,
model_info.json and phone depth for AR scans). Output: a scene per scan (objects with class,
box, confidence, observations) and a comparison of two scans (registration + one change per
object). Part of change detection (Robin's area). Served by `api/twin.py`, shown in the viewer's
**Objects** tab; the point comparison ([changes](../changes/README.md)) names its changes after the
twin's objects where a scan's scene is already built.

**Interface.** `POST /api/twin/scans/{id}/scene` builds a scan's scene in the background (202);
`GET .../scene` returns it (`lantern.twin.scene/1`, 404 `scene_not_ready` until built);
`GET .../points` the object points (binary: uint32 N, float32 N×3, uint8 N×3 colours, int16 N object
index); `POST /api/twin/comparisons`, `GET /api/twin/comparisons/{id}` the object comparison
(`lantern.twin.comparison/1`). Scenes are cached under `<scan>/twin/v1/` and rebuilt when stale; the
reconstruction's files are only read. Configuration: `TWIN_ENABLED` (on unless `0`; off, every
`/api/twin` route answers 404 `twin_disabled`), `TWIN_PERCEPTION` (`rfdetr-seg-nano` or `none`),
`TWIN_DEVICE` (`auto`, `cpu` or `cuda`), `MODELS_DIR` (where the ONNX model is kept, `data/models`;
downloaded once and checked by its SHA-256).

| Module | What |
|--------|------|
| `scan.py` | reconstruction adapter: reads a scan directory, never writes into it |
| `structure.py` | floor, ceiling, walls (any angle); units: metres (AR) or estimated from the phone's height (classic, ±15%) |
| `geometry.py` | cameras, projection, per-photo depth buffers for occlusion |
| `perception.py` | 2D providers behind one interface: `none` (geometry only), `rfdetr-seg-nano` (COCO classes, onnxruntime, CPU or CUDA) |
| `fusion.py` | frame selection, masks lifted to 3D only where a point is visible, votes per object |
| `instances.py` | connected objects, oriented boxes, colour descriptors |
| `pipeline.py` | `build_scene`: stages with timings and peak memory, cached under `<scan>/twin/v1/` |
| `registration.py` | gravity-aware: floor-plan FFT over yaw (and scale), then point-to-plane ICP; fitness, RMSE, margin, status |
| `compare.py` | persistence, Hungarian matching, object ICP for motion, visibility evidence for unmatched objects |
| `schema.py` | versioned contracts (`lantern.twin.scene/1`, `lantern.twin.comparison/1`) |

Statuses: unchanged, moved, rotated, added, removed, possibly_occluded, not_observed, uncertain
(`modified` is in the schema but not produced).
A removal or addition is only claimed when the other scan's photos saw free space where the object
is, and the detector does not still find it there; a failed registration claims no movement.

```sh
python -m pytest twin/tests api/tests/test_twin_api.py   # synthetic rooms with known objects
```

## Decisions

- **2D perception on the CPU**: RF-DETR-Seg Nano (Apache-2.0, ONNX, ~0.2 s a photo, 24 photos a
  scan). Open-vocabulary detection (Grounding DINO tiny ONNX, Apache-2.0) and SAM 2.1 masks fit the
  same provider interface but are not added: unmeasured on CPU, and not needed for a first version.
  YOLO/YOLOE (AGPL), YOLO-World (GPL), EdgeSAM (non-commercial) were ruled out by licence.
- **No learned 3D instance segmentation**: Mask3D, Open3DIS, OpenMask3D, Pointcept all need CUDA
  and torch-1.x sparse-conv stacks (or carry NC / no licence) and expect dense RGB-D; masks are
  lifted into 3D instead.
- **No Open3D**: both scans are upright, so registration is yaw + shift (+ scale), solved by an
  exhaustive floor-plan correlation; numpy/scipy suffice (open3d-cpu would add ~100 MB plus web deps).
- **Names only when sure**: an object gets a class name only at a label score of at least 0.6
  (votes over the photos that saw it), else it stays "object"; on the demo rooms the share of right
  names went from 0.33 to 0.65, keeping 11 of 16 right ones (`fusion.py`).
- **GPU**: the same ONNX models run on CUDA when onnxruntime-gpu is installed (`TWIN_DEVICE`); no
  separate GPU pipeline.

## Measured (local demo rooms, `reconstruction/demo_rooms.py`, against their scripted truth)

- Registration: within 1.4 cm and 0.05° on all four pairs (both recordings on one path).
- Changes found: the new crate, the new crate stack, the moved back table (as moved), the front
  table (gone + new), the lectern's old place, both moved chairs' new places; nothing in the
  unchanged lounge. Missed: the lectern's new place, the missing chair, the missing crate stack.
  Extra: 4 "new" and 1 "gone" objects from fused-surface artefacts.
- ~15–40 s per comparison on the CPU, most of it building the two scenes (cached afterwards).

## Known limits

- Lengths of classic scans are estimates (the phone's height): 10–20% short on the demo rooms.
- Moves between objects the detector names differently, or across more than ~2 m between
  look-alike boxes, come out as gone + new rather than moved (deliberately: no wrong pairings).
- Touching objects of one class (two chairs side by side) stay one object.
- Unlabelled objects skip the detector cross-check, so a surface hole can read as "gone".
