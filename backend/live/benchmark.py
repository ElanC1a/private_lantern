"""Replay a recording through a live session at the phone's pace, and measure how the feedback keeps up.

Run from `backend/`:

    python -m live.benchmark data/demo_rooms/seminar-room/before data/demo_rooms/seminar-room/after
    python -m live.benchmark data/scans/<id>/frames --pace 0.5 --limit 200

The frame directories are played one after the other (two recordings of the same room make one
long scan of two laps). A thread sends a frame every `--pace` seconds, as the phone does; the
analysis loop runs as in the live service (`live/app.py`). Measured, per stretch of 40 frames:

- **pose lag:** seconds from sending a frame to its camera position coming back (the overlay
  follows the phone with this delay), median and 90th percentile,
- **analysed:** share of frames the analysis looked at (when it is behind, a step skips to the
  newest frame; skipped frames are still stored and processed later),
- **placed:** share of frames that got a position (analysed, and placed in the rough model),
- **step:** seconds per analysis step (what the phone waits on), and the median part of it spent
  extracting and matching features (the rest is placing frames and the checks),
- and every rebuild of the rough model: frames it was built from, seconds, frames placed.

It uses every core, as the live service does.
"""

import argparse
import logging
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from reconstruction.scan import Scan

from .protocol import FrameHeader, encode_frame
from .session import LiveOptions, LiveSession

STRETCH = 40


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("frames", nargs="+", type=Path, help="directories of JPEG frames, played in this order")
    parser.add_argument("--pace", type=float, default=0.5, help="seconds between frames (the phone sends at most about 2 a second)")
    parser.add_argument("--limit", type=int, help="at most this many frames")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    import pycolmap

    pycolmap.logging.minloglevel = int(pycolmap.logging.Level.ERROR)

    files = [f for d in args.frames for f in sorted(d.glob("*.jpg"))][: args.limit]
    with tempfile.TemporaryDirectory(prefix="lantern-live-bench-") as tmp:
        result = replay(files, Path(tmp), args.pace)
    report(result, len(files))


def replay(files: list[Path], work: Path, pace: float, options: LiveOptions = LiveOptions()) -> dict:
    scan_dir = work / "scan"
    scan_dir.mkdir()
    session = LiveSession(Scan(scan_dir), options)
    rebuilds = []
    mapper = session.mapper
    original = mapper._map

    def timed_map(num_frames, database, *rest):
        started = time.monotonic()
        model = original(num_frames, database, *rest)
        rebuilds.append((num_frames, time.monotonic() - started, model.summary.registered if model else 0))
        return model

    mapper._map = timed_map
    updates = []  # seconds per step spent extracting and matching (the rest is placing the frames)
    original_update = mapper.update

    def timed_update(*args, **kwargs):
        started = time.monotonic()
        original_update(*args, **kwargs)
        updates.append(time.monotonic() - started)

    mapper.update = timed_update
    placed_now: list[str] = []  # frames placed during the current step (the phone gets the newest pose)
    original_localize = mapper.localize
    catching_up = False

    def recorded_localize(name, previous):
        localization = original_localize(name, previous)
        if localization is not None and not catching_up:
            placed_now.append(name)
        return localization

    mapper.localize = recorded_localize
    if hasattr(mapper, "catch_up"):  # re-placing frames after a rebuild is not new feedback
        original_catch_up = mapper.catch_up

        def quiet_catch_up(names):
            nonlocal catching_up
            catching_up = True
            try:
                original_catch_up(names)
            finally:
                catching_up = False

        mapper.catch_up = quiet_catch_up

    sent: dict[str, float] = {}
    order: list[str] = []
    done = threading.Event()

    def send():
        start = time.monotonic()
        for k, path in enumerate(files):
            time.sleep(max(0.0, start + k * pace - time.monotonic()))
            ack = session.add_frame(encode_frame(path.read_bytes(), FrameHeader(captured_at=float(k))))
            if ack.accepted:
                sent[ack.name] = time.monotonic()
                order.append(ack.name)
        done.set()

    sender = threading.Thread(target=send, daemon=True)
    sender.start()
    placed: dict[str, float] = {}
    steps = []  # (frames stored when the step started, seconds)
    while not (done.is_set() and len(session.scan.frame_names()) == session._seen):
        if len(session.scan.frame_names()) == session._seen:
            time.sleep(0.01)
            continue
        started = time.monotonic()
        stored = len(session.scan.frame_names())
        before = len(updates)
        session.analyze()
        steps.append((stored, time.monotonic() - started, sum(updates[before:])))
        now = time.monotonic()
        for name in placed_now:
            placed.setdefault(name, now)
        placed_now.clear()
        session.take_pose()
        session.take_structure()
    started = time.monotonic()
    session.analyze(final=True)
    final = time.monotonic() - started
    session.close()
    analysed = set(session._names)
    model = session.mapper._model
    focal = model.camera.mean_focal_length() if model else None
    return {"focal": focal, "sent": sent, "order": order, "placed": placed, "analysed": analysed, "steps": steps, "rebuilds": rebuilds, "final": final}


def report(result: dict, total: int) -> None:
    order, sent, placed, steps = result["order"], result["sent"], result["placed"], result["steps"]
    print(f"{'frames':>9} {'pose lag median':>16} {'p90':>6} {'analysed':>9} {'placed':>7} {'step median':>12} {'p90':>6} {'of which features+matching':>27}")
    for start in range(0, len(order), STRETCH):
        names = order[start : start + STRETCH]
        lags = [placed[n] - sent[n] for n in names if n in placed]
        stretch_steps = [s for stored, s, _ in steps if start < stored <= start + STRETCH]
        stretch_updates = [u for stored, _, u in steps if start < stored <= start + STRETCH]
        lag = f"{np.median(lags):>15.2f}s {np.percentile(lags, 90):>5.2f}s" if lags else f"{'-':>16} {'-':>6}"
        step = f"{np.median(stretch_steps):>11.2f}s {np.percentile(stretch_steps, 90):>5.2f}s" if stretch_steps else f"{'-':>12} {'-':>6}"
        share = f"{np.median(stretch_updates):>26.2f}s" if stretch_updates else f"{'-':>27}"
        print(f"{start + 1:>4}-{start + len(names):<4} {lag} {100 * sum(n in result["analysed"] for n in names) / len(names):>8.0f}% {100 * len(lags) / len(names):>6.0f}% {step} {share}")
    print("\nrebuilds of the rough model (frames, seconds, placed):")
    print("  " + ", ".join(f"{n}: {s:.1f}s {r}" for n, s, r in result["rebuilds"]))
    print(f"\nfinish (last step over every frame): {result['final']:.1f}s; frames sent {len(order)}/{total}")
    if result.get("focal"):
        print(f"focal length of the last rough model (processing starts from it): {result['focal']:.1f} px")


if __name__ == "__main__":
    main()
