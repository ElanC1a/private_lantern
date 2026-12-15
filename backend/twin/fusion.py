"""Multi-view 2D → 3D fusion: object masks from photos become labelled 3D instances.

1. Visibility: every photo gets a depth buffer (geometry.py); a candidate point counts as seen by
   a photo only where nothing is in front of it.
2. Frame selection: greedily the photos that see the most not-yet-seen candidate points, sharp
   ones first (at most `max_frames`: the detector is the expensive part on a CPU).
3. Segments: per photo and detection, the candidate points that are seen and fall inside the mask
   (eroded by a few pixels, so the mask's edge does not bleed onto the wall behind).
4. Instances: geometry (instances.py) splits the candidate points into connected parts. Each
   segment lying mostly on one part votes for it; a part gets the class with the most votes, is
   split only between different classes claiming different places of it, and stays an
   unlabelled "object" when no segment lies on it: nothing observed is dropped for lack of a
   detection, and no detector is needed at all (provider "none").

Class scores are fused per instance: each photo that saw the object votes with its detection's
score for that class, and photos that saw it without detecting it vote for nothing. So an object
detected as a chair in 3 of 6 photos at 0.8 gets 0.4, not 0.8. Below MIN_LABEL_SCORE the object
stays "object": a weak name is more often wrong than right.
"""

from dataclasses import dataclass, field

import cv2
import numpy as np
from scipy.spatial import cKDTree

from .geometry import Camera, depth_buffer, phone_depth_buffer, visible
from .instances import MIN_POINTS, geometric_instances
from .perception import Detection, Perception
from .scan import ScanInput

MASK_ERODE_PX = 2
MIN_SEGMENT_POINTS = 12
VISIBILITY_TOLERANCE_M = 0.06
MIN_LABEL_SCORE = 0.6
"""Below this fused score an object keeps no class ("object"; its label_scores still hold the guess).
On the demo rooms (benchmarks/objects.py) correct labels averaged 0.57 and wrong ones 0.29;
at 0.6 the share of right names went from 0.33 to 0.65, keeping 11 of 16 right ones."""


@dataclass
class Visibility:
    """Per photo, which candidate points it sees and where."""

    cameras: list[Camera]
    buffers: list[tuple[Camera, np.ndarray]]
    seen: list[np.ndarray] = field(default_factory=list)
    pixels: list[np.ndarray] = field(default_factory=list)


def view_buffers(scan: ScanInput, metre: float) -> list[tuple[Camera, np.ndarray]]:
    """A depth buffer per photo: the phone's depth when it has one, else the scan's points."""
    buffers = []
    for view in scan.views:
        depth = view.depth()
        buffers.append(phone_depth_buffer(view.camera, depth * metre) if depth is not None else depth_buffer(view.camera, scan.xyz))
    return buffers


def compute_visibility(scan: ScanInput, points: np.ndarray, buffers, metre: float) -> Visibility:
    result = Visibility([v.camera for v in scan.views], buffers)
    for view, (small, buffer) in zip(scan.views, buffers):
        seen, pixels = visible(view.camera, small, buffer, points, VISIBILITY_TOLERANCE_M * metre)
        result.seen.append(seen)
        result.pixels.append(pixels)
    return result


def select_frames(scan: ScanInput, visibility: Visibility, max_frames: int, voxel_ids: np.ndarray) -> list[int]:
    """Greedy cover of the candidate voxels, every voxel ideally seen twice, sharp photos preferred."""
    sharp = np.array([_sharpness(scan, view.name) for view in scan.views])
    weight = 0.5 + 0.5 * (sharp / sharp.max() if sharp.max() > 0 else np.ones(len(sharp)))  # no sharpness recorded: all alike
    needed = np.full(voxel_ids.max() + 1 if len(voxel_ids) else 0, 2, int)
    chosen = []
    seen_voxels = [np.unique(voxel_ids[s]) for s in visibility.seen]
    for _ in range(max_frames):
        gains = np.array([0 if i in chosen else (needed[v] > 0).sum() * weight[i] for i, v in enumerate(seen_voxels)])
        best = int(np.argmax(gains))
        if gains[best] <= 0:
            break
        chosen.append(best)
        needed[seen_voxels[best]] -= 1
    return sorted(chosen)


@dataclass
class Segment:
    frame: int
    label: str
    score: float
    points: np.ndarray


@dataclass
class FusedInstance:
    points: np.ndarray
    """Indices into the candidate points."""
    label: str
    label_scores: dict[str, float]
    confidence: float
    observations: list[dict]
    views: int


def segments_from_detections(frame: int, detections: list[Detection], seen: np.ndarray, pixels: np.ndarray) -> list[Segment]:
    segments = []
    kernel = np.ones((2 * MASK_ERODE_PX + 1, 2 * MASK_ERODE_PX + 1), np.uint8)
    for found in detections:
        mask = cv2.erode(found.mask.astype(np.uint8), kernel).astype(bool)
        height, width = mask.shape
        columns = np.clip(pixels[:, 0].astype(int), 0, width - 1)
        rows = np.clip(pixels[:, 1].astype(int), 0, height - 1)
        inside = np.flatnonzero(seen & mask[rows, columns])
        if len(inside) >= MIN_SEGMENT_POINTS:
            segments.append(Segment(frame, found.label, found.score, inside))
    return segments


def fuse(points: np.ndarray, visibility: Visibility, segments: list[Segment], frames: list[int], metre: float,
         names: list[str], structure=None) -> list[FusedInstance]:
    """Objects from geometry, named and split by the segments.

    Geometry decides what is one connected thing. Every segment that lies mostly on one such part
    votes for it with its class and score. A part is split only between different classes that
    claim different places of it (a chair against a plant); claims of one class, or claims on top
    of each other, stay one object. (Two touching chairs therefore stay one "chair" object.)
    """
    instances = []
    for part in geometric_instances(points, metre, structure):
        in_part = np.zeros(len(points), bool)
        in_part[part] = True
        members: dict[str, list[Segment]] = {}
        claimed: dict[str, np.ndarray] = {}
        for s in segments:
            inside = s.points[in_part[s.points]]
            if len(inside) >= MIN_SEGMENT_POINTS and len(inside) >= 0.5 * len(s.points):
                members.setdefault(s.label, []).append(s)
                claimed[s.label] = np.union1d(claimed.get(s.label, np.zeros(0, int)), inside)
        if not members:
            instances.append(_unlabelled(part, visibility, frames))
            continue
        weight = {label: sum(s.score for s in group) for label, group in members.items()}
        kept: list[str] = []
        for label in sorted(members, key=lambda l: -weight[l]):
            here = points[claimed[label]]
            centre, radius = here.mean(axis=0), max(float(np.linalg.norm(np.ptp(here, axis=0)[[0, 2]])) / 2, 0.05 * metre)
            same_place = next((k for k in kept if np.linalg.norm((centre - points[claimed[k]].mean(axis=0))[[0, 2]]) < 0.6 * max(radius, _radius(points[claimed[k]], metre))), None)
            if same_place is None:
                kept.append(label)
            else:  # the detector named one thing in two ways: one object, both votes count
                members[same_place] += members.pop(label)
                claimed[same_place] = np.union1d(claimed[same_place], claimed.pop(label))
        if len(kept) == 1:
            pieces = {kept[0]: part}
        else:
            seeds = np.concatenate([claimed[k] for k in kept])
            which = np.concatenate([np.full(len(claimed[k]), i) for i, k in enumerate(kept)])
            nearest = cKDTree(points[seeds]).query(points[part])[1]
            pieces = {k: part[which[nearest] == i] for i, k in enumerate(kept)}
        for label, piece in pieces.items():
            if len(piece) >= MIN_POINTS:
                instances.append(_describe(piece, members[label], visibility, frames, names))
    return instances


def _radius(points: np.ndarray, metre: float) -> float:
    return max(float(np.linalg.norm(np.ptp(points, axis=0)[[0, 2]])) / 2, 0.05 * metre)


def _describe(own: np.ndarray, members: list[Segment], visibility: Visibility, frames: list[int], names: list[str]) -> FusedInstance:
    saw = _saw(own, visibility, frames)
    votes: dict[str, float] = {}
    best_per_frame: dict[int, Segment] = {}
    for s in members:
        if s.frame not in best_per_frame or s.score > best_per_frame[s.frame].score:
            best_per_frame[s.frame] = s
    for s in best_per_frame.values():
        votes[s.label] = votes.get(s.label, 0.0) + s.score
    scores = {label: round(v / max(len(saw), len(best_per_frame)), 3) for label, v in sorted(votes.items(), key=lambda kv: -kv[1])}
    label = next(iter(scores))
    if scores[label] < MIN_LABEL_SCORE:
        label = "object"
    observations = [{"frame": names[s.frame], "label": s.label, "score": round(s.score, 3), "points": int(np.isin(s.points, own).sum())}
                    for s in sorted(best_per_frame.values(), key=lambda s: s.frame)]
    return FusedInstance(own, label, scores, max(scores.values()), observations, len(saw))


def _saw(own: np.ndarray, visibility: Visibility, frames: list[int]) -> list[int]:
    """Selected photos that saw a real part of the object (most objects are seen from one side)."""
    need = max(MIN_SEGMENT_POINTS, 0.05 * len(own))
    return [f for f in frames if visibility.seen[f][own].sum() >= need]


def _unlabelled(own: np.ndarray, visibility: Visibility, frames: list[int]) -> FusedInstance:
    saw = len(_saw(own, visibility, frames))
    # Geometry only: more points and more photos make a real object likelier than noise.
    confidence = round(float(min(0.6, 0.15 + 0.05 * saw + 0.1 * np.log10(len(own)))), 3)
    return FusedInstance(own, "object", {}, confidence, [], saw)


def _sharpness(scan: ScanInput, name: str) -> float:
    import json

    meta = scan.root / "frames" / (name.rsplit(".", 1)[0] + ".json")
    try:
        return float(json.loads(meta.read_text()).get("sharpness") or 0.0)
    except (OSError, ValueError):
        return 0.0


def run_detector(perception: Perception, scan: ScanInput, frames: list[int]) -> dict[int, list[Detection]]:
    found = {}
    for f in frames:
        image = scan.views[f].image()
        found[f] = perception.detect(image) if image is not None else []
    return found
