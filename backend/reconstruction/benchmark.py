"""Time the processing pipeline, stage by stage, and check the model did not get worse.

Run from `backend/`:

    python -m reconstruction.benchmark --synthetic 150            # rendered room, known camera path
    python -m reconstruction.benchmark data/scans/<id> [...]      # real scans
    python -m reconstruction.benchmark --synthetic 150 --compare  # also without the lens shortcuts

Every case runs on a copy, so the scans are not touched. A scan is run "fresh" (its frames only,
like an upload) and, if it was recorded live, also "recorded" (with the database and rough model
the live service left, like pressing Finish in the Live mode). For the synthetic room the
camera path error against the truth is printed too (in metres; the path has a 0.8 m radius).

Uses every core for a few minutes per case: do not run it next to anything that needs the CPU.
"""

import argparse
import logging
import shutil
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pycolmap

from . import Options, ReconstructionError, Scan, reconstruct_scan
from .frames import FrameOptions, extract_keyframes
from .preview import Progress

STAGES = ["features", "matching", "lens", "mapping", "finishing"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scans", nargs="*", type=Path, help="scan directories")
    parser.add_argument("--synthetic", type=int, metavar="FRAMES", help="also render the synthetic room with this many frames")
    parser.add_argument("--compare", action="store_true", help="run each case also without reusing or estimating the lens first")
    parser.add_argument("--matching", nargs="+", choices=["retrieval", "exhaustive", "sequential"], help="run each case with each of these matchings")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    rows = []
    with tempfile.TemporaryDirectory(prefix="lantern-bench-") as tmp:
        tmp = Path(tmp)
        cases = []
        if args.synthetic:
            cases.append(_synthetic(tmp / "synthetic-source", args.synthetic))
        cases += [(scan.name[:8], scan, None) for scan in args.scans]
        variants = [("now", Options())]
        if args.compare:
            sfm = replace(Options().sfm, reuse_live_lens=False, lens_estimate_frames=0)
            variants.insert(0, ("before", Options(sfm=sfm)))
        if args.matching:
            variants = [(m, Options(sfm=replace(Options().sfm, matching=m))) for m in args.matching]

        print(_header(), flush=True)
        for name, source, truth in cases:
            modes = ["fresh"] + (["recorded"] if (source / "live").is_dir() else [])
            for mode in modes:
                for variant, options in variants:
                    work = tmp / f"{name}-{mode}-{variant}"
                    _copy(source, work, recorded=mode == "recorded")
                    result = _run(work, options)
                    rmse = _path_error(work, truth) if truth is not None and result.status == "ok" else None
                    rows.append((f"{name} {mode}", variant, result, _focal(work), rmse))
                    print(_row(*rows[-1]), flush=True)
                    shutil.rmtree(work)

    print()
    print(_header())
    for row in rows:
        print(_row(*row))


@dataclass
class _Result:
    status: str
    num_frames: int
    num_registered: int = 0
    num_points: int = 0
    mapping_passes: int = 0
    timings: dict = field(default_factory=dict)


def _run(work: Path, options: Options) -> _Result:
    """`process_scan`, keeping the stage timings it only logs."""
    scan = Scan(work)
    progress = Progress(scan, None)
    result = _Result(status="ok", num_frames=len(scan.frame_names()))
    try:
        model, result.num_registered = reconstruct_scan(scan, options, progress=progress)
        result.num_points = len(model.points)
    except ReconstructionError as error:
        result.status = error.status
    result.timings, result.mapping_passes = progress.finish(), progress.mapping_passes
    return result


def _synthetic(directory: Path, num_frames: int):
    from .tests.synthetic_room import render_video  # test helper: needs only numpy and OpenCV

    print(f"rendering the synthetic room ({num_frames} frames)...", flush=True)
    directory.mkdir(parents=True, exist_ok=True)
    video = render_video(directory / "room.mp4", num_frames=num_frames)
    extract_keyframes(video.path, directory / "frames", FrameOptions(max_frames=num_frames))
    return f"synthetic{num_frames}", directory, video.camera_centers


def _copy(source: Path, work: Path, recorded: bool) -> None:
    shutil.copytree(source / "frames", work / "frames")
    if recorded:
        shutil.copytree(source / "live", work / "live")
        if (source / "database.db").is_file():  # recorded before the live service had its own database
            shutil.copy2(source / "database.db", work / "database.db")
            _reset_camera(work / "database.db")


def _reset_camera(database: Path) -> None:
    """Put the default lens guess back, as in a database straight from the live service. (Processing
    leaves its refined lens in the database, so a scan processed before would start too well.)
    Matches already in it stay, so "recorded" times are a lower bound for a fresh live scan."""
    from .sfm import SfmOptions

    db = pycolmap.Database.open(database)
    camera = next(iter(db.read_all_cameras()))
    camera.params = [SfmOptions().focal_length_factor * max(camera.width, camera.height), camera.width / 2, camera.height / 2, 0.0]
    db.update_camera(camera)
    db.close()


def _focal(work: Path) -> float | None:
    model = Scan(work).model_dir
    if not model.is_dir():
        return None
    reconstruction = pycolmap.Reconstruction(model)
    return next(iter(reconstruction.cameras.values())).mean_focal_length()


def _path_error(work: Path, truth: np.ndarray) -> float:
    """RMS distance between the estimated and the true camera centres after the best similarity fit."""
    reconstruction = pycolmap.Reconstruction(Scan(work).model_dir)
    estimated, expected = [], []
    for image in reconstruction.images.values():
        if image.has_pose:
            estimated.append(image.projection_center())
            expected.append(truth[int(image.name.removeprefix("frame_").removesuffix(".jpg"))])
    src, dst = np.array(estimated), np.array(expected)
    mu_s, mu_d = src.mean(0), dst.mean(0)
    u, d, vt = np.linalg.svd((dst - mu_d).T @ (src - mu_s) / len(src))
    sign = np.diag([1.0, 1.0, np.sign(np.linalg.det(u @ vt))])
    rotation = u @ sign @ vt
    scale = np.trace(np.diag(d) @ sign) / (src - mu_s).var(0).sum()
    aligned = scale * (src - mu_s) @ rotation.T + mu_d
    return float(np.sqrt(np.mean(np.sum((aligned - dst) ** 2, axis=1))))


def _header() -> str:
    stages = " ".join(f"{s:>9}" for s in STAGES)
    return f"{'case':<22} {'variant':<10} {'status':<10} {'placed':>8} {'points':>7} {'passes':>6} {'focal':>7} {stages} {'total':>7} {'path err':>8}"


def _row(case: str, variant: str, result, focal: float | None, rmse: float | None) -> str:
    t = result.timings
    stages = " ".join(f"{t.get(s, 0):>8.1f}s" for s in STAGES)
    placed = f"{result.num_registered}/{result.num_frames}"
    return (
        f"{case:<22} {variant:<10} {result.status:<10} {placed:>8} {result.num_points:>7} {result.mapping_passes:>6} "
        f"{(focal or 0):>7.1f} {stages} {sum(t.values()):>6.1f}s {('%.4f' % rmse) if rmse is not None else '-':>8}"
    )


if __name__ == "__main__":
    main()
