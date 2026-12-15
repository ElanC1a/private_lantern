"""Check a video against the recording requirements, pick keyframes for COLMAP, and pick the
frames to map from a scan that has more than COLMAP should get."""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


class VideoRequirementError(ValueError):
    """The video cannot be used. The message is written for the person who recorded it."""


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    fps: float
    num_frames: int

    @property
    def duration(self) -> float:
        return self.num_frames / self.fps if self.fps > 0 else 0.0


@dataclass(frozen=True)
class VideoRequirements:
    min_seconds: float = 10.0
    """Shorter videos rarely see the whole room."""

    max_seconds: float = 300.0
    """Longer videos are still capped at `FrameOptions.max_frames` keyframes, so frames end up far
    apart and stop overlapping."""

    min_short_side: int = 480
    """Pixels on the shorter image side. SIFT needs detail."""


def probe_video(video_path: Path) -> VideoInfo:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise VideoRequirementError("The file could not be opened as a video.")
    try:
        num_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if num_frames <= 0:  # some containers do not report it: count by decoding once
            num_frames = 0
            while cap.grab():
                num_frames += 1
        return VideoInfo(
            width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            fps=float(cap.get(cv2.CAP_PROP_FPS)),
            num_frames=num_frames,
        )
    finally:
        cap.release()


def check_video(info: VideoInfo, requirements: VideoRequirements = VideoRequirements()) -> None:
    """Raise `VideoRequirementError` if the video cannot give a good reconstruction."""
    if info.num_frames == 0:
        raise VideoRequirementError("The video has no frames.")
    if min(info.width, info.height) < requirements.min_short_side:
        raise VideoRequirementError(
            f"The video is {info.width}x{info.height}. Record at least "
            f"{requirements.min_short_side}p (720p or 1080p is best)."
        )
    if info.fps > 0 and info.duration < requirements.min_seconds:
        raise VideoRequirementError(
            f"The video is {info.duration:.0f}s long. Record at least {requirements.min_seconds:.0f}s "
            "and film every wall."
        )
    if info.duration > requirements.max_seconds:
        raise VideoRequirementError(
            f"The video is {info.duration:.0f}s long. Keep it under {requirements.max_seconds / 60:.0f} minutes."
        )


@dataclass(frozen=True)
class FrameOptions:
    max_frames: int = 150
    """Upper bound on the number of keyframes. Time and memory grow with it."""

    max_image_size: int = 1280
    """Longest image side in pixels. Frames are downscaled to this before saving."""


def sharpness(gray: np.ndarray) -> float:
    """Variance of the Laplacian. Low values mean a blurry frame."""
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def frame_name(index: int) -> str:
    """File name of the frame at `index`. Keyframes from a video and frames uploaded to a scan share it."""
    return f"frame_{index:05d}.jpg"


def resize(frame: np.ndarray, max_size: int) -> np.ndarray:
    h, w = frame.shape[:2]
    scale = max_size / max(h, w)
    if scale >= 1:
        return frame
    return cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)


def extract_keyframes(video_path: Path, out_dir: Path, options: FrameOptions = FrameOptions(), total: int | None = None) -> list[str]:
    """Write up to `options.max_frames` keyframes from `video_path` into `out_dir`.

    The video is split into equal time windows. From each window the sharpest frame is kept, so the
    frames cover the whole recording and motion-blurred frames are avoided. OpenCV applies the
    rotation stored by phones, so portrait videos come out upright. There is no absolute blur
    threshold: sharpness depends on the scene and camera, and a gap in coverage hurts matching more
    than one blurry frame does.

    `total` is the frame count from `probe_video`, if already known.
    Returns the image file names in recording order.
    """
    if total is None:
        total = probe_video(video_path).num_frames
    if total == 0:
        raise VideoRequirementError("The video has no frames.")
    cap = cv2.VideoCapture(str(video_path))

    num_windows = min(options.max_frames, total)
    # window_of[i] is the window that frame i belongs to
    window_of = np.minimum(np.arange(total) * num_windows // total, num_windows - 1)

    out_dir.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    best: tuple[float, np.ndarray] | None = None
    current = 0

    def flush() -> None:
        nonlocal best
        if best is not None:
            name = frame_name(len(names))
            cv2.imwrite(str(out_dir / name), best[1], [cv2.IMWRITE_JPEG_QUALITY, 95])
            names.append(name)
        best = None

    for index in range(total):
        if not cap.grab():
            break
        if window_of[index] != current:
            flush()
            current = int(window_of[index])
        ok, frame = cap.retrieve()
        if not ok:
            continue
        frame = resize(frame, options.max_image_size)
        score = sharpness(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        if best is None or score > best[0]:
            best = (score, frame)
    flush()
    cap.release()

    if not names:
        raise VideoRequirementError("No frame of the video could be decoded.")
    return names


def pick_sharpest(names: list[str], scores: list[float], max_frames: int) -> list[str]:
    """At most `max_frames` of `names` (in recording order): the sharpest of each of `max_frames`
    equal stretches, the same rule as `extract_keyframes` but on stored frames. All of them if
    there are not more. Frames without a score (0) only win a stretch that has nothing better."""
    if len(names) <= max_frames:
        return list(names)
    window = np.arange(len(names)) * max_frames // len(names)
    picked = []
    for w in range(max_frames):
        members = np.flatnonzero(window == w)
        picked.append(names[members[np.argmax([scores[i] for i in members])]])
    return picked
