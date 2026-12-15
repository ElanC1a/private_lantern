"""Command line: video in, 3D map out.

    python -m reconstruction VIDEO OUT_DIR [--max-frames N] [--matching sequential]

Run from `backend/`. OUT_DIR becomes a scan directory (see scan.py), so it holds:
    room_model.json  the RoomModel the API returns
    points.ply       coloured point cloud with normals (open in MeshLab, CloudCompare or Blender)
    model/           the COLMAP model with camera poses (open with the COLMAP GUI)
    frames/          the keyframes that were used, as the scan's frames
    database.db      COLMAP features and matches
"""

import argparse
import logging
import sys
from pathlib import Path

from . import Options, ReconstructionError, VideoRequirementError, reconstruct_video
from .frames import FrameOptions
from .sfm import SfmOptions


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m reconstruction", description="Build a 3D map of a room from a video.")
    parser.add_argument("video", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--max-frames", type=int, default=FrameOptions.max_frames)
    parser.add_argument("--matching", choices=["retrieval", "exhaustive", "sequential"], default=SfmOptions.matching)
    parser.add_argument("-v", "--verbose", action="store_true", help="also show COLMAP's own log")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    if not args.verbose:
        import pycolmap

        pycolmap.logging.minloglevel = int(pycolmap.logging.Level.ERROR)

    options = Options(frames=FrameOptions(max_frames=args.max_frames), sfm=SfmOptions(matching=args.matching))
    try:
        model = reconstruct_video(args.video, args.out_dir, options)
    except (VideoRequirementError, ReconstructionError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"{len(model.points)} points written to {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
