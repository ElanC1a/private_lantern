"""Video preprocessing: any video a phone records becomes the frames of a scan.

The gates are as wide as reconstruction allows. A video is refused only when it cannot work:

- not decodable at all (the server's FFmpeg reads H.264, HEVC/H.265 from iPhones, VP8/9, AV1,
  in MP4, MOV, WebM, MKV, ...; a browser that cannot read a video uploads it whole, see the API),
- shorter than `VideoRules.min_seconds` (fewer distinct views than reconstruction needs),
- longer than `VideoRules.max_seconds`, or larger than `max_upload_bytes` (upload and disk),
- smaller than `min_short_side` pixels on its shorter side (SIFT finds too little).

Everything else is a warning, not a refusal (`warnings`): short and long videos, low resolution.

How frames are chosen (`split_video`), like the Live mode's gate on the phone
(frontend/src/components/live/frameGate.js), with looser thresholds because nobody was guided
while filming:

1. Stretches: the video is cut into `frame_count` equal stretches, normally 3 per second (short
   videos up to 10 per second, so they still give `short_video_frames`; long ones fewer, to fit
   `max_frames`). At most one frame per stretch, like Live's minimum interval.
2. Candidates: `candidates_per_second` frames are looked at (at least 2 per stretch), each on a
   160 px grey copy: brightness, sharpness (variance of the Laplacian) and a 32 px thumbnail.
3. Per stretch the sharpest candidate that is bright enough and has texture.
4. The gate keeps it when it is not blurry next to the recent ones (`blur_ratio` of their median)
   and shows something new: its thumbnail differs from the last kept frame's by `min_change`, or
   by `stale_change` once `stale_stretches` went by without a frame (a slow walk along a wall).
   A camera held still gives nothing; the phone's turn sensors of Live are not in a video.

| | Live | Video |
|---|---|---|
| brightness at least | 0.15 | `min_brightness` 0.08 |
| texture (sharpness) at least | 12 | `min_texture` 6 |
| not below the recent median × | 0.55 | `blur_ratio` 0.25 (a gap hurts more than a soft frame) |
| new view: change at least | 0.08 (or turned 6°) | `min_change` 0.02 |
| without a frame for a while | 1.5 s, change 0.02 | 3 stretches (1 s), change 0.01 |
| frames per second at most | about 2 | 3 (10 in short videos) |

Rotation stored by phones is applied (OpenCV does that when decoding), frames are downscaled to
1280 px and stored with their sharpness like every other frame (scan.py). Processing then maps
the sharpest of up to 300 stretches (`SfmOptions.max_mapped_frames`).

The same selection runs in the browser (frontend/src/api/videoFrames.js) when it can play the
video; `GET /api/scans/video-requirements` serves `VideoRules` to it.
"""

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .frames import VideoInfo, VideoRequirementError


@dataclass(frozen=True)
class VideoRules:
    min_seconds: float = 2.0
    """Hard: 2 s at 10 frames per second are the 20 frames processing needs at least."""
    max_seconds: float = 1800.0
    """Hard: 30 minutes. Longer still fits into `max_frames`, but frames would be more than 2 s apart."""
    min_short_side: int = 360
    """Hard: pixels on the shorter side. Below this SIFT finds too few features to match."""
    max_upload_bytes: int = 3_000_000_000
    """Hard, only when the server splits the video (the browser could not): the volume holds 10 GB."""

    recommended_min_seconds: float = 30.0
    recommended_max_seconds: float = 300.0
    """Soft: past 5 minutes the 300 frames processing maps are more than 1 s apart."""
    recommended_short_side: int = 720

    frames_per_second: float = 3.0
    max_frames_per_second: float = 10.0
    short_video_frames: int = 60
    """A video that would give fewer frames at `frames_per_second` is sampled denser, up to `max_frames_per_second`."""
    max_frames: int = 900
    """Per scan (scan.FrameLimits.max_frames)."""
    max_image_size: int = 1280

    candidates_per_second: float = 8.0
    """Frames looked at per second of video (Live looks 8 times a second too)."""
    min_brightness: float = 0.08
    min_texture: float = 6.0
    blur_ratio: float = 0.25
    blur_history: int = 30
    min_change: float = 0.02
    """Consecutive Live frames of real rooms (about 2 a second) differ by 0.05–0.065 (median; 10th
    percentile 0.026–0.051): 3 stretches a second of a moving phone differ by less, a still camera by
    almost nothing. So 0.02 drops repeated views, not slow movement."""
    stale_stretches: int = 3
    stale_change: float = 0.01

    def as_dict(self) -> dict:
        return asdict(self)


RULES = VideoRules()


def frame_count(duration: float, rules: VideoRules = RULES, room: int | None = None, native_frames: int | None = None) -> int:
    """How many frames a video of `duration` seconds gives (the browser computes the same)."""
    rate = rules.frames_per_second
    if duration * rate < rules.short_video_frames:
        rate = min(rules.max_frames_per_second, rules.short_video_frames / max(duration, 1e-6))
    count = min(rules.max_frames, round(duration * rate))
    if room is not None:
        count = min(count, room)
    if native_frames is not None:
        count = min(count, native_frames)
    return max(1, count)


def check(info: VideoInfo, rules: VideoRules = RULES, size_bytes: int | None = None) -> list[str]:
    """Raise `VideoRequirementError` if the video cannot work; else return the warnings."""
    if info.num_frames == 0:
        raise VideoRequirementError("The video has no frames.")
    short = min(info.width, info.height)
    if short < rules.min_short_side:
        raise VideoRequirementError(f"The video is {info.width}x{info.height}. It needs at least {rules.min_short_side}p (720p or 1080p is best).")
    if info.duration < rules.min_seconds:
        raise VideoRequirementError(f"The video is {info.duration:.1f}s long. It needs at least {rules.min_seconds:.0f}s; film every wall.")
    if info.duration > rules.max_seconds:
        raise VideoRequirementError(f"The video is {info.duration / 60:.0f} minutes long. It can be at most {rules.max_seconds / 60:.0f} minutes.")
    if size_bytes is not None and size_bytes > rules.max_upload_bytes:
        raise VideoRequirementError(f"The video is {size_bytes / 1e9:.1f} GB. It can be at most {rules.max_upload_bytes / 1e9:.1f} GB.")
    warnings = []
    if info.duration < rules.recommended_min_seconds:
        warnings.append(f"Short video ({info.duration:.0f}s): it may not see the whole room.")
    if info.duration > rules.recommended_max_seconds:
        warnings.append(f"Long video ({info.duration / 60:.0f} min): the frames that are mapped end up far apart.")
    if short < rules.recommended_short_side:
        warnings.append(f"Low resolution ({short}p): 720p or 1080p gives better models.")
    return warnings


def probe(video_path: Path) -> VideoInfo:
    """Size, frame rate and frame count. Robust to containers that do not report them (phone
    WebM recordings often have neither a frame count nor a duration): then it decodes once."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise VideoRequirementError("The file could not be opened as a video. Is it a video file?")
    try:
        width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(cap.get(cv2.CAP_PROP_FPS))
        num_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if num_frames <= 0 or not math.isfinite(fps) or not 0 < fps <= 1000:
            num_frames, last_ms = 0, 0.0
            while cap.grab():
                num_frames += 1
                last_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
            fps = num_frames / (last_ms / 1000) if last_ms > 0 else 30.0
        if (width <= 0 or height <= 0) and num_frames:  # some containers report no size: read one frame
            reopened = cv2.VideoCapture(str(video_path))
            ok, frame = reopened.read()
            reopened.release()
            if ok:
                height, width = frame.shape[:2]
        return VideoInfo(width=width, height=height, fps=fps, num_frames=num_frames)
    finally:
        cap.release()


@dataclass
class Look:
    """What the gate sees of one frame (the same numbers as frameGate.js)."""

    brightness: float
    sharpness: float
    thumb: np.ndarray


def look(frame: np.ndarray) -> Look:
    grey = cv2.cvtColor(_downscale(frame, 160), cv2.COLOR_BGR2GRAY).astype(np.float32)
    laplacian = cv2.Laplacian(grey, cv2.CV_32F, ksize=1)[1:-1, 1:-1]  # 4 neighbours, as in the browser
    thumb = cv2.resize(grey, _size(grey.shape, 32), interpolation=cv2.INTER_AREA)
    thumb /= thumb.mean() or 1.0  # a change of exposure alone is no new view
    return Look(float(grey.mean() / 255), float(laplacian.var()), thumb)


def difference(a: np.ndarray, b: np.ndarray) -> float:
    return 1.0 if a.shape != b.shape else min(1.0, float(np.abs(a - b).mean()) / 2)


class Gate:
    """Keeps a stretch's best frame or not (step 4 of the module docstring)."""

    def __init__(self, rules: VideoRules = RULES):
        self.rules = rules
        self.recent: list[float] = []
        self.last: tuple[int, np.ndarray] | None = None  # stretch and thumbnail of the last kept frame

    def keep(self, stretch: int, seen: Look) -> bool:
        rules = self.rules
        blurry = len(self.recent) >= 5 and seen.sharpness < rules.blur_ratio * float(np.median(self.recent))
        self.recent = (self.recent + [seen.sharpness])[-rules.blur_history:]
        if blurry:
            return False
        if self.last is not None:
            changed = difference(seen.thumb, self.last[1])
            stale = stretch - self.last[0] >= rules.stale_stretches
            if changed < rules.min_change and not (stale and changed >= rules.stale_change):
                return False
        self.last = (stretch, seen.thumb)
        return True


def usable(seen: Look, rules: VideoRules = RULES) -> bool:
    """Bright enough and with texture (step 3)."""
    return seen.brightness >= rules.min_brightness and seen.sharpness >= rules.min_texture


def candidates(num_frames: int, count: int, fps: float, rules: VideoRules = RULES) -> dict[int, int]:
    """Frame index → stretch, for the frames the gate looks at."""
    edges = np.linspace(0, num_frames, count + 1)
    out = {}
    for stretch in range(count):
        first, end = int(np.ceil(edges[stretch])), int(np.ceil(edges[stretch + 1]))
        if end <= first:
            continue
        per = max(2, round(rules.candidates_per_second * (end - first) / max(fps, 1e-6)))
        for index in np.unique(np.linspace(first, end - 1, min(per, end - first)).round().astype(int)):
            out[int(index)] = stretch
    return out


def split_video(video_path: Path, store: Callable[[np.ndarray], None], room: int, rules: VideoRules = RULES,
                on_progress: Callable[[int, int], None] | None = None) -> int:
    """Decode the video once and hand `store` the frames the gate keeps, in order, downscaled to
    `max_image_size` (see the module docstring). Returns how many frames were stored.
    `on_progress(stretches done, stretches)` after every stretch."""
    info = probe(video_path)
    count = frame_count(info.duration, rules, room=room, native_frames=info.num_frames)
    looked_at = candidates(info.num_frames, count, info.fps, rules)
    gate = Gate(rules)
    cap = cv2.VideoCapture(str(video_path))
    stored = 0
    best: tuple[Look, np.ndarray] | None = None
    current = 0

    def finish(stretch: int) -> None:
        nonlocal best, stored
        if best is not None and gate.keep(stretch, best[0]):
            store(best[1])
            stored += 1
        best = None
        if on_progress:
            on_progress(stretch + 1, count)

    try:
        for index in range(info.num_frames):
            if not cap.grab():
                break
            stretch = looked_at.get(index)
            if stretch is None:
                continue
            if stretch != current:
                finish(current)
                current = stretch
            ok, frame = cap.retrieve()
            if not ok:
                continue
            seen = look(frame)
            if usable(seen, rules) and (best is None or seen.sharpness > best[0].sharpness):
                best = (seen, _downscale(frame, rules.max_image_size))
        finish(current)
    finally:
        cap.release()
    if stored == 0:
        raise VideoRequirementError("No usable frame in the video: it could not be decoded, or every frame is dark, blank or blurred.")
    return stored


def _size(shape: tuple, side: int) -> tuple[int, int]:
    h, w = shape[:2]
    scale = side / max(h, w)
    return max(1, round(w * scale)), max(1, round(h * scale))


def _downscale(frame: np.ndarray, max_size: int) -> np.ndarray:
    h, w = frame.shape[:2]
    scale = max_size / max(h, w)
    return frame if scale >= 1 else cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
