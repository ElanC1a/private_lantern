"""The frames as photos, with where each was taken: so a viewer can show the real room.

After processing, `write_photos` leaves next to the model

    <scan>/cameras.json     every placed frame: position, direction and lens, in the model's frame
    <scan>/photos/<name>    that frame as a small JPEG (PhotoOptions.max_size on the longer side)

served by `GET /api/scans/{id}/cameras` and `GET /api/scans/{id}/frames/{name}`. A viewer that
puts its own camera at a frame's position, looking the same way with the same field of view,
sees the model exactly as the photo shows the room, and can fade from one to the other.

cameras.json:

    {
      "cameras": [
        {
          "name": "frame_00012.jpg",          the photo's name, in frame order
          "position": [x, y, z],              camera centre, in room_model.json coordinates
          "rotation": [[...], [...], [...]],  3 x 3, camera → model: its columns are the camera's
                                              right, down and forward directions (COLMAP axes)
          "width": 640, "height": 360,        of the photo, in pixels
          "focal": [fx, fy],                  in pixels of the photo
          "principal_point": [cx, cy]         in pixels of the photo
        },
        ...
      ]
    }

Lens distortion is left out: phone lenses are close to pinhole, and the photo is only overlaid.
"""

import json
import logging
import os
import shutil
from dataclasses import dataclass

import cv2
import numpy as np
import pycolmap

from .scan import Scan

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PhotoOptions:
    max_size: int = 640
    """Longer side of the photos, in pixels. 640 is sharp in a viewer and about 40 kB a photo."""

    quality: int = 80
    """JPEG quality."""


def write_photos(scan: Scan, reconstruction: pycolmap.Reconstruction, options: PhotoOptions = PhotoOptions()) -> int:
    """Write `cameras.json` and `photos/` for the placed frames of `reconstruction` (the finished,
    upright model). Replaces what an earlier run left. Returns the number of photos."""
    tmp_dir = scan.root / ".photos.tmp"
    shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir()
    cameras = []
    for image in sorted((i for i in reconstruction.images.values() if i.has_pose), key=lambda i: i.name):
        frame = cv2.imread(str(scan.frames_dir / image.name))
        if frame is None:
            log.warning("frame %s of %s is missing, so it has no photo", image.name, scan.root)
            continue
        camera = reconstruction.cameras[image.camera_id]
        scale = min(1.0, options.max_size / max(frame.shape[:2]))
        photo = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame
        height, width = photo.shape[:2]
        cv2.imwrite(str(tmp_dir / image.name), photo, [cv2.IMWRITE_JPEG_QUALITY, options.quality])

        # The camera's intrinsics are in the pixels COLMAP saw (camera.width x camera.height).
        sx, sy = width / camera.width, height / camera.height
        K = camera.calibration_matrix()
        world_from_cam = image.cam_from_world().inverse()
        cameras.append({
            "name": image.name,
            "position": _rounded(image.projection_center()),
            "rotation": [_rounded(row, 6) for row in world_from_cam.rotation.matrix()],
            "width": width,
            "height": height,
            "focal": _rounded([K[0, 0] * sx, K[1, 1] * sy], 2),
            "principal_point": _rounded([K[0, 2] * sx, K[1, 2] * sy], 2),
        })

    shutil.rmtree(scan.photos_dir, ignore_errors=True)
    os.replace(tmp_dir, scan.photos_dir)
    tmp_file = scan.cameras_path.with_name(f".{scan.cameras_path.name}.tmp")
    tmp_file.write_text(json.dumps({"cameras": cameras}))
    os.replace(tmp_file, scan.cameras_path)
    return len(cameras)


def _rounded(values, digits: int = 5) -> list[float]:
    return [round(float(v), digits) for v in np.asarray(values).ravel()]
