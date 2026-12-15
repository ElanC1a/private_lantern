"""Build a scan's scene: structure, objects with labels, coverage. Cached, timed, never destructive.

    scene = build_scene(scan_dir)            # or python -m twin scene data/scans/<id>

Artifacts, under <scan>/twin/v1/ (the reconstruction's own files are only read):

    scene.json                 Scene (schema.py)
    points.npz                 the object candidate points (xyz, rgb) and each one's object index (-1: none)
    detections-<provider>.npz  the detector's masks per photo, reused while the scan's inputs and
                               the provider are unchanged (the detector is the slow stage on a CPU)
"""

import json
import logging
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from . import fusion
from .geometry import room_frame
from .instances import VOXEL_M, colour_descriptor, oriented_box, voxel_thin
from .perception import Detection, Perception, get_perception
from .scan import ScanInput, load_scan
from .schema import Coverage, Observation, Scene, SceneObject, StageInfo
from .structure import estimate_normals, estimate_units, find_structure

log = logging.getLogger(__name__)

VERSION_DIR = "twin/v1"
BUILDER = "1.3"
"""Bump when a change to the code changes the scene it builds."""
MAX_FRAMES = {"cpu": 24, "cuda": 80}
COVERAGE_CELL_M = 0.10
REGISTRATION_VOXEL_M = 0.05


def twin_dir(scan_root: Path) -> Path:
    return Path(scan_root) / VERSION_DIR


def load_scene(scan_root: Path) -> Scene | None:
    path = twin_dir(scan_root) / "scene.json"
    return Scene.model_validate_json(path.read_text()) if path.is_file() else None


def scene_is_current(scan_root: Path, perception: Perception) -> bool:
    """A scene exists, was built by this code with this provider, from the scan's current files."""
    from .scan import load_scan as _load

    scene = load_scene(scan_root)
    if scene is None or scene.builder != f"{BUILDER}+{perception.name}":
        return False
    return scene.input_fingerprint == _load(scan_root).fingerprint


def ensure_scene(scan_root: Path, perception: Perception | None = None, scan_id: str | None = None) -> Scene:
    perception = perception or get_perception()
    if scene_is_current(scan_root, perception):
        return load_scene(scan_root)
    return build_scene(scan_root, perception, scan_id)


def load_points(scan_root: Path) -> dict[str, np.ndarray]:
    with np.load(twin_dir(scan_root) / "points.npz") as data:
        return {k: data[k] for k in data.files}


class Stages:
    def __init__(self):
        self.done: list[StageInfo] = []

    @contextmanager
    def stage(self, name: str, **detail):
        start = time.perf_counter()
        info = StageInfo(name=name, seconds=0.0, detail=detail)
        yield info.detail
        info.seconds = round(time.perf_counter() - start, 3)
        info.peak_rss_mb = peak_rss_mb()
        self.done.append(info)
        log.info("%s: %.2f s %s", name, info.seconds, info.detail)


def peak_rss_mb() -> float | None:
    """The process's peak resident memory so far (Linux), in MB."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    return None


def build_scene(scan_root: Path, perception: Perception | None = None, scan_id: str | None = None, max_frames: int | None = None) -> Scene:
    stages = Stages()
    perception = perception or get_perception()
    with stages.stage("load") as d:
        scan = load_scan(scan_root, scan_id)
        points, points_rgb = scan.xyz, scan.rgb
        d.update(points=len(points), photos=len(scan.views), pipeline=scan.pipeline)

    with stages.stage("structure") as d:
        floor_guess, _ = room_frame(points)
        units = estimate_units(scan.metric, np.array([v.camera.centre[1] for v in scan.views]), floor_guess)
        metre = 1.0 / units.to_metres
        normals = estimate_normals(points)
        found = find_structure(points, normals, metre)
        candidates, candidate_rgb, _ = voxel_thin(points[~found.is_structure], points_rgb[~found.is_structure], VOXEL_M * metre)
        d.update(units=units.kind, walls=sum(p.kind == "wall" for p in found.structure.planes), candidates=len(candidates))

    with stages.stage("visibility") as d:
        buffers = fusion.view_buffers(scan, metre)
        visibility = fusion.compute_visibility(scan, candidates, buffers, metre)
        voxel_ids = np.unique(np.floor(candidates / (0.15 * metre)).astype(np.int64), axis=0, return_inverse=True)[1].ravel()
        limit = max_frames or MAX_FRAMES["cuda" if _uses_gpu(perception) else "cpu"]
        frames = fusion.select_frames(scan, visibility, limit, voxel_ids) if len(candidates) else []
        d.update(frames=len(frames))

    with stages.stage("perception", provider=perception.name) as d:
        detections = _cached_detections(scan, perception, frames)
        d.update(detections=sum(len(v) for v in detections.values()))

    with stages.stage("fusion") as d:
        names = [v.name for v in scan.views]
        segments = [s for f in frames for s in fusion.segments_from_detections(f, detections.get(f, []), visibility.seen[f], visibility.pixels[f])]
        instances = fusion.fuse(candidates, visibility, segments, frames, metre, names, found.structure)
        d.update(segments=len(segments), labelled=sum(i.label != "object" for i in instances), unlabelled=sum(i.label == "object" for i in instances))

    with stages.stage("objects") as d:
        owner = np.full(len(candidates), -1, np.int32)
        objects = []
        for k, instance in enumerate(sorted(instances, key=lambda i: -len(i.points))):
            owner[instance.points] = k
            objects.append(_scene_object(k, instance, candidates, candidate_rgb))
        coverage = _coverage(points, metre)
        d.update(objects=len(objects))

    scene = Scene(scan_id=scan.scan_id, pipeline=scan.pipeline, units=units, perception=perception.name,
                  structure=found.structure, objects=objects, coverage=coverage, stages=stages.done,
                  notes=scan.notes, input_fingerprint=scan.fingerprint, builder=f"{BUILDER}+{perception.name}")
    out = twin_dir(scan.root)
    out.mkdir(parents=True, exist_ok=True)
    # Thinned room for registration: every point with its normal and whether it is structure.
    reg_xyz, _, reg_index = voxel_thin(points, points_rgb, REGISTRATION_VOXEL_M * metre)
    reg_first = np.unique(reg_index, return_index=True)[1]
    np.savez_compressed(out / "points.npz", xyz=candidates.astype(np.float32), rgb=candidate_rgb, owner=owner,
                        reg_xyz=reg_xyz.astype(np.float32), reg_structure=found.is_structure[reg_first],
                        reg_normals=normals[reg_first].astype(np.float32))
    (out / "scene.json").write_text(scene.model_dump_json(by_alias=True, indent=1))
    return scene


def _scene_object(k: int, instance: fusion.FusedInstance, points: np.ndarray, colours: np.ndarray) -> SceneObject:
    own = points[instance.points]
    box = oriented_box(own)
    colour, histogram = colour_descriptor(colours[instance.points])
    return SceneObject(
        id=f"o{k}", label=instance.label, label_scores=dict(list(instance.label_scores.items())[:5]),
        confidence=instance.confidence, centre=tuple(map(float, box.centre)), yaw=box.yaw, size=tuple(map(float, box.size)),
        observed_bounds=(tuple(map(float, box.low)), tuple(map(float, box.high))), num_points=len(own), point_ids=str(k),
        colour=tuple(map(float, colour)), colour_histogram=[round(float(v), 4) for v in histogram],
        observations=[Observation(**o) for o in instance.observations], views=instance.views,
    )


def _coverage(points: np.ndarray, metre: float) -> Coverage:
    from scipy import ndimage

    cell = COVERAGE_CELL_M * metre
    plan = points[:, [0, 2]]
    origin = plan.min(axis=0) - cell
    index = np.floor((plan - origin) / cell).astype(int)
    grid = np.zeros(tuple(index.max(axis=0) + 2), bool)
    grid[index[:, 0], index[:, 1]] = True
    grid = ndimage.binary_closing(grid, iterations=2)
    return Coverage(origin=(float(origin[0]), float(origin[1])), cell=float(cell), shape=grid.shape, seen=encode_mask(grid))


def encode_mask(mask: np.ndarray) -> str:
    """Run lengths of a flattened bool grid, starting with a run of False: "3,5,2" = FFF TTTTT FF."""
    flat = mask.ravel().astype(np.int8)
    changes = np.flatnonzero(np.diff(np.concatenate(([0], flat, [1 - flat[-1] if len(flat) else 0]))))
    return ",".join(map(str, np.diff(np.concatenate(([0], changes)))[: len(changes)]))


def decode_mask(text: str, shape: tuple[int, int]) -> np.ndarray:
    runs = [int(r) for r in text.split(",") if r]
    values = np.concatenate([np.full(r, i % 2 == 1) for i, r in enumerate(runs)]) if runs else np.zeros(0, bool)
    out = np.zeros(int(np.prod(shape)), bool)
    out[: min(len(values), out.size)] = values[: out.size]
    return out.reshape(shape)


def _cached_detections(scan: ScanInput, perception: Perception, frames: list[int]) -> dict[int, list[Detection]]:
    path = twin_dir(scan.root) / f"detections-{perception.name}.npz"
    key = f"{scan.fingerprint}:{perception.name}:{perception.version}"
    cached: dict[str, list[Detection]] = {}
    if path.is_file():
        with np.load(path, allow_pickle=False) as data:
            if str(data["key"]) == key:
                meta = json.loads(str(data["meta"]))
                for name, items in meta.items():
                    cached[name] = [Detection(i["label"], i["score"], np.unpackbits(data[i["mask"]])[: i["h"] * i["w"]].reshape(i["h"], i["w"]).astype(bool), tuple(i["box"])) for i in items]
    names = [scan.views[f].name for f in frames]
    missing = [f for f, name in zip(frames, names) if name not in cached]
    if missing:
        for f, found in fusion.run_detector(perception, scan, missing).items():
            cached[scan.views[f].name] = found
        arrays, meta = {}, {}
        for name, items in cached.items():
            meta[name] = []
            for i, d in enumerate(items):
                ref = f"m_{len(arrays)}"
                arrays[ref] = np.packbits(d.mask.ravel())
                meta[name].append({"label": d.label, "score": float(d.score), "box": [float(v) for v in d.box], "h": d.mask.shape[0], "w": d.mask.shape[1], "mask": ref})
        twin_dir(scan.root).mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, key=np.array(key), meta=np.array(json.dumps(meta)), **arrays)
    return {f: cached.get(scan.views[f].name, []) for f in frames}


def _uses_gpu(perception: Perception) -> bool:
    session = getattr(perception, "_sessions", {})
    return any("CUDAExecutionProvider" in s.get_providers()[:1] for s in session.values())


def registration_input(scan_root: Path, scene: Scene):
    from .registration import RegistrationInput

    data = load_points(scan_root)
    return RegistrationInput(points=data["reg_xyz"].astype(float), structure=data["reg_structure"].astype(bool),
                             normals=data["reg_normals"].astype(float), floor=scene.structure.floor,
                             metre=1.0 / scene.units.to_metres, metric=scene.units.kind == "metres")
