"""Generated scan pairs for the endpoint-verification experiment (no SfM, no API server).

Each case is a box layout before and after, a camera walk per side and a seed. Each frame
ray-casts random pixels against the layout (the renderer's own intersection), keeps hits a
nearby frame also sees unobstructed (a crude stand-in for SfM triangulation), adds noise and
stores the result in a random similarity frame like a reconstruction. Every input to a capture
is saved in `<dir>/<key>/spec.json`, so baseline and variant run on identical point clouds.

    python -m benchmarks.endpoint_walks data/overnight-A/generated            # all cases
    python -m benchmarks.endpoint_walks data/overnight-A/generated --only lounge-stair

Limitations: uniform pixel sampling ignores texture, there is no SfM drift, and the
multi-view check uses exact geometry. Captures test verification logic, not reconstruction.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from demo_geometry import DEMO_FOCAL, DEMO_HEIGHT, DEMO_WIDTH, circular_camera_poses, seminar_furniture_poses, \
    seminar_perimeter_poses

WIDTH, HEIGHT = DEMO_WIDTH // 1.5, DEMO_HEIGHT // 1.5
FOCAL = DEMO_FOCAL / 1.5


# --- layouts -----------------------------------------------------------------------------------


def _boxes(room):
    return [[list(box.lo), list(box.hi)] for box in room]


def _layout(key):
    from reconstruction.demo_rooms import ROOMS

    room = ROOMS[key]
    return list(room.size), _boxes(room.before), _boxes(room.after)


def _box(x, z, w, d, h, y=0.0):
    return [[x - w / 2, y, z - d / 2], [x + w / 2, y + h, z + d / 2]]


def _event(label, kind, box, previous=None):
    (lo, hi) = np.asarray(box[0]), np.asarray(box[1])
    event = {"label": label, "kind": kind, "position": ((lo + hi) / 2).round(3).tolist(),
             "size": (hi - lo).round(3).tolist()}
    if previous is not None:
        event["previous_position"] = ((np.asarray(previous[0]) + np.asarray(previous[1])) / 2).round(3).tolist()
    return event


def _remove(boxes, near, radius=0.4):
    """Drop every box whose centre lies within `radius` of `near` in plan."""
    keep, gone = [], []
    for box in boxes:
        centre = (np.asarray(box[0]) + np.asarray(box[1])) / 2
        (gone if np.hypot(centre[0] - near[0], centre[2] - near[1]) <= radius else keep).append(box)
    return keep, gone


def _union(boxes):
    lo = np.min([b[0] for b in boxes], axis=0)
    hi = np.max([b[1] for b in boxes], axis=0)
    return [lo.tolist(), hi.tolist()]


def case_specs():
    """The generated cases. `reserved` cases are only run after the rule is frozen."""
    specs = {}

    # 1. Seminar layout, inward walk before; after: uneven pace and a skipped corner.
    size, before, after = _layout("seminar-room")
    specs["seminar-skip"] = {
        "size": size, "before": before, "after": after, "seed": 11,
        "paths": {"before": {"type": "inward"},
                  "after": {"type": "inward", "warp": 0.35, "skip": [0.55, 0.68]}},
        "events": [
            {"label": "window-side chair", "kind": "moved", "previous_position": [1, 0.475, -1.065],
             "position": [2.3, 0.475, -1.615], "size": [0.46, 0.95, 0.49]},
            {"label": "opposite chair", "kind": "moved", "previous_position": [0, 0.475, 1.065],
             "position": [-2.2, 0.475, 1.915], "size": [0.46, 0.95, 0.49]},
            {"label": "crate", "kind": "new", "position": [2.95, 0.3, 0.55], "size": [0.5, 0.6, 0.5]}],
        "notes": "Skipped arc 55-68% of the after walk (frames looking from -x/-z), uneven pace 0.35.",
    }

    # 2. Lounge with an unchanged two-tread stair; after: a low box beside the riser, a plant removed.
    #    (First draft: a 15 cm box and the corner plant at (-2.9, -2.4); the detector found neither.)
    size, before, _ = _layout("student-lounge")
    stair = [_box(-1.4, -2.35, 1.0, 0.9, 0.17), _box(-1.4, -2.65, 1.0, 0.3, 0.34)]
    low_box = _box(-1.4, -1.63, 0.45, 0.4, 0.25)
    before = before + stair
    after, plant = _remove(before, (2.9, 2.4))
    after = after + [low_box]
    specs["lounge-stair"] = {
        "size": size, "before": before, "after": after, "seed": 12,
        "paths": {"before": {"type": "circle", "centre": [0.2, -0.6], "radius": 0.85, "height": 1.5},
                  "after": {"type": "circle", "centre": [0.0, -0.4], "radius": 1.0, "height": 1.45, "warp": 0.25,
                            "phase": 0.7}},
        "events": [_event("low box", "new", low_box), _event("small plant", "missing", _union(plant))],
        "notes": "Unchanged stair (treads 0.17/0.34 m) at x=-1.9..-0.9 against the z- wall; 25 cm box 2 cm from the riser; plant at (2.9, 2.4) removed. Draft 2 put the stair at x=1.1..2.1, z=1.0..1.75 where neither walk saw the floor.",
    }

    # 2b. Seminar (perimeter walk sees the floor by the walls) with an unchanged stair and a low box.
    size, before, _ = _layout("seminar-room")
    stair = [_box(0.0, -2.35, 1.0, 0.9, 0.17), _box(0.0, -2.65, 1.0, 0.3, 0.34)]
    low_box = _box(0.0, -1.66, 0.45, 0.4, 0.25)
    before = before + stair
    specs["seminar-stair"] = {
        "size": size, "before": before, "after": before + [low_box], "seed": 15,
        "paths": {"before": {"type": "perimeter"}, "after": {"type": "perimeter", "warp": 0.25}},
        "events": [_event("low box", "new", low_box)],
        "notes": "Unchanged two-tread stair against the whiteboard wall (x -0.5..0.5, z -2.8..-1.9); 25 cm box 3 cm from the riser.",
    }

    # 3. Seminar with a new partition hiding the (unchanged) cabinet in most after views; crate removed.
    size, before, _ = _layout("seminar-room")
    after_crate = [[[2.7, 0, 0.3], [3.2, 0.6, 0.8]]]
    after = list(before)                     # chairs stay; the crate is there before only
    before = before + after_crate
    partition = _box(2.4, 1.85, 1.4, 0.06, 1.7, y=0.1)
    legs = [_box(1.8, 1.85, 0.05, 0.4, 0.1), _box(3.0, 1.85, 0.05, 0.4, 0.1)]
    after = after + [partition] + legs
    specs["seminar-occluder"] = {
        "size": size, "before": before, "after": after, "seed": 13,
        "paths": {"before": {"type": "perimeter"}, "after": {"type": "perimeter", "warp": 0.2}},
        "events": [_event("partition", "new", _union([partition] + legs)), _event("crate", "missing", after_crate[0])],
        "persistent": [{"label": "cabinet (hidden after)", "position": [3.05, 0.475, 2.55], "size": [0.9, 0.95, 0.5]}],
        "notes": "Partition at z=1.85 in front of the unchanged cabinet (x 2.6..3.5, z 2.3..2.8).",
    }

    # 4. Lecture hall with a chair removed and a box added between rows (partly hidden by a panel).
    size, before, _ = _layout("lecture-hall")
    after, chair = _remove(before, (-2.0, -2.75), 0.3)
    hidden = _box(-1.2, 0.5, 0.45, 0.35, 0.4)
    after = after + [hidden]
    specs["lecture-rows"] = {
        "size": size, "before": before, "after": after, "seed": 14,
        "paths": {"before": {"type": "circle", "centre": [0.0, -0.4], "radius": 1.3, "height": 1.65},
                  "after": {"type": "circle", "centre": [0.3, -0.6], "radius": 1.5, "height": 1.6, "warp": 0.3}},
        "events": [_event("chair", "missing", _union(chair)), _event("box between rows", "new", hidden)],
        "notes": "Box between desk rows at z 0.0 and 1.6, behind the row panel from the front.",
    }

    # Reserved: event tent, a crate stack moved and a table removed, a different walk.
    size, before, _ = _layout("event-tent")
    after, table = _remove(before, (-2.0, 2.0), 0.3)
    after, crates = _remove(after, (3.8, -2.6), 0.2)
    moved = [[[b[0][0] - 5.5, b[0][1], b[0][2] + 4.0], [b[1][0] - 5.5, b[1][1], b[1][2] + 4.0]] for b in crates]
    after = after + moved
    specs["tent-reserved"] = {
        "size": size, "before": before, "after": after, "seed": 99, "reserved": True,
        "paths": {"before": {"type": "circle", "centre": [-0.2, 0.3], "radius": 1.4, "height": 1.6, "warp": 0.2},
                  "after": {"type": "circle", "centre": [-0.6, -0.2], "radius": 1.0, "height": 1.7, "warp": 0.4,
                            "phase": 2.0, "skip": [0.1, 0.2]}},
        "events": [_event("back-left table", "missing", _union(table)),
                   _event("crate stack", "moved", _union(moved), previous=_union(crates))],
        "notes": "Reserved: run only after freezing the rule.",
    }
    return specs


# --- capture -----------------------------------------------------------------------------------


def walk(path, frames, rng):
    """Camera centres and rotations (columns right, down, forward) in room metres."""
    dense = frames * 8
    if path["type"] == "inward":
        centres, rotations = seminar_furniture_poses(dense)
    elif path["type"] == "perimeter":
        centres, rotations = seminar_perimeter_poses(dense)
    else:
        centres, rotations = circular_camera_poses(path["centre"], path["radius"], path["height"], dense)
    # Uneven pace: warp the parameter; phase: start elsewhere on a loop.
    u = np.arange(frames) / frames
    u = u + path.get("warp", 0) * np.sin(2 * np.pi * u) / (2 * np.pi)
    if path["type"] == "circle":
        u = (u + path.get("phase", 0) / (2 * np.pi)) % 1
    index = np.clip((u * len(centres)).astype(int), 0, len(centres) - 1)
    keep = np.ones(frames, bool)
    if "skip" in path:
        lo, hi = path["skip"]
        keep = ~((np.arange(frames) / frames >= lo) & (np.arange(frames) / frames < hi))
    jitter = rng.normal(0, 0.01, (frames, 3))
    return centres[index] + jitter, rotations[index], keep


def capture(size, boxes, centres, rotations, keep, rng, per_frame=350, noise=0.008):
    from reconstruction.demo_rooms import _blocked, _nearest

    width, height, depth = size
    shell = ([-width / 2, 0, -depth / 2], [width / 2, height, depth / 2])
    solids = [(np.asarray(lo), np.asarray(hi)) for lo, hi in boxes]
    everything = [tuple(map(np.asarray, shell))] + solids
    points = []
    frames = np.flatnonzero(keep)
    for k, i in enumerate(frames):
        pixels = rng.uniform((0, 0), (WIDTH, HEIGHT), (per_frame, 2))
        rays = np.column_stack(((pixels - (WIDTH / 2, HEIGHT / 2)) / FOCAL, np.ones(per_frame))) @ rotations[i].T
        origin = np.broadcast_to(centres[i], rays.shape)
        t = _nearest(origin, rays, everything)
        ok = np.isfinite(t) & (t < 9)
        hit = centres[i] + rays[ok] * t[ok, None]
        # Triangulable: another frame 3-12 steps away sees the point unobstructed and in frame.
        partner = frames[np.clip(k + rng.choice([-1, 1]) * rng.integers(3, 13), 0, len(frames) - 1)]
        local = (hit - centres[partner]) @ rotations[partner]
        z = local[:, 2]
        uv = local[:, :2] / np.where(z > 1e-6, z, 1)[:, None] * FOCAL + (WIDTH / 2, HEIGHT / 2)
        inside = (z > 0.1) & (uv[:, 0] >= 0) & (uv[:, 0] < WIDTH) & (uv[:, 1] >= 0) & (uv[:, 1] < HEIGHT)
        seen = inside & ~_blocked(np.broadcast_to(centres[partner], hit.shape), hit - centres[partner], 0.995, solids)
        points.append(hit[seen])
    points = np.concatenate(points)
    return points + rng.normal(0, noise, points.shape)


def _similarity(rng):
    yaw = rng.uniform(-np.pi, np.pi)
    c, s = np.cos(yaw), np.sin(yaw)
    rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    # Reconstructions are Y-up (changes/alignment.py solves yaw, scale and shift only).
    return float(rng.uniform(0.4, 2.5)), rotation, rng.normal(0, 2, 3)


def generate(out, key, spec, frames=120):
    rng = np.random.default_rng(spec["seed"])
    directory = out / key
    for side in ("before", "after"):
        centres, rotations, keep = walk(spec["paths"][side], frames, rng)
        points = capture(spec["size"], spec[side], centres, rotations, keep, rng)
        scale, rotation, translation = _similarity(rng)
        # world = scale * rotation @ model + translation
        model = (points - translation) @ rotation / scale
        cameras = []
        for i in np.flatnonzero(keep):
            cameras.append({"name": f"frame_{i:05d}.jpg", "position": ((centres[i] - translation) @ rotation / scale).tolist(),
                            "rotation": (rotation.T @ rotations[i]).tolist(), "width": int(WIDTH), "height": int(HEIGHT),
                            "focal": [FOCAL, FOCAL], "principal_point": [WIDTH / 2, HEIGHT / 2]})
        scan = directory / side
        scan.mkdir(parents=True, exist_ok=True)
        (scan / "room_model.json").write_text(json.dumps({"points": model.round(5).tolist()}))
        (scan / "cameras.json").write_text(json.dumps({"cameras": cameras}))
        (scan / "walk.json").write_text(json.dumps({"centres": centres.tolist()}))
        print(f"{key} {side}: {len(points)} points, {keep.sum()} frames")
    (directory / "spec.json").write_text(json.dumps({"key": key, "frames": frames, **spec}, indent=1))


def list_generated(directory, reserved=False):
    directory = Path(directory)
    keys = []
    for spec in sorted(directory.glob("*/spec.json")):
        if bool(json.loads(spec.read_text()).get("reserved")) == reserved:
            keys.append(spec.parent.name)
    return keys


def load_generated(directory, key, reverse=False, run_key="100"):
    """Fresh detection on a generated pair; returns the same tuple as endpoint_verification.load_case."""
    from benchmarks.alignment import matrix, timed_run
    from benchmarks.camera_visibility import room_cameras
    from benchmarks.endpoint_verification import attach_faded, make_context
    from benchmarks.verify_changes import reverse_event
    from demo_geometry import fit_camera_path
    from models import RoomModel

    case = Path(directory) / key
    spec = json.loads((case / "spec.json").read_text())
    sides = ("after", "before") if reverse else ("before", "after")
    inputs = {role: (case / side, json.loads((case / side / "room_model.json").read_text())["points"])
              for role, side in zip(("before", "after"), sides)}
    worlds = [matrix(*fit_camera_path(case / side, np.asarray(json.loads((case / side / "walk.json").read_text())["centres"])))
              for side in sides]
    events = [reverse_event(e) for e in spec["events"]] if reverse else spec["events"]
    models = [RoomModel(points=inputs[role][1]) for role in ("before", "after")]
    margin = 0.2
    run = timed_run(models, int(run_key), 1, *worlds, events, margin)
    if "error" in run:
        raise ValueError(run["error"])
    attach_faded(run, models, worlds[0])
    transforms = {"before": worlds[0], "after": np.asarray(run["after_to_world"])}
    context = make_context(inputs, transforms, lambda side: room_cameras(inputs[side][0], transforms[side]))
    report = {"margin_m": margin, "rooms": {key: {"events": events, "runs": {run_key: run}}}}
    return report, report["rooms"][key], run, events, context


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--frames", type=int, default=120)
    args = parser.parse_args()
    for key, spec in case_specs().items():
        if args.only and key not in args.only:
            continue
        generate(args.out, key, spec, args.frames)


if __name__ == "__main__":
    main()
