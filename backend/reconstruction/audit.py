"""Audit finished scans: does a scan hold everything it claims, and do its photos line up with its model?

    python -m reconstruction.audit <scans_dir> [--sheets DIR] [--api URL] [--json FILE]

`<scans_dir>` is a scans directory (one folder per scan, as the API keeps them), one scan's folder,
or a folder of the frontend's built-in examples (public/demo: <room>/<before|after>/ with model.json).
Nothing in it is written to. For each scan it checks:

Claims: what status.json, the API and the viewer say a scan has (frames, placed frames, points,
mode, colours, photos) against the files: room_model.json and its per-point lists, points.ply,
the final preview (the viewer's colours), cameras.json against photos/ and frames/ and against the
COLMAP model in model/, every photo against its frame (same picture, same way up), for AR scans the
xr/ frames, depth maps and depth-only flags and model_info.json, and that a bundle export of the
folder would import again (api/bundle.py). With `--api` it also compares what a running API
serves (GET only) with the files.

Alignment: every camera of cameras.json is checked the way the viewer uses it (photos.py:
x_cam = Rᵀ (X - position), pixel = focal · x/z + principal point): the model's points are projected
into the camera's photo and compared with it:

    ncc     correlation of the points' colours with the photo's pixels under them (1 perfect,
            about 0 when the photo shows something else)
    shift   the image offset (px) at which that correlation is best; a photo that lines up
            has it near 0
    edge    median distance (px) from the model's depth edges to the photo's edges (Canny)
    alt     whether a mirrored or turned photo, or a neighbouring camera's pose, fits better
            (the photo of another frame, or a flipped or rotated image)

For AR scans the phone's depth map of every frame is compared with the depth of the model seen
from that frame: median |Δ| and the share within 5 cm.

A camera is misaligned when its best shift is far from 0 and clearly better, or an alternative
fits clearly better. With `--sheets` the worst and the median camera of each scan are drawn:
the photo, the projected points over it (coloured by depth) and both edge maps.
"""

import argparse
import hashlib
import io
import json
import math
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

STATUS_FILE = "status.json"

MISALIGNED_SHIFT = 0.025
"""Share of the photo's longer side: a best shift further than this (16 px at 640) is misaligned..."""
MISALIGNED_GAIN = 0.1
"""...if it raises the correlation by at least this much. An alternative (flip, neighbour's pose)
is better when it raises it by this much too."""
MIN_POINTS = 40
"""Fewer visible points than this: no alignment score for the camera."""
DEPTH_TOLERANCE = 0.05
"""Metres: the share of depth pixels within this of the model is reported."""


# ---------- results ----------


@dataclass
class Check:
    name: str
    ok: bool | None
    """None: not applicable or could not be checked."""
    detail: str = ""


@dataclass
class CameraScore:
    name: str
    visible: int = 0
    ncc: float | None = None
    shift: tuple[int, int] = (0, 0)
    shift_ncc: float | None = None
    edge: float | None = None
    """Median distance of depth edges to image edges, px."""
    alternative: str | None = None
    """The alternative that fits clearly better, if any."""
    alternatives: dict[str, float] = field(default_factory=dict)
    """ncc under each alternative (ALTERNATIVES)."""
    misaligned: bool = False

    def problem(self) -> str | None:
        if self.alternative:
            return self.alternative
        if self.misaligned:
            return f"shifted ({self.shift[0]:+d},{self.shift[1]:+d}) px"
        return None


@dataclass
class DepthScore:
    frame: str
    median_error: float
    within: float
    """Share of pixels within DEPTH_TOLERANCE."""
    pixels: int
    alternative: str | None = None


@dataclass
class ScanAudit:
    name: str
    path: Path
    kind: str = "scan"
    """scan (as the API keeps them) or demo (a built-in example)."""
    mode: str = ""
    status: str = ""
    checks: list[Check] = field(default_factory=list)
    cameras: list[CameraScore] = field(default_factory=list)
    depth: list[DepthScore] = field(default_factory=list)

    def add(self, name: str, ok: bool | None, detail: str = "") -> None:
        self.checks.append(Check(name, ok, detail))

    @property
    def mismatches(self) -> list[Check]:
        return [c for c in self.checks if c.ok is False]

    @property
    def misaligned(self) -> list[CameraScore]:
        return [c for c in self.cameras if c.problem()]

    def verdict(self) -> str:
        parts = []
        if self.status and self.status != "ok":
            parts.append(f"not processed ({self.status})")
        if self.mismatches:
            parts.append(f"{len(self.mismatches)} claim(s) wrong")
        if self.misaligned:
            parts.append(f"{len(self.misaligned)} of {len(self.cameras)} photos misaligned")
        scored = [d for d in self.depth if d.pixels]
        if scored and np.median([d.within for d in scored]) < 0.5:
            parts.append("depth disagrees with the model")
        return "; ".join(parts) or "ok"

    def summary(self) -> dict:
        nccs = [c.ncc for c in self.cameras if c.ncc is not None]
        edges = [c.edge for c in self.cameras if c.edge is not None]
        scored = [d for d in self.depth if d.pixels]
        return {
            "scan": self.name,
            "kind": self.kind,
            "mode": self.mode,
            "status": self.status,
            "checks": [c.__dict__ for c in self.checks],
            "cameras": [{**c.__dict__, "shift": list(c.shift)} for c in self.cameras],
            "depth": [d.__dict__ for d in self.depth],
            "ncc_median": _round(np.median(nccs)) if nccs else None,
            "ncc_worst": _round(min(nccs)) if nccs else None,
            "edge_median": _round(np.median(edges)) if edges else None,
            "edge_worst": _round(max(edges)) if edges else None,
            "depth_median_error": _round(np.median([d.median_error for d in scored]), 4) if scored else None,
            "depth_within": _round(np.median([d.within for d in scored])) if scored else None,
            "depth_within_worst": _round(min(d.within for d in scored)) if scored else None,
            "verdict": self.verdict(),
        }


def _round(value, digits: int = 3):
    return None if value is None else round(float(value), digits)


# ---------- reading a scan ----------


@dataclass
class Model:
    xyz: np.ndarray
    rgb: np.ndarray | None
    """uint8 N x 3, from points.ply (scans) or the preview (examples), None if neither has them."""
    tiers: np.ndarray | None = None


def read_ply(path: Path) -> dict[str, np.ndarray]:
    """The vertex properties of a binary little-endian PLY as written by reconstruction._write_ply."""
    data = path.read_bytes()
    end = data.index(b"end_header\n") + len(b"end_header\n")
    header = data[:end].decode("ascii").splitlines()
    if "format binary_little_endian 1.0" not in header:
        raise ValueError("not a binary little-endian PLY")
    count = next(int(line.split()[2]) for line in header if line.startswith("element vertex"))
    types = {"float": "<f4", "uchar": "u1", "double": "<f8", "int": "<i4", "uint": "<u4"}
    fields = [(line.split()[2], types[line.split()[1]]) for line in header if line.startswith("property ")]
    vertices = np.frombuffer(data, np.dtype(fields), count, end)
    if end + vertices.nbytes != len(data):
        raise ValueError(f"{len(data) - end - vertices.nbytes} bytes more or less than {count} vertices")
    return {name: vertices[name] for name, _ in fields}


def similarity_fit(points: np.ndarray, target: np.ndarray) -> np.ndarray | None:
    """api/viewer.js similarityFit: the rotation R with target ≈ s R points + t, None when the two
    are not the same points (then the viewer draws the model without colours)."""
    if len(points) < 4 or len(points) != len(target):
        return None
    a = points - points.mean(0)
    b = target - target.mean(0)
    aa = a.T @ a
    if abs(np.linalg.det(aa)) < 1e-12 * np.abs(aa).max() ** 3:
        return None
    m = (b.T @ a) @ np.linalg.inv(aa)
    det = np.linalg.det(m)
    if not det > 0:
        return None
    scale = np.cbrt(det)
    r = m / scale
    if np.abs(r @ r.T - np.eye(3)).max() > 1e-3:
        return None
    placed = scale * a @ r.T
    error = np.sqrt(np.mean(np.sum((placed - b) ** 2, 1)))
    return r if error < 0.01 * np.sqrt(np.mean(np.sum(placed**2, 1))) else None


def find_scans(root: Path) -> list[tuple[Path, str]]:
    """(folder, kind) of every scan under `root`."""
    def kind(path: Path) -> str | None:
        if (path / STATUS_FILE).is_file():
            return "scan"
        if (path / "model.json").is_file() and (path / "cameras.json").is_file():
            return "demo"
        return None

    root = Path(root)
    if kind(root):
        return [(root, kind(root))]
    found = []
    for path in sorted(p for p in root.rglob("*") if p.is_dir() and len(p.relative_to(root).parts) <= 2):
        if kind(path) and not any(parent in [f for f, _ in found] for parent in path.parents):
            found.append((path, kind(path)))
    return found


# ---------- claims ----------


def audit_claims(audit: ScanAudit, api: str | None = None) -> tuple[Model | None, list[dict], dict]:
    """The checks of the module docstring's "Claims". Returns the model, the cameras and the AR
    frames (name → xr meta) for the alignment."""
    root = audit.path
    if audit.kind == "demo":
        return _demo_claims(audit)

    from .scan import Scan

    scan = Scan(root)
    try:
        state = json.loads((root / STATUS_FILE).read_text())
    except ValueError as error:
        audit.add("status.json", False, f"unreadable: {error}")
        return None, [], {}
    audit.status = state.get("status", "")
    result = state.get("result") or {}
    error = result.get("error")
    audit.add("status.json", (error is None) == (audit.status in ("ok", "collecting", "processing")),
              f"{audit.status}" + (f" ({error['code']})" if error else ""))
    xr = (root / "xr").is_dir()
    audit.mode = "AR" if xr else "Live" if (root / "live").is_dir() else "Upload"

    frames = scan.frame_names()
    claimed = result.get("num_frames")
    if claimed is not None:
        audit.add("frames", claimed == len(frames), f"status.json {claimed}, frames/ {len(frames)}")
    unreadable = [n for n in frames if cv2.imread(str(scan.frames_dir / n), cv2.IMREAD_REDUCED_GRAYSCALE_8) is None]
    audit.add("frames readable", not unreadable, f"{len(unreadable)} unreadable: {unreadable[:3]}" if unreadable else f"{len(frames)}")

    xr_frames = _xr_claims(audit, scan, result) if xr else {}
    if audit.status != "ok":
        for name, path in (("room_model.json", scan.room_model_path), ("cameras.json", scan.cameras_path)):
            if path.is_file():
                audit.add(name, None, f"left from an earlier run of a {audit.status} scan")
        if api:
            _api_claims(audit, api, scan, result, None, [])
        _bundle_claims(audit)
        return None, [], xr_frames

    model = _model_claims(audit, scan, result, xr)
    cameras = _camera_claims(audit, scan, result, xr, xr_frames, model)
    if xr and cameras:
        _xr_pose_claims(audit, scan, cameras, xr_frames)
    if api:
        _api_claims(audit, api, scan, result, model, cameras)
    _bundle_claims(audit)
    return model, cameras, xr_frames


def _model_claims(audit: ScanAudit, scan, result: dict, xr: bool) -> Model | None:
    num_points = result.get("num_points")
    try:
        room = json.loads(scan.room_model_path.read_text())
    except (OSError, ValueError) as error:
        audit.add("room_model.json", False, f"missing or unreadable: {error}")
        return None
    xyz = np.asarray(room.get("points") or [], dtype=np.float64).reshape(-1, 3)
    audit.add("points", len(xyz) == num_points and np.isfinite(xyz).all(),
              f"status.json {num_points}, room_model.json {len(xyz)}" + ("" if np.isfinite(xyz).all() else ", not all finite"))
    tiers = None
    for key in ("point_errors", "point_tiers"):
        values = room.get(key)
        if values is None:
            # AR models have them since 8 Dec 2026; the viewer draws older ones without (viewer.js tiersOf)
            audit.add(key, None, "none" + (" (an AR model processed before they existed)" if xr else ""))
        else:
            audit.add(key, len(values) == len(xyz), f"{len(values)} for {len(xyz)} points")
            if key == "point_tiers" and len(values) == len(xyz):
                tiers = np.asarray(values)

    rgb = None
    try:
        ply = read_ply(scan.points_path)
        ply_xyz = np.stack([ply["x"], ply["y"], ply["z"]], 1).astype(np.float64)
        same = len(ply_xyz) == len(xyz) and np.allclose(ply_xyz, xyz, atol=1e-4 * max(1.0, np.abs(xyz).max()))
        rgb = np.stack([ply["red"], ply["green"], ply["blue"]], 1) if "red" in ply else None
        detail = f"{len(ply_xyz)} points" + ("" if same else ", not those of room_model.json")
        if rgb is None or not rgb.any():
            detail += ", no colours"
        extra_ok = True
        for key, prop in (("point_errors", "error"), ("point_tiers", "tier")):
            if room.get(key) is None:
                continue
            if prop not in ply:
                extra_ok, detail = False, detail + f", no {prop} (room_model.json has {key})"
            elif len(room[key]) == len(ply[prop]) and not np.allclose(ply[prop], room[key], atol=1e-3):
                extra_ok, detail = False, detail + f", {prop} differs from room_model.json {key}"
        audit.add("points.ply", same and extra_ok and rgb is not None and rgb.any(), detail)
        if not same:
            rgb = None
    except (OSError, ValueError, KeyError) as error:
        audit.add("points.ply", False, f"missing or unreadable: {error}")

    _preview_claims(audit, scan, xyz)
    return Model(xyz, rgb, tiers)


def _preview_claims(audit: ScanAudit, scan, xyz: np.ndarray) -> None:
    """The viewer colours the model with the final preview (api/viewer.js looks): it must hold the
    same points, in the same order, with colours."""
    from .preview import decode_preview, load_preview_info, preview_file

    try:
        preview = decode_preview(preview_file(scan).read_bytes())
        info = load_preview_info(scan)
    except (OSError, ValueError) as error:
        audit.add("preview (colours)", False, f"missing or unreadable: {error}; the viewer shades by height")
        return
    problems = []
    if info is None or info.source != "final":
        problems.append(f"latest preview is {info.source if info else 'unannounced'}, not the final one")
    if info is not None and info.version != preview.version:
        problems.append(f"info.json version {info.version}, points.bin {preview.version}")
    if len(preview.points) != len(xyz):
        problems.append(f"{len(preview.points)} points for {len(xyz)}")
    elif not preview.colors.any():
        problems.append("no colours")
    elif similarity_fit(xyz, preview.points.astype(np.float64)) is None:
        problems.append("not the model's points (no similarity fits)")
    if problems:
        problems.append("the viewer shades by height")
    audit.add("preview (colours)", not problems, "; ".join(problems) or f"final, {len(xyz)} coloured points")


def _camera_claims(audit: ScanAudit, scan, result: dict, xr: bool, xr_frames: dict, model: Model | None) -> list[dict]:
    try:
        cameras = json.loads(scan.cameras_path.read_text())["cameras"]
    except (OSError, ValueError, KeyError) as error:
        audit.add("cameras.json", False, f"missing or unreadable: {error}; the viewer has no photos")
        return []
    frames = set(scan.frame_names())
    photos = {p.name for p in scan.photos_dir.glob("*.jpg")} if scan.photos_dir.is_dir() else set()
    names = [c["name"] for c in cameras]
    problems = []
    if len(set(names)) != len(names):
        problems.append("names repeat")
    if names != sorted(names):
        problems.append("not in frame order")
    if missing := [n for n in names if n not in photos]:
        problems.append(f"{len(missing)} without a photo ({missing[:3]})")
    if extra := sorted(photos - set(names)):
        problems.append(f"{len(extra)} photos of no camera ({extra[:3]})")
    if unknown := [n for n in names if n not in frames]:
        problems.append(f"{len(unknown)} not a frame ({unknown[:3]})")
    if xr and (depth_only := [n for n in names if xr_frames.get(n, {}).get("depth_only")]):
        problems.append(f"{len(depth_only)} depth-only frames ({depth_only[:3]})")
    bad = []
    for c in cameras:
        r = np.asarray(c["rotation"], dtype=np.float64)
        if r.shape != (3, 3) or np.abs(r.T @ r - np.eye(3)).max() > 1e-3 or abs(np.linalg.det(r) - 1) > 1e-3:
            bad.append(f"{c['name']} rotation")
        if min(c["focal"]) <= 0 or not (0 < c["principal_point"][0] < c["width"] and 0 < c["principal_point"][1] < c["height"]):
            bad.append(f"{c['name']} lens")
        off = max(abs(c["principal_point"][0] - c["width"] / 2) / c["width"], abs(c["principal_point"][1] - c["height"] / 2) / c["height"])
        if off > 0.02:  # PhotoRig (PhotoCameras.jsx) assumes the principal point in the centre
            bad.append(f"{c['name']} principal point {100 * off:.0f}% off centre (the viewer ignores it)")
    problems += bad[:3] + ([f"... {len(bad) - 3} more"] if len(bad) > 3 else [])
    registered = result.get("num_registered", 0)
    # The classic pipeline places exactly the registered frames; an AR model has a camera per
    # keyframe, and counts its depth-only frames as used too (process_xr_scan).
    if (len(cameras) != registered) if not xr else (len(cameras) > len(frames)):
        problems.append(f"{len(cameras)} cameras for {registered} registered frames")
    audit.add("cameras.json", not problems, "; ".join(problems) or f"{len(cameras)} cameras, each with its photo")

    # Same picture as the frame, the same way up, at the size cameras.json says.
    wrong = []
    for c in cameras:
        photo = cv2.imread(str(scan.photos_dir / c["name"]))
        frame = cv2.imread(str(scan.frames_dir / c["name"]))
        if photo is None or frame is None:
            continue
        if photo.shape[:2] != (c["height"], c["width"]):
            wrong.append(f"{c['name']} is {photo.shape[1]}x{photo.shape[0]}, cameras.json {c['width']}x{c['height']}")
            continue
        found = _same_picture(photo, frame)
        if found != "same":
            wrong.append(f"{c['name']} {found}")
    audit.add("photos = frames", not wrong, "; ".join(wrong[:4]) + (f" (+{len(wrong) - 4})" if len(wrong) > 4 else "") if wrong else f"{len(cameras)} photos")

    # cameras.json against the COLMAP model it was written from
    if (scan.model_dir / "images.bin").is_file() or (scan.model_dir / "images.txt").is_file():
        import pycolmap

        try:
            reconstruction = pycolmap.Reconstruction(str(scan.model_dir))
        except Exception as error:  # noqa: BLE001 - any reader error is the finding
            audit.add("cameras = model/", False, f"model/ unreadable: {error}")
            return cameras
        posed = {i.name: i for i in reconstruction.images.values() if i.has_pose}
        far = []
        for c in cameras:
            image = posed.get(c["name"])
            if image is None:
                far.append(f"{c['name']} not placed in model/")
                continue
            world_from_cam = image.cam_from_world().inverse()
            d_pos = np.linalg.norm(np.asarray(image.projection_center()) - c["position"])
            d_rot = _angle(world_from_cam.rotation.matrix(), np.asarray(c["rotation"]))
            k = reconstruction.cameras[image.camera_id]
            scale = c["width"] / k.width
            d_f = abs(k.calibration_matrix()[0, 0] * scale - c["focal"][0]) / c["focal"][0]
            if d_pos > 1e-3 * _extent(model) or d_rot > 0.1 or d_f > 1e-3:
                far.append(f"{c['name']} {d_pos:.3g} away, {d_rot:.2g} deg, focal {100 * d_f:.1f}%")
        extra = len(posed) - len(cameras)
        audit.add("cameras = model/", not far, "; ".join(far[:3]) or f"same poses and lenses" + (f" ({extra} placed frames without photo)" if extra else ""))
    return cameras


def _same_picture(photo: np.ndarray, frame: np.ndarray) -> str:
    """"same", or what the photo is instead of the frame downscaled."""
    h, w = photo.shape[:2]
    candidates = {"same": frame, "flipped left-right": frame[:, ::-1], "upside down": frame[::-1, ::-1]}
    if frame.shape[0] != frame.shape[1]:
        candidates["turned 90 deg"] = np.rot90(frame)
        candidates["turned -90 deg"] = np.rot90(frame, -1)
    gray = cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY).astype(np.float32)
    errors = {}
    for label, image in candidates.items():
        resized = cv2.resize(np.ascontiguousarray(image), (w, h), interpolation=cv2.INTER_AREA)
        errors[label] = float(np.mean(np.abs(cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY).astype(np.float32) - gray)))
    best = min(errors, key=errors.get)
    if errors["same"] < 6:
        return "same"
    return best + f" (mean |Δ| {errors[best]:.0f})" if best != "same" else f"a different picture (mean |Δ| {errors['same']:.0f})"


def _xr_claims(audit: ScanAudit, scan, result: dict) -> dict:
    """xr/frame_*.json and depth maps for the frames, and what model_info.json says."""
    xr_dir = scan.root / "xr"
    frames = scan.frame_names()
    metas, problems = {}, []
    for name in frames:
        path = xr_dir / Path(name).with_suffix(".json").name
        if not path.is_file():
            problems.append(f"{name}: no xr json")
            continue
        meta = json.loads(path.read_text())
        metas[name] = meta
        depth_path = xr_dir / Path(name).with_suffix(".depth.png").name
        size = meta.get("depth_size")
        if size:
            depth = cv2.imread(str(depth_path), cv2.IMREAD_UNCHANGED)
            if depth is None:
                problems.append(f"{name}: depth_size but no depth map")
            elif (depth.shape[1], depth.shape[0]) != tuple(size) or depth.dtype != np.uint16:
                problems.append(f"{name}: depth {depth.shape[1]}x{depth.shape[0]} {depth.dtype}, json {size}")
        elif depth_path.is_file():
            problems.append(f"{name}: depth map but no depth_size")
        if meta.get("depth_only") and not size:
            problems.append(f"{name}: depth-only without depth")
        if meta.get("between") and not meta.get("depth_only"):
            problems.append(f"{name}: between but not depth-only")
        frame = cv2.imread(str(scan.frames_dir / name), cv2.IMREAD_REDUCED_GRAYSCALE_2)
        if frame is not None and max(abs(frame.shape[1] * 2 - meta["width"]), abs(frame.shape[0] * 2 - meta["height"])) > 2:
            problems.append(f"{name}: lens for {meta['width']}x{meta['height']}, frame ~{frame.shape[1] * 2}x{frame.shape[0] * 2}")
    with_depth = sum(1 for m in metas.values() if m.get("depth_size"))
    depth_only = sum(1 for m in metas.values() if m.get("depth_only"))
    audit.add("xr frames", not problems,
              "; ".join(problems[:4]) + (f" (+{len(problems) - 4})" if len(problems) > 4 else "") if problems
              else f"{len(metas)} posed, {with_depth} with depth, {depth_only} depth-only")

    info_path = scan.root / "model_info.json"
    if result and audit.status == "ok":
        if not info_path.is_file():
            audit.add("model_info.json", False, "missing (GET /api/xr/scans/{id}/info answers 409)")
            return metas
        info = json.loads(info_path.read_text())
        problems = []
        # status.json's num_registered ("points from N frames" in My scans and the viewer) counts
        # every frame the model was built from (XrModelInfo.num_frames); before 8 Dec 2026 only the
        # keyframes that see a triangulated point (XrModelInfo.num_registered), fewer than it used.
        if result.get("num_registered") == info.get("num_frames"):
            pass
        elif result.get("num_registered") == info.get("num_registered"):
            audit.add("frames used", None, f"status.json says {result.get('num_registered')} frames (those with triangulated points), "
                      f"the model used {info.get('num_frames')}: processed before the count included depth frames")
        else:
            problems.append(f"status.json num_registered {result.get('num_registered')}, model used {info.get('num_frames')} frames")
        if info.get("num_frames", 0) > len(metas):
            problems.append(f"num_frames {info.get('num_frames')} > {len(metas)} posed frames")
        if info.get("num_depth_only", 0) > depth_only + info.get("num_blurry", 0):  # blurry frames are fused as depth-only
            problems.append(f"num_depth_only {info.get('num_depth_only')} > {depth_only} depth-only + {info.get('num_blurry', 0)} blurry frames")
        if info.get("method") == "combined" and not with_depth:
            problems.append("method combined without depth maps")
        if (info.get("num_sparse_points", 0) + info.get("num_depth_points", 0)) < result.get("num_points", 0):
            problems.append(f"sparse {info.get('num_sparse_points')} + depth {info.get('num_depth_points')} < {result.get('num_points')} points")
        phone = info.get("phone") or {}
        if phone.get("uploaded") is not None and phone["uploaded"] != len(metas):
            problems.append(f"the phone reports {phone['uploaded']} uploaded frames, the scan has {len(metas)}")
        audit.add("model_info.json", not problems, "; ".join(problems) or
                  f"{info.get('method')}, {info.get('num_frames')} frames used, {info.get('num_registered')} registered")
    return metas


def _xr_pose_claims(audit: ScanAudit, scan, cameras: list[dict], xr_frames: dict) -> None:
    """cameras.json is the model's (drift-corrected, centred) pose of each keyframe; the phone's
    pose minus model_info.json's origin must be within the correction model_info.json reports."""
    try:
        info = json.loads((scan.root / "model_info.json").read_text())
    except (OSError, ValueError):
        return
    origin = np.asarray(info.get("origin", [0, 0, 0]), dtype=np.float64)
    moved, turned, names = [], [], []
    for c in cameras:
        meta = xr_frames.get(c["name"])
        if not meta:
            continue
        pose = np.asarray(meta["world_from_camera"], dtype=np.float64)
        moved.append(np.linalg.norm(pose[:, 3] - origin - c["position"]))
        turned.append(_angle(pose[:, :3], np.asarray(c["rotation"])))
        names.append(c["name"])
    if not moved:
        return
    moved, turned = np.asarray(moved), np.asarray(turned)
    rms = 100 * float(np.sqrt(np.mean(moved**2)))
    claimed = info.get("pose_correction_cm")
    expected = claimed if claimed is not None else 0.0
    ok = abs(rms - expected) <= 1.0 + 0.5 * expected
    worst = int(np.argmax(moved))
    audit.add("cameras = phone poses", ok,
              f"RMS {rms:.1f} cm from the phone's (model_info says {claimed}), worst {names[worst]} "
              f"{100 * moved[worst]:.0f} cm, max turn {turned.max():.1f} deg")


def _api_claims(audit: ScanAudit, api: str, scan, result: dict, model: Model | None, cameras: list[dict]) -> None:
    """What a running API serves for this scan (GET only) against the files."""
    scan_id = scan.root.name
    base = f"{api.rstrip('/')}/api/scans/{scan_id}"

    def get(url: str) -> bytes | None:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=30) as response:
                return response.read()
        except Exception:  # noqa: BLE001 - a missing answer is the finding
            return None

    body = get(base)
    if body is None:
        audit.add("api", None, "not served (another instance?)")
        return
    served = json.loads(body)
    problems = []
    if served["status"] != audit.status:
        problems.append(f"status {served['status']}")
    if served["num_frames"] != len(scan.frame_names()):
        problems.append(f"num_frames {served['num_frames']}")
    for key in ("num_registered", "num_points"):
        if served[key] != result.get(key, 0):
            problems.append(f"{key} {served[key]}, status.json {result.get(key)}")
    if audit.status == "ok":
        served_model = get(f"{base}/model")
        if served_model is None or (model is not None and len(json.loads(served_model)["points"]) != len(model.xyz)):
            problems.append("GET /model differs")
        if get(f"{base}/preview") != (scan.root / "preview" / "points.bin").read_bytes():
            problems.append("GET /preview differs")
        served_cameras = get(f"{base}/cameras")
        if cameras and (served_cameras is None or json.loads(served_cameras)["cameras"] != cameras):
            problems.append("GET /cameras differs")
        bad = [c["name"] for c in cameras if _sha(get(f"{base}/frames/{c['name']}")) != _sha((scan.photos_dir / c["name"]).read_bytes())]
        if bad:
            problems.append(f"{len(bad)} photos served differently ({bad[:3]})")
        if audit.mode == "AR":
            from .xr import XrModelInfo

            served_info = get(f"{api.rstrip('/')}/api/xr/scans/{scan_id}/info")
            stored = XrModelInfo.model_validate_json((scan.root / "model_info.json").read_text()).model_dump(mode="json")
            if served_info is None or json.loads(served_info) != stored:  # as the API answers it: with the defaults filled in
                problems.append("GET /api/xr/scans/{id}/info differs from model_info.json")
    audit.add("api", not problems, "; ".join(problems) or f"serves the same (frames, model, preview, {len(cameras)} photos)")


def _sha(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _bundle_claims(audit: ScanAudit) -> None:
    """Would GET /bundle of this folder import again (api/bundle.py)? Zipped as api/store.py does,
    into memory, then checked and unpacked into a temporary folder."""
    try:
        from api import bundle
    except ImportError:
        audit.add("bundle", None, "api/ not importable here")
        return
    root = audit.path
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr(bundle.MANIFEST, bundle.manifest(root.name, bundle.scan_mode(root), audit.status, None))
        for path in sorted(root.rglob("*")):
            if path.is_file() and not (path.name.startswith(".") and path.name.endswith(".tmp")):
                zf.write(path, path.relative_to(root))
    data.seek(0)
    try:
        checked = bundle.open_bundle(data)
        with tempfile.TemporaryDirectory() as tmp:
            bundle.unpack(checked, Path(tmp))
            bundle.check_files(Path(tmp), checked)
        audit.add("bundle", True, f"exports and imports as {checked.mode}")
    except bundle.BundleError as error:
        audit.add("bundle", False, f"{error.code}: {error.message}")


def _demo_claims(audit: ScanAudit) -> tuple[Model | None, list[dict], dict]:
    """A built-in example (public/demo/<room>/<before|after>): what api/viewer.js demoSource reads."""
    root = audit.path
    audit.mode, audit.status = "example", "ok"
    xyz = np.asarray(json.loads((root / "model.json").read_text())["points"], dtype=np.float64)
    rgb = None
    try:
        from .preview import decode_preview

        preview = decode_preview((root / "preview.bin").read_bytes())
        fit = similarity_fit(xyz, preview.points.astype(np.float64)) if len(preview.points) == len(xyz) else None
        audit.add("preview (colours)", fit is not None and preview.colors.any(), f"{len(preview.points)} points for {len(xyz)}")
        rgb = np.asarray(preview.colors) if fit is not None else None
    except (OSError, ValueError) as error:
        audit.add("preview (colours)", False, str(error))
    cameras = json.loads((root / "cameras.json").read_text())["cameras"]
    photos = {p.name for p in (root / "photos").glob("*.jpg")}
    names = [c["name"] for c in cameras]
    missing = [n for n in names if n not in photos]
    audit.add("cameras.json", not missing and len(photos) == len(names),
              f"{len(names)} cameras, {len(photos)} photos" + (f", missing {missing[:3]}" if missing else ""))
    surface = root / "surface.lsm"
    audit.add("surface", surface.is_file() and surface.stat().st_size > 0, f"{surface.stat().st_size // 1024} kB" if surface.is_file() else "missing (the viewer offers it)")
    comparison = root.parent / "comparison.json"
    try:
        changes = json.loads(comparison.read_text())["changes"]
        audit.add("comparison.json", True, f"{len(changes)} changes")
    except (OSError, ValueError, KeyError) as error:
        audit.add("comparison.json", False, f"missing or unreadable: {error}")
    _demo_truth(audit, cameras)
    return Model(xyz, rgb), cameras, {}


def _demo_truth(audit: ScanAudit, cameras: list[dict]) -> None:
    """The examples were rendered on a known camera path (demo_rooms.camera_path): each camera
    must sit where its frame number says, up to one similarity for the whole model."""
    try:
        from .demo_rooms import ROOMS, camera_path
    except Exception:  # noqa: BLE001 - the renderer is optional here
        return
    key = audit.path.parent.name
    if key not in ROOMS or not cameras:
        return
    centres, rotations = camera_path(ROOMS[key])
    index = [int(c["name"].split("_")[1].split(".")[0]) for c in cameras]
    model = np.array([c["position"] for c in cameras])
    truth = centres[index]
    mm, mt = model.mean(0), truth.mean(0)
    u, sv, vt = np.linalg.svd((truth - mt).T @ (model - mm))
    d = np.diag([1, 1, np.sign(np.linalg.det(u @ vt))])
    r = u @ d @ vt
    s = (sv * np.diag(d)).sum() / ((model - mm) ** 2).sum()
    placed = s * (model - mm) @ r.T + mt
    error = np.linalg.norm(placed - truth, axis=1)
    turn = [_angle(r @ np.asarray(c["rotation"]), rotations[i]) for c, i in zip(cameras, index)]
    worst = int(np.argmax(error))
    ok = error.max() < 0.15 and max(turn) < 5
    audit.add("cameras = true path", ok, f"median {100 * np.median(error):.1f} cm, worst {cameras[worst]['name']} "
              f"{100 * error[worst]:.1f} cm, max turn {max(turn):.1f} deg")


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    """Degrees between two rotations."""
    return float(np.degrees(np.arccos(np.clip((np.trace(a.T @ b) - 1) / 2, -1, 1))))


def _extent(model: Model | None) -> float:
    if model is None or not len(model.xyz):
        return 1.0
    return float(np.linalg.norm(np.percentile(model.xyz, 95, 0) - np.percentile(model.xyz, 5, 0))) or 1.0


# ---------- alignment ----------


def project(xyz: np.ndarray, camera: dict) -> tuple[np.ndarray, np.ndarray]:
    """Pixel coordinates (N x 2) and depth (N) of model points in a camera of cameras.json, the
    way photos.py defines it and the viewer (PhotoCameras.jsx photoPose) uses it."""
    r = np.asarray(camera["rotation"], dtype=np.float64)
    local = (xyz - np.asarray(camera["position"], dtype=np.float64)) @ r  # Rᵀ (X - C), row by row
    z = local[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        u = camera["focal"][0] * local[:, 0] / z + camera["principal_point"][0]
        v = camera["focal"][1] * local[:, 1] / z + camera["principal_point"][1]
    return np.stack([u, v], 1), z


def visible(uv: np.ndarray, z: np.ndarray, width: int, height: int, cell: int = 4, slack: float = 0.05) -> np.ndarray:
    """Indices of the points in the image and in front of whatever else lands in their cell
    (a coarse z-buffer: within `slack` of the nearest depth there)."""
    inside = np.flatnonzero((z > 1e-6) & (uv[:, 0] >= 0) & (uv[:, 0] < width - 1) & (uv[:, 1] >= 0) & (uv[:, 1] < height - 1))
    if not len(inside):
        return inside
    cells = (uv[inside, 1] // cell).astype(int) * (width // cell + 1) + (uv[inside, 0] // cell).astype(int)
    nearest = np.full(cells.max() + 1, np.inf)
    np.minimum.at(nearest, cells, z[inside])
    return inside[z[inside] <= nearest[cells] * (1 + slack)]


def depth_image(uv: np.ndarray, z: np.ndarray, width: int, height: int, fill: int = 2) -> np.ndarray:
    """The nearest point's depth per pixel (0: none), holes up to `fill` pixels closed."""
    inside = (z > 1e-6) & (uv[:, 0] >= 0) & (uv[:, 0] < width) & (uv[:, 1] >= 0) & (uv[:, 1] < height)
    depth = np.full(height * width, np.inf)
    index = uv[inside, 1].astype(int) * width + uv[inside, 0].astype(int)
    np.minimum.at(depth, index, z[inside])
    depth = depth.reshape(height, width)
    if fill:
        finite = np.where(np.isfinite(depth), depth, 1e9).astype(np.float32)
        closed = cv2.erode(finite, np.ones((2 * fill + 1, 2 * fill + 1), np.uint8))
        depth = np.where(np.isfinite(depth), depth, np.where(closed < 1e9, closed, np.inf))
    return np.where(np.isfinite(depth), depth, 0.0)


def _sample(gray: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """The image at photo coordinates `uv` (COLMAP's: pixel i spans [i, i + 1), its centre is at
    i + 0.5; remap's centre is at i)."""
    uv = uv - 0.5
    return cv2.remap(gray, uv[:, :1].astype(np.float32), uv[:, 1:].astype(np.float32), cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE).ravel()


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    denominator = math.sqrt(float((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / denominator) if denominator > 0 else 0.0


def _gray(rgb: np.ndarray) -> np.ndarray:
    return rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)


ALTERNATIVES = {
    "flipped": "photo flipped left-right",
    "upside_down": "photo upside down",
    "previous": "closer to the previous camera's pose",
    "next": "closer to the next camera's pose",
    "phone": "closer to the phone's own pose (before drift correction)",
}
MIN_ALTERNATIVE_POINTS = 300
"""Fewer visible points: the alternatives are not tried (a handful of points fits anything)."""


def score_camera(model: Model, camera: dict, photo: np.ndarray, poses: dict[str, dict] | None = None) -> tuple[CameraScore, dict]:
    """The alignment of one camera's photo with the model (module docstring). `poses`: other
    poses to try for this photo (keys of ALTERNATIVES: "previous", "next", "phone"). Also returns
    what the contact sheet draws."""
    score = CameraScore(camera["name"])
    h, w = photo.shape[:2]
    uv, z = project(model.xyz, camera)
    seen = visible(uv, z, w, h)
    score.visible = int(len(seen))
    extras = {"uv": uv[seen], "z": z[seen], "rgb": None if model.rgb is None else model.rgb[seen]}
    if len(seen) < MIN_POINTS or model.rgb is None:
        return score, extras
    gray = cv2.GaussianBlur(cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.5)
    colours = _gray(model.rgb[seen])
    score.ncc = round(_ncc(colours, _sample(gray, uv[seen])), 3)

    # The offset at which the photo fits best: coarse, then fine around it.
    reach = max(8, int(0.06 * max(w, h)))
    best = (score.ncc, 0, 0)
    for step, around in ((4, (0, 0)), (1, None)):
        centre = around or best[1:]
        span = reach if around else 4
        for dy in range(centre[1] - span, centre[1] + span + 1, step):
            for dx in range(centre[0] - span, centre[0] + span + 1, step):
                if (dx, dy) == (0, 0):
                    continue
                value = _ncc(colours, _sample(gray, uv[seen] + (dx, dy)))
                if value > best[0]:
                    best = (value, dx, dy)
    score.shift, score.shift_ncc = (int(best[1]), int(best[2])), round(best[0], 3)
    score.misaligned = math.hypot(*score.shift) > MISALIGNED_SHIFT * max(w, h) and best[0] - score.ncc >= MISALIGNED_GAIN

    # Alternatives: the photo mirrored or turned, or another pose (a neighbour's: names off by
    # one; the phone's: a drift correction gone wrong).
    if len(seen) >= MIN_ALTERNATIVE_POINTS:
        alternatives = {
            "flipped": _ncc(colours, _sample(gray[:, ::-1].copy(), uv[seen])),
            "upside_down": _ncc(colours, _sample(gray[::-1, ::-1].copy(), uv[seen])),
        }
        for key, other in (poses or {}).items():
            uv_o, z_o = project(model.xyz, other)
            seen_o = visible(uv_o, z_o, w, h)
            if len(seen_o) >= MIN_ALTERNATIVE_POINTS:
                alternatives[key] = _ncc(_gray(model.rgb[seen_o]), _sample(gray, uv_o[seen_o]))
        score.alternatives = {key: round(value, 3) for key, value in alternatives.items()}
        key, value = max(alternatives.items(), key=lambda item: item[1])
        if value - score.ncc >= MISALIGNED_GAIN and value > 0.3:
            score.alternative = f"{ALTERNATIVES[key]} (ncc {value:.2f})"

    # Depth edges of the model against the photo's edges.
    half = 2 if max(w, h) > 400 else 1
    dw, dh = w // half, h // half
    depth = depth_image(uv[seen] / half, z[seen], dw, dh)
    edges_model = _depth_edges(depth)
    edges_photo = cv2.Canny(cv2.resize(cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY), (dw, dh), interpolation=cv2.INTER_AREA), 50, 150) > 0
    if edges_model.sum() >= 30 and edges_photo.any():
        distance = cv2.distanceTransform((~edges_photo).astype(np.uint8), cv2.DIST_L2, 3)
        score.edge = round(float(np.median(distance[edges_model])) * half, 2)
    extras.update(edges_model=edges_model, edges_photo=edges_photo, half=half)
    return score, extras


def _depth_edges(depth: np.ndarray, jump: float = 0.15) -> np.ndarray:
    """Pixels where the model's depth jumps by more than `jump` (relative) to a neighbour."""
    valid = depth > 0
    log_depth = np.log(np.where(valid, depth, 1.0))
    edges = np.zeros_like(valid)
    for axis in (0, 1):
        step = np.abs(np.diff(log_depth, axis=axis)) > jump
        both = valid[1:, :] & valid[:-1, :] if axis == 0 else valid[:, 1:] & valid[:, :-1]
        step &= both
        if axis == 0:
            edges[1:, :] |= step
        else:
            edges[:, 1:] |= step
    return edges


def audit_alignment(audit: ScanAudit, model: Model, cameras: list[dict], photos_dir: Path, sheets: Path | None,
                    xr_frames: dict | None = None) -> None:
    drawn = {}
    origin = _origin(audit.path) if xr_frames else None
    for i, camera in enumerate(cameras):
        photo = cv2.imread(str(photos_dir / camera["name"]))
        if photo is None:
            continue
        if photo.shape[:2] != (camera["height"], camera["width"]):  # found by the claims; score it as served
            photo = cv2.resize(photo, (camera["width"], camera["height"]))
        poses = {key: cameras[j] for key, j in (("previous", i - 1), ("next", i + 1)) if 0 <= j < len(cameras)}
        if origin is not None and camera["name"] in xr_frames:
            phone = np.asarray(xr_frames[camera["name"]]["world_from_camera"], dtype=np.float64)
            poses["phone"] = {**camera, "position": phone[:, 3] - origin, "rotation": phone[:, :3]}
        score, extras = score_camera(model, camera, photo, poses)
        audit.cameras.append(score)
        drawn[camera["name"]] = (camera, photo, extras)
    _systematic(audit, origin is not None)
    if sheets is None:
        return
    scored = sorted((c for c in audit.cameras if c.ncc is not None), key=lambda c: c.ncc)
    if not scored:
        return
    picks = [("worst", scored[0]), ("median", scored[len(scored) // 2])]
    picks += [("flagged", c) for c in audit.misaligned[:4] if c not in (scored[0], scored[len(scored) // 2])]
    for label, score in picks:
        camera, photo, extras = drawn[score.name]
        sheet = contact_sheet(photo, extras, f"{audit.name} {label}: {score.name}  ncc {score.ncc}  shift {score.shift}  edge {score.edge}px"
                              + (f"  {score.problem()}" if score.problem() else ""))
        sheets.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(sheets / f"{_slug(audit.name)}_{label}_{Path(score.name).stem}.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 88])


def _systematic(audit: ScanAudit, phone: bool) -> None:
    """What one camera's alternatives say may be chance; the same alternative winning for most
    cameras is a bug: mirrored or turned photos, or names off by one between photos and poses."""
    tried = [c for c in audit.cameras if c.alternatives and c.ncc is not None]
    if len(tried) < 3:
        return
    for keys, name in ((("flipped", "upside_down"), "photo orientation"), (("previous", "next"), "photo/pose names")):
        wins = {key: sum(1 for c in tried if c.alternatives.get(key, -1) - c.ncc >= MISALIGNED_GAIN) for key in keys}
        key = max(wins, key=wins.get)
        share = wins[key] / len(tried)
        audit.add(name, share < 0.5, f"{ALTERNATIVES[key]} for {wins[key]} of {len(tried)} cameras")
    if phone:
        with_phone = [c for c in tried if "phone" in c.alternatives]
        better = sum(1 for c in with_phone if c.alternatives["phone"] - c.ncc >= MISALIGNED_GAIN)
        worse = sum(1 for c in with_phone if c.ncc - c.alternatives["phone"] >= MISALIGNED_GAIN)
        if with_phone:
            audit.add("drift correction", None,
                      f"the phone's own pose fits the photo clearly better for {better}, clearly worse for {worse} of {len(with_phone)} cameras "
                      f"(median ncc {np.median([c.alternatives['phone'] for c in with_phone]):.2f} against {np.median([c.ncc for c in with_phone]):.2f})")


def _origin(root: Path) -> np.ndarray | None:
    try:
        return np.asarray(json.loads((root / "model_info.json").read_text())["origin"], dtype=np.float64)
    except (OSError, ValueError, KeyError):
        return None


def contact_sheet(photo: np.ndarray, extras: dict, title: str) -> np.ndarray:
    """The photo | the model seen from its camera (the points in their own colours) | the photo
    with the points coloured by depth | edges: the photo's (grey) and the model's depth edges (red)."""
    h, w = photo.shape[:2]
    overlay = (photo * 0.55).astype(np.uint8)
    render = np.zeros_like(photo)
    uv, z = extras.get("uv", np.zeros((0, 2))), extras.get("z", np.zeros(0))
    if len(z) and extras.get("rgb") is not None:
        for (u, v), colour in zip(uv.astype(int)[np.argsort(-z)], extras["rgb"][np.argsort(-z)]):
            cv2.circle(render, (int(u), int(v)), 2, tuple(int(c) for c in colour[::-1]), -1)
    if len(z):
        near, far = np.percentile(z, 2), np.percentile(z, 98)
        shade = np.clip((z - near) / max(far - near, 1e-9) * 255, 0, 255).astype(np.uint8)
        colours = cv2.applyColorMap(shade.reshape(-1, 1), cv2.COLORMAP_TURBO).reshape(-1, 3)
        for (u, v), colour in zip(uv.astype(int), colours):
            cv2.circle(overlay, (int(u), int(v)), 1, tuple(int(c) for c in colour), -1)
    edges = np.zeros_like(photo)
    if "edges_photo" in extras:
        half = extras["half"]
        grow = lambda m: cv2.resize(m.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0
        edges[grow(extras["edges_photo"])] = (150, 150, 150)
        edges[grow(cv2.dilate(extras["edges_model"].astype(np.uint8), np.ones((2, 2), np.uint8)))] = (40, 40, 255)
    sheet = np.concatenate([photo, render, overlay, edges], 1)
    bar = np.full((28, sheet.shape[1], 3), 255, np.uint8)
    cv2.putText(bar, title[:160], (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1, cv2.LINE_AA)
    return np.concatenate([bar, sheet], 0)


def audit_depth(audit: ScanAudit, model: Model, xr_frames: dict) -> None:
    """The phone's depth map of every frame against the model's depth seen from there (poses:
    xr.depth_poses, i.e. the model's for keyframes and corrected phone poses for depth-only frames)."""
    import pycolmap

    from .xr import depth_poses
    from .xr.capture import XrScan

    scan = XrScan(audit.path)
    frames = [f for f in scan.frames() if f.depth_size is not None]
    if not frames or not (scan.scan.model_dir / "images.bin").is_file():
        return
    try:
        info = json.loads((audit.path / "model_info.json").read_text())
        origin = np.asarray(info["origin"], dtype=np.float64)
    except (OSError, ValueError, KeyError):
        return
    reconstruction = pycolmap.Reconstruction(str(scan.scan.model_dir))
    # model/ is centred (minus origin); the phone's poses are not: move them the same way.
    shifted = [_shift_frame(f, origin) for f in frames]
    poses = depth_poses(reconstruction, shifted)
    for frame in shifted:
        measured = scan.load_depth(frame)
        if measured is None:
            continue
        dh, dw = measured.shape
        pose = poses[frame.name]
        camera = {
            "position": pose[:, 3], "rotation": pose[:, :3],
            "focal": [frame.focal[0] * dw / frame.width, frame.focal[1] * dh / frame.height],
            "principal_point": [frame.principal_point[0] * dw / frame.width, frame.principal_point[1] * dh / frame.height],
        }
        uv, z = project(model.xyz, camera)
        rendered = depth_image(uv, z, dw, dh, fill=0)
        result = _depth_agreement(measured, rendered)
        if result is None:
            continue
        error, within, pixels = result
        score = DepthScore(frame.name, round(error, 4), round(within, 3), pixels)
        # A depth map stored the wrong way round agrees better turned.
        for label, turned in (("depth flipped left-right", measured[:, ::-1]), ("depth upside down", measured[::-1, ::-1])):
            other = _depth_agreement(np.ascontiguousarray(turned), rendered)
            if other and other[1] > within + 0.2:
                score.alternative = f"{label} ({100 * other[1]:.0f}% within)"
        audit.depth.append(score)


def _shift_frame(frame, origin: np.ndarray):
    from dataclasses import replace

    pose = frame.world_from_camera.copy()
    pose[:, 3] = pose[:, 3] - origin
    return replace(frame, world_from_camera=pose)


def _depth_agreement(measured: np.ndarray, rendered: np.ndarray) -> tuple[float, float, int] | None:
    both = (measured > 0) & (rendered > 0)
    if both.sum() < 20:
        return None
    delta = np.abs(measured[both] - rendered[both])
    return float(np.median(delta)), float(np.mean(delta <= DEPTH_TOLERANCE)), int(both.sum())


# ---------- the whole run ----------


def audit_scan(path: Path, kind: str = "scan", api: str | None = None, sheets: Path | None = None, name: str | None = None) -> ScanAudit:
    audit = ScanAudit(name or _name(path, kind), Path(path), kind)
    model, cameras, xr_frames = audit_claims(audit, api)
    if model is not None and cameras:
        audit_alignment(audit, model, cameras, Path(path) / "photos", sheets, xr_frames)
    if model is not None and xr_frames:
        audit_depth(audit, model, xr_frames)
    return audit


def _name(path: Path, kind: str) -> str:
    return f"{path.parent.name}/{path.name}" if kind == "demo" else path.name


def _slug(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)


def format_table(audits: list[ScanAudit]) -> str:
    rows = [("scan", "mode", "status", "claims", "photos", "ncc med/worst", "edge px med/worst", "depth |Δ| / ≤5cm (worst)", "verdict")]
    for a in audits:
        s = a.summary()
        claims = "ok" if not a.mismatches else ", ".join(c.name for c in a.mismatches)
        depth = (f"{100 * s['depth_median_error']:.1f}cm / {100 * s['depth_within']:.0f}% ({100 * s['depth_within_worst']:.0f}%)"
                 if s["depth_within"] is not None else "-")
        rows.append((a.name[:28], a.mode, a.status, claims, str(len(a.cameras)),
                     f"{s['ncc_median']} / {s['ncc_worst']}" if s["ncc_median"] is not None else "-",
                     f"{s['edge_median']} / {s['edge_worst']}" if s["edge_median"] is not None else "-",
                     depth, s["verdict"]))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = [" | ".join(cell.ljust(width) for cell, width in zip(row, widths)) for row in rows]
    lines.insert(1, "-+-".join("-" * width for width in widths))
    return "\n".join(lines)


def format_details(audit: ScanAudit) -> str:
    lines = [f"## {audit.name} ({audit.mode}, {audit.status}): {audit.verdict()}"]
    for check in audit.checks:
        mark = {True: "ok      ", False: "MISMATCH", None: "-       "}[check.ok]
        lines.append(f"  {mark} {check.name}: {check.detail}")
    for camera in audit.misaligned[:12]:
        lines.append(f"  MISALIGNED {camera.name}: {camera.problem()} (ncc {camera.ncc}, best {camera.shift_ncc} at {camera.shift})")
    for depth in audit.depth:
        if depth.alternative:
            lines.append(f"  DEPTH {depth.frame}: {depth.alternative}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m reconstruction.audit", description=__doc__.split("\n\n")[0])
    parser.add_argument("scans", type=Path, help="a scans directory, one scan's folder, or public/demo")
    parser.add_argument("--sheets", type=Path, help="write contact sheets (worst and median camera per scan) here")
    parser.add_argument("--api", help="also compare what this API serves (GET only), e.g. http://127.0.0.1:8100")
    parser.add_argument("--json", type=Path, help="write every score here")
    args = parser.parse_args(argv)
    cv2.setNumThreads(min(8, cv2.getNumThreads()))
    audits = []
    for path, kind in find_scans(args.scans):
        audit = audit_scan(path, kind, args.api, args.sheets)
        audits.append(audit)
        print(format_details(audit), file=sys.stderr, flush=True)
    print(format_table(audits))
    if args.json:
        args.json.write_text(json.dumps([a.summary() for a in audits], indent=1, default=str))
    return 0 if all(a.verdict() == "ok" or a.status != "ok" and not a.mismatches for a in audits) else 1


if __name__ == "__main__":
    raise SystemExit(main())
