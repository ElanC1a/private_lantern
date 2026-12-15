"""One phone scanning one scan.

Frames are stored and acknowledged right away (`add_frame`, a few ms). The slow COLMAP work runs
in `analyze`, one step at a time, over the frames that arrived since the last step. When frames
come in faster than they can be analysed (an HD frame takes about a second to extract and match
on a laptop CPU), a step analyses only the newest of them, so the overlay stays current instead
of falling further behind. Skipped frames are still stored: `process_scan` extracts them later.
Frames are never dropped and the receive loop never waits on COLMAP.
"""

import threading
from dataclasses import asdict, dataclass, field

from models import ScanError
from reconstruction.scan import FrameError, FrameLimits, Scan

from .feedback import CompletenessCriteria, direction_coverage, hints, is_blurry, is_complete
from .mapper import LiveMapper, MapperOptions
from .protocol import CameraPose, FrameAck, Pose, Progress, Structure, parse_frame


@dataclass(frozen=True)
class LiveOptions:
    limits: FrameLimits = field(default_factory=FrameLimits)
    mapper: MapperOptions = field(default_factory=MapperOptions)
    criteria: CompletenessCriteria = field(default_factory=CompletenessCriteria)
    max_frames_per_step: int | None = 2
    """More new frames than this and a step analyses only the newest one. None: analyse all."""


class LiveSession:
    def __init__(self, scan: Scan, options: LiveOptions = LiveOptions()):
        self.scan = scan
        self.options = options
        self.mapper = LiveMapper(scan, options.mapper)
        self._analysis = threading.Lock()
        self._seen = 0
        self._frames: list = []  # every stored frame's metadata, read once (a long scan has hundreds)
        self._names: list[str] = []  # the frames analysed so far, in order (a subset when behind)
        self._sent_structure = None
        self._pose = None
        self._sent_pose = None
        self._new_points: list = []  # triangulated since the last pose sent, in the newest pose's frame

    def add_frame(self, message: bytes) -> FrameAck:
        """Store one binary frame message. Safe to call while `analyze` runs in another thread."""
        try:
            header, image = parse_frame(message)
        except ValueError as error:
            return FrameAck(accepted=False, error=ScanError(
                code="malformed_message", message="The frame message could not be read.", hint=str(error)))
        try:
            frame = self.scan.add_frame(image, heading=header.heading, tilt=header.tilt, limits=self.options.limits)
        except FrameError as error:
            return FrameAck(accepted=False, error=error.error, captured_at=header.captured_at)
        return FrameAck(accepted=True, name=frame.name, captured_at=header.captured_at)

    def analyze(self, final: bool = False) -> Progress:
        """One analysis step over the frames stored so far. Blocks (COLMAP): run it in a thread.

        `final` also rebuilds the rough model, so the last answer reflects every analysed frame.
        """
        with self._analysis:
            for name in self.scan.frame_names()[len(self._frames) :]:
                if not (self.scan.frames_dir / name).with_suffix(".json").is_file():
                    break  # stored a moment ago, its metadata comes right after: next step
                self._frames.append(self.scan.frame(name))
            frames = self._frames
            new = [f.name for f in frames[self._seen :]]
            self._seen = len(frames)
            limit = self.options.max_frames_per_step
            if limit is not None and len(new) > limit:
                new = new[-1:]  # behind: catch up with the newest frame, skip the ones in between
            start = len(self._names)
            self._names += new
            names = self._names
            if new or (final and names):
                self.mapper.update(names, force_map=final)
            # Place every new frame, oldest first: each one passes its 2D-3D links on to the next.
            self.mapper.catch_up(names[:start])
            for offset, name in enumerate(new):
                localization = self.mapper.localize(name, names[: start + offset])
                if localization is not None:
                    if self._pose is not None and self._pose.version != localization.version:
                        self._new_points = []  # a rebuild came in: old points are in another frame
                    self._pose = localization
                    self._new_points += localization.new_points

            tracking_lost = bool(new) and not self.mapper.is_tracked(names[-1], names[:-1])
            blurry = bool(new) and is_blurry(frames[-1].sharpness, [f.sharpness for f in frames], self.options.criteria)

            # Phone headings are there from the first frame; without a compass (desktop), the
            # camera directions in the rough model.
            headings = [f.heading for f in frames if f.heading is not None]
            sparse = self.mapper.sparse
            if headings:
                source, coverage = "heading", direction_coverage(headings)
            elif sparse is not None:
                source, coverage = "model", direction_coverage(sparse.yaws)
            else:
                source, coverage = "none", direction_coverage([])

            # Relative to the frames the model was built from, so the share does not dip between rebuilds.
            fraction = sparse.registered / sparse.mapped if sparse is not None else None
            criteria = self.options.criteria
            return Progress(
                frames=len(frames),
                registered=sparse.registered if sparse is not None else None,
                points=sparse.points if sparse is not None else 0,
                coverage=coverage,
                coverage_source=source,
                complete=is_complete(len(frames), fraction, coverage, criteria),
                hints=hints(len(frames), fraction, coverage, blurry=blurry, tracking_lost=tracking_lost, criteria=criteria),
            )

    def take_structure(self) -> Structure | None:
        """The rough model's structure, if it was rebuilt since the last call."""
        sparse = self.mapper.sparse
        if sparse is None or sparse.structure is None or sparse is self._sent_structure:
            return None
        self._sent_structure = sparse
        structure = sparse.structure
        return Structure(
            frames=sparse.frames,
            points=structure.points,
            colors=structure.colors,
            cameras=structure.cameras,
            latest=CameraPose(**asdict(structure.latest)) if structure.latest else None,
            version=sparse.version,
        )

    def take_pose(self) -> Pose | None:
        """The newest frame's pose, if a newer frame was placed since the last call."""
        localization = self._pose
        if localization is None or localization is self._sent_pose:
            return None
        self._sent_pose = localization
        points, self._new_points = self._new_points, []
        return Pose(version=localization.version, pose=CameraPose(**asdict(localization.view)), inliers=localization.inliers, points=points)

    def close(self) -> None:
        """Wait for a running rebuild: nothing may use the scan's COLMAP files after the session."""
        self.mapper.wait()
