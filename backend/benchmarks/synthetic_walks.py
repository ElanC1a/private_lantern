"""Synthetic scan pairs for move-pairing experiments, without the reconstruction server.

Each case is a furniture layout (before and after, built from the demo room furniture), a camera
walk and a seed. Every frame casts a jittered grid of rays at the boxes; the first hit of each ray
becomes a point, with 1 cm noise. That gives what the camera could see (occlusion, partly seen
furniture, a skipped corner) but not SfM's texture-dependent sparsity, so absolute false-alarm
counts are not comparable with the reconstructed walks. Each scan is put in its own random
Y-up similarity frame, like an independent reconstruction; the truth stays in room metres.

    python -m benchmarks.synthetic_walks --list
    python -m benchmarks.synthetic_walks --cases all --out data/overnight-B/captures
"""

import argparse
import json
from pathlib import Path

import numpy as np

from benchmarks.alignment import matrix
from demo_geometry import DEMO_FOCAL, DEMO_FRAME_COUNT, DEMO_HEIGHT, DEMO_WIDTH, SEMINAR_WALKS, circular_camera_poses

RAYS = (128, 72)
NOISE_M = 0.01
POINTS = 50_000


def _demo():
    from reconstruction import demo_rooms

    return demo_rooms


# --- layouts -----------------------------------------------------------------------------------


def _bounds(boxes):
    lo = np.min([b.lo for b in boxes], axis=0)
    hi = np.max([b.hi for b in boxes], axis=0)
    return lo, hi


def _layout(size, static, before, after, path):
    """`before`/`after`: {name: (type, boxes)}. Events follow from what changed."""
    events = []
    for name in dict.fromkeys([*before, *after]):
        kind = "moved" if name in before and name in after else "missing" if name in before else "new"
        object_type = (before.get(name) or after.get(name))[0]
        if kind == "moved":
            old, new = _bounds(before[name][1]), _bounds(after[name][1])
            if np.allclose(old[0], new[0]) and np.allclose(old[1], new[1]):
                continue
            events.append({"label": name, "kind": "moved", "type": object_type,
                           "previous_position": ((old[0] + old[1]) / 2).round(4).tolist(),
                           "position": ((new[0] + new[1]) / 2).round(4).tolist(),
                           "size": (new[1] - new[0]).round(4).tolist()})
        else:
            lo, hi = _bounds((before.get(name) or after.get(name))[1])
            events.append({"label": name, "kind": kind, "type": object_type,
                           "position": ((lo + hi) / 2).round(4).tolist(), "size": (hi - lo).round(4).tolist()})
    boxes = {side: static + [b for _, items in objects.values() for b in items]
             for side, objects in (("before", before), ("after", after))}
    return {"size": size, "boxes": boxes, "events": events, "path": path}


def _seminar_static():
    d = _demo()
    boxes = d.table(0, 0, 3.2, 1.3, seed=11)
    boxes.append(d.Box((-3.5, 0, 0.6), (-3.12, 1.9, 2.4), None, 21))
    boxes.append(d.Box((2.6, 0, 2.3), (3.5, 0.95, 2.8), None, 22))
    return boxes


SEMINAR_CHAIRS = {"chair 1": (-1.0, -1.05, "+z"), "chair 2": (0.0, -1.05, "+z"), "chair 3": (1.0, -1.05, "+z"),
                  "chair 4": (-1.0, 1.05, "-z"), "chair 5": (0.0, 1.05, "-z"), "chair 6": (1.0, 1.05, "-z")}


def _chairs(placements):
    d = _demo()
    return {name: ("chair", d.chair(x, z, 100 + k, facing)) for k, (name, (x, z, facing)) in enumerate(placements.items())}


def seminar_swap():
    """Two identical chairs cross: least travel links each old place to the other chair's new one."""
    d = _demo()
    after = {**SEMINAR_CHAIRS, "chair 1": (1.5, -1.95, "+z"), "chair 3": (-1.5, -1.95, "+z")}
    plant = {"plant": ("plant", d.plant(3.05, -2.3, 23))}
    return _layout((7.0, 3.0, 5.6), _seminar_static(), {**_chairs(SEMINAR_CHAIRS), **plant},
                   {**_chairs(after), **plant}, {"radius": 0.9, "height": 1.55})


def seminar_distinct():
    """A plant and a chair move, an identical chair is removed and a crate is added."""
    d = _demo()
    after = {k: v for k, v in SEMINAR_CHAIRS.items() if k != "chair 2"}
    after["chair 5"] = (-2.2, 1.9, "-z")
    before = {**_chairs(SEMINAR_CHAIRS), "plant": ("plant", d.plant(3.05, -2.3, 23))}
    after = {**_chairs(after), "plant": ("plant", d.plant(-2.6, -2.0, 23)),
             "crate": ("crate", [d.Box((2.7, 0, 0.3), (3.2, 0.6, 0.8), None, 31)])}
    return _layout((7.0, 3.0, 5.6), _seminar_static(), before, after, {"radius": 0.9, "height": 1.55})


def seminar_partial():
    """One chair is pushed under the table (mostly hidden), one is turned against the window wall."""
    d = _demo()
    after = {**SEMINAR_CHAIRS, "chair 4": (-0.5, 0.45, "-z"), "chair 6": (3.15, -0.6, "-x")}
    plant = {"plant": ("plant", d.plant(3.05, -2.3, 23))}
    return _layout((7.0, 3.0, 5.6), _seminar_static(), {**_chairs(SEMINAR_CHAIRS), **plant},
                   {**_chairs(after), **plant}, {"radius": 0.9, "height": 1.55})


def lounge_moves():
    """Student lounge: a plant and a cabinet move, one chair moves while two identical chairs arrive."""
    d = _demo()
    static = []
    static += d.sofa(-1.4, 1.85, 1.4, 2.8, 401, None, back="z+")
    static += d.sofa(-3.3, -0.9, -2.45, 0.9, 402, None, back="x-")
    static += d.table(-0.1, 0.6, 1.2, 0.7, seed=403, h=0.42)
    static.append(d.Box((2.9, 0, -2.8), (3.3, 2.0, -0.8), None, 404))
    static += d.plant(2.9, 2.4, 405, size=0.6, height=1.5)
    before = {"small plant": ("plant", d.plant(-2.9, -2.4, 406, size=0.45, height=1.1)),
              "cabinet": ("cabinet", [d.Box((0.8, 0, -2.8), (2.2, 0.9, -2.3), None, 407)]),
              **_chairs({"chair": (1.8, 1.0, "-x")})}
    after = {"small plant": ("plant", d.plant(1.2, -1.5, 406, size=0.45, height=1.1)),
             "cabinet": ("cabinet", [d.Box((2.7, 0, 0.0), (3.2, 0.9, 1.4), None, 407)]),
             **_chairs({"chair": (-1.9, -1.8, "+z"), "new chair A": (-0.5, -1.2, "+z"), "new chair B": (0.6, -1.4, "+z")})}
    return _layout((6.6, 2.8, 5.6), static, before, after, {"centre": (0.2, -0.6), "radius": 0.85, "height": 1.5})


def tent_tables():
    """The shipped event tent: two identical banquet tables move and two stacked crates go."""
    d = _demo()
    room = d.ROOMS["event-tent"]

    def objects(boxes):
        found = {"static": ("static", [])}
        for b in boxes:
            if b.seed in (500, 501, 502, 503):
                found[f"table {b.seed - 500}"] = ("table", [b])
            elif 520 <= b.seed < 530 and b.lo[0] < 4.0:  # the stack at x = 3.8 goes, the crate at 4.4 stays
                found.setdefault("stack of crates", ("crate", []))[1].append(b)
            else:
                found["static"][1].append(b)
        return found

    before, after = objects(room.before), objects(room.after)
    static = before.pop("static")[1]
    after.pop("static")
    return _layout(room.size, static, before, after, room.path)


def lecture_reserved():
    """Reserved: lecture hall, two identical chairs move apart, the lectern moves, crates arrive."""
    d = _demo()
    room = d.ROOMS["lecture-hall"]
    static = [b for b in room.after if b.seed not in (301, 311, 312)]
    lectern = lambda x: ("lectern", [d.Box((x - 0.35, 0, -3.65), (x + 0.35, 1.1, -3.15), None, 301)])
    before = {"lectern": lectern(1.6), **_chairs({"chair A": (-2.0, -2.75, "-z"), "chair B": (-1.1, -2.75, "-z")})}
    after = {"lectern": lectern(-0.2), **_chairs({"chair A": (2.7, -2.4, "-z"), "chair B": (-4.3, -1.0, "+x")}),
             "crates": ("crate", [d.Box((3.6, 0, -3.9), (4.2, 0.5, -3.3), None, 311),
                                  d.Box((3.65, 0.5, -3.85), (4.15, 0.9, -3.4), None, 312)])}
    return _layout(room.size, static, before, after, room.path)


LAYOUTS = {"seminar-swap": seminar_swap, "seminar-distinct": seminar_distinct, "seminar-partial": seminar_partial,
           "lounge-moves": lounge_moves, "tent-tables": tent_tables, "lecture-reserved": lecture_reserved}

_SEMINAR = ("seminar-swap", "seminar-distinct", "seminar-partial")
CASES = {}
for _layout_name in ("seminar-swap", "seminar-distinct", "seminar-partial", "lounge-moves", "tent-tables"):
    _walks = {"circle": {"type": "circle"}, "uneven": {"type": "uneven"},
              "skip": {"type": "skip", "start_deg": 200, "arc_deg": 80}}
    if _layout_name in _SEMINAR:
        _walks["perimeter"] = {"type": "seminar-room-perimeter"}
    for _k, (_walk_name, _walk) in enumerate(_walks.items()):
        CASES[f"{_layout_name}/{_walk_name}"] = {"layout": _layout_name, "walk": _walk,
                                                 "seed": 1000 + 10 * len(CASES) + _k}
CASES["lecture-reserved/uneven"] = {"layout": "lecture-reserved", "walk": {"type": "uneven"}, "seed": 7919,
                                    "reserved": True}
CASES["lecture-reserved/skip"] = {"layout": "lecture-reserved", "walk": {"type": "skip", "start_deg": 30, "arc_deg": 70},
                                  "seed": 7927, "reserved": True}


# --- walks and ray casting ---------------------------------------------------------------------


def camera_walk(walk, path, rng, frames=DEMO_FRAME_COUNT, skip=False):
    """Camera centres and rotations (columns right, down, forward) in room metres."""
    kind = walk["type"]
    if kind in SEMINAR_WALKS:
        return SEMINAR_WALKS[kind](frames)
    centre, radius, height = path.get("centre", (0.0, 0.0)), path.get("radius", 1.0), path.get("height", 1.5)
    centres, rotations = circular_camera_poses(centre, radius, height, 4 * frames)
    if kind == "circle":
        index = np.arange(0, 4 * frames, 4)
    else:
        # Uneven pace: frame spacing varies by a factor of up to ~5 along the loop.
        steps = rng.uniform(0.3, 1.7, frames) if kind == "uneven" else np.ones(frames)
        angle = np.r_[0, np.cumsum(steps)[:-1]] / steps.sum()
        index = np.minimum((angle * 4 * frames).astype(int), 4 * frames - 1)
    if skip and kind == "skip":
        degrees = index / (4 * frames) * 360
        keep = ~((degrees >= walk["start_deg"]) & (degrees < walk["start_deg"] + walk["arc_deg"]))
        index = index[keep]
    return centres[index], rotations[index]


def cast(boxes, room_size, centres, rotations, rng):
    width, height, depth = room_size
    shell = (np.array([-width / 2, 0, -depth / 2]), np.array([width / 2, height, depth / 2]))
    solids = [(np.asarray(b.lo, float), np.asarray(b.hi, float)) for b in boxes]
    cols, rows = RAYS
    focal = DEMO_FOCAL * cols / DEMO_WIDTH
    points = []
    for centre, rotation in zip(centres, rotations, strict=True):
        u = (np.arange(cols) + rng.uniform(0, 1, cols))[None, :].repeat(rows, 0)
        v = (np.arange(rows) + rng.uniform(0, 1, rows))[:, None].repeat(cols, 1)
        x = ((u - cols / 2) / focal).reshape(-1, 1)
        y = ((v - rows / 2) / focal).reshape(-1, 1)
        dirs = x * rotation[:, 0] + y * rotation[:, 1] + rotation[:, 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / dirs
            t1, t2 = (shell[0] - centre) * inv, (shell[1] - centre) * inv
            best = np.nanmin(np.maximum(t1, t2), axis=1)
            for lo, hi in solids:
                t1, t2 = (lo - centre) * inv, (hi - centre) * inv
                near, far = np.nanmax(np.minimum(t1, t2), axis=1), np.nanmin(np.maximum(t1, t2), axis=1)
                hit = (near <= far) & (near > 1e-6)
                best = np.where(hit & (near < best), near, best)
        points.append(centre + dirs * best[:, None])
    points = np.concatenate(points)
    points = points[np.isfinite(points).all(axis=1)]
    points += rng.normal(0, NOISE_M, points.shape)
    if len(points) > POINTS:
        points = points[rng.choice(len(points), POINTS, replace=False)]
    return points


def _random_frame(rng):
    """A random Y-up similarity from scan coordinates to room metres."""
    yaw = rng.uniform(-np.pi, np.pi)
    rotation = np.array([[np.cos(yaw), 0, np.sin(yaw)], [0, 1, 0], [-np.sin(yaw), 0, np.cos(yaw)]])
    return matrix(rng.uniform(0.5, 2.0), rotation, rng.uniform(-2, 2, 3))


def generate(name):
    spec = CASES[name]
    layout = LAYOUTS[spec["layout"]]()
    points, worlds, walks = [], [], {}
    for k, side in enumerate(("before", "after")):
        rng = np.random.default_rng(spec["seed"] + k)
        # A skipped corner happens in the after walk only, so coverage differs between the scans.
        centres, rotations = camera_walk(spec["walk"], layout["path"], rng, skip=side == "after")
        walks[side] = len(centres)
        world_points = cast(layout["boxes"][side], layout["size"], centres, rotations, rng)
        world = _random_frame(rng)
        linear = world[:3, :3]
        points.append((world_points - world[:3, 3]) @ np.linalg.inv(linear).T)
        worlds.append(world)
    return {"points": points, "worlds": worlds, "events": layout["events"],
            "meta": {"name": name, **spec, "frames": walks, "rays": RAYS, "noise_m": NOISE_M, "points": POINTS}}


def walk_cameras(name):
    """The cameras of both walks in room metres (twin.geometry.Camera), rebuilt from the seed."""
    from twin.geometry import Camera

    spec = CASES[name]
    path = LAYOUTS[spec["layout"]]()["path"]
    cameras = []
    for k, side in enumerate(("before", "after")):
        rng = np.random.default_rng(spec["seed"] + k)
        centres, rotations = camera_walk(spec["walk"], path, rng, skip=side == "after")
        cameras.append([Camera(c, r, np.array([DEMO_FOCAL, DEMO_FOCAL]), np.array([DEMO_WIDTH / 2, DEMO_HEIGHT / 2]),
                               (DEMO_WIDTH, DEMO_HEIGHT)) for c, r in zip(centres, rotations, strict=True)])
    return cameras


def load_case(name, directory: Path):
    """Generate a case once and reuse it, so every variant scores the very same capture."""
    folder = Path(directory) / name.replace("/", "__")
    if (folder / "case.json").is_file():
        meta = json.loads((folder / "case.json").read_text())
        data = np.load(folder / "points.npz")
        return {"points": [data["before"], data["after"]], "worlds": [np.asarray(w) for w in meta["worlds"]],
                "events": meta["events"], "meta": meta["meta"], "cameras": lambda: walk_cameras(name)}
    case = generate(name)
    folder.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(folder / "points.npz", before=case["points"][0].astype(np.float32),
                        after=case["points"][1].astype(np.float32))
    (folder / "case.json").write_text(json.dumps({"meta": case["meta"], "events": case["events"],
                                                  "worlds": [w.tolist() for w in case["worlds"]]}, indent=1))
    return load_case(name, directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--cases", nargs="*", default=[])
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "data/overnight-B/captures")
    args = parser.parse_args()
    if args.list:
        for name, spec in CASES.items():
            print(f"{name:32} seed {spec['seed']}{'  (reserved)' if spec.get('reserved') else ''}")
    names = [n for n in CASES if not CASES[n].get("reserved")] if args.cases == ["all"] else args.cases
    for name in names:
        case = load_case(name, args.out)
        print(name, [len(p) for p in case["points"]], case["meta"]["frames"], [e["label"] + ":" + e["kind"] for e in case["events"]])


if __name__ == "__main__":
    main()
