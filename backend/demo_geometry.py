"""Camera geometry shared by the synthetic room renderer and its benchmarks."""

import json
from pathlib import Path

import numpy as np


SEMINAR_FURNITURE_CAPTURE = "seminar-room-furniture"
DEMO_FRAME_COUNT = 120
DEMO_WIDTH, DEMO_HEIGHT, DEMO_FOCAL = 960, 540, 700.0


def circular_camera_poses(centre, radius, height, num_frames):
    """Return the demo walk in room metres, indexed by the frame number."""
    cx, cz = centre
    angles = np.linspace(0, 2 * np.pi, num_frames, endpoint=False)
    centers, rotations = [], []
    for a in angles:
        centers.append([cx + radius * np.cos(a), height + 0.05 * np.sin(3 * a), cz + radius * np.sin(a)])
        yaw, pitch = -a + 0.6, -0.28 + 0.1 * np.sin(2 * a)
        forward = np.array([np.cos(pitch) * np.sin(yaw), np.sin(pitch), np.cos(pitch) * np.cos(yaw)])
        right = np.cross(forward, [0.0, 1.0, 0.0])
        right /= np.linalg.norm(right)
        rotations.append(np.stack([right, np.cross(forward, right), forward], 1))
    return np.array(centers), np.array(rotations)


def seminar_furniture_poses(num_frames):
    """Walk outside the seminar tables, looking across the furniture and floor from all sides."""
    angle = np.linspace(0, 2 * np.pi, num_frames, endpoint=False)
    centers = np.column_stack((2.65 * np.cos(angle), 1.55 + 0.15 * np.sin(3 * angle), 2.05 * np.sin(angle)))
    # Look past the near furniture. A gentle sweep keeps the foreground and far wall in view.
    targets = np.column_stack((-0.75 * np.cos(angle + 0.35), np.full_like(angle, 0.38), -0.65 * np.sin(angle + 0.35)))
    return centers, _camera_rotations(targets - centers)


def _camera_rotations(forward):
    forward /= np.linalg.norm(forward, axis=1, keepdims=True)
    right = np.cross(forward, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right, axis=1, keepdims=True)
    return np.stack((right, np.cross(forward, right), forward), axis=-1)


def seminar_perimeter_poses(frames_per_lap):
    """Keep the furniture lap, turn towards the wall, then film the perimeter on a second lap."""
    inward, inward_rotations = seminar_furniture_poses(frames_per_lap)
    angle = np.linspace(0, 2 * np.pi, frames_per_lap, endpoint=False)
    outward = np.column_stack((1.55 * np.cos(angle), 1.5 + 0.10 * np.sin(3 * angle), 1.25 * np.sin(angle)))
    yaw = angle + 0.18
    pitch = np.full_like(angle, np.deg2rad(-31))
    # Walk towards the inner loop while turning. Intermediate views overlap the last
    # furniture frames and the first wall frames for feature matching.
    turn = np.linspace(0, 1, max(2, frames_per_lap // 4) + 2)[1:-1]
    bridge = inward[-1] + turn[:, None] * (outward[0] - inward[-1])
    last = inward_rotations[-1, :, 2]
    start_yaw = np.arctan2(last[2], last[0])
    delta = (yaw[0] - start_yaw + np.pi) % (2 * np.pi) - np.pi
    yaw = np.r_[start_yaw + turn * delta, yaw]
    pitch = np.r_[np.arcsin(last[1]) + turn * (pitch[0] - np.arcsin(last[1])), pitch]
    forward = np.column_stack((np.cos(pitch) * np.cos(yaw), np.sin(pitch), np.cos(pitch) * np.sin(yaw)))
    return np.vstack((inward, bridge, outward)), np.concatenate((inward_rotations, _camera_rotations(forward)))


def _yaw_pitch(rotations):
    forward = rotations[:, :, 2]
    return np.arctan2(forward[:, 2], forward[:, 0]), np.arcsin(np.clip(forward[:, 1], -1, 1))


def joined_walk(first, second, frames):
    """Two walks one after the other, with `frames` in between that walk from the end of the first
    to the start of the second while turning, so the turn's views overlap both."""
    (c1, r1), (c2, r2) = first, second
    (yaw1, pitch1), (yaw2, pitch2) = _yaw_pitch(r1[-1:]), _yaw_pitch(r2[:1])
    turn = np.linspace(0, 1, frames + 2)[1:-1]
    delta = (yaw2[0] - yaw1[0] + np.pi) % (2 * np.pi) - np.pi
    yaw, pitch = yaw1[0] + turn * delta, pitch1[0] + turn * (pitch2[0] - pitch1[0])
    forward = np.column_stack((np.cos(pitch) * np.cos(yaw), np.sin(pitch), np.cos(pitch) * np.sin(yaw)))
    bridge = c1[-1] + turn[:, None] * (c2[0] - c1[-1])
    return np.vstack((c1, bridge, c2)), np.concatenate((r1, _camera_rotations(forward), r2))


def inward_lap_poses(centre, radii, height, target_radii, target_height, num_frames, lead=0.35):
    """A lap near the walls looking in across the room, at the floor and furniture on the far side
    of the middle (seminar_furniture_poses, for any room)."""
    angle = np.linspace(0, 2 * np.pi, num_frames, endpoint=False)
    cx, cz = centre
    centers = np.column_stack((cx + radii[0] * np.cos(angle), height + 0.12 * np.sin(3 * angle), cz + radii[1] * np.sin(angle)))
    targets = np.column_stack((cx - target_radii[0] * np.cos(angle + lead), np.full_like(angle, target_height),
                               cz - target_radii[1] * np.sin(angle + lead)))
    return centers, _camera_rotations(targets - centers)


# The shipped example rooms (reconstruction/demo_rooms.py): a lap near the walls looking in, which
# films the middle of the room, then a turn and the small lap in the middle looking out at the
# walls, as a person scanning a room would walk. `inward`: centre, radii, camera height, the
# radii and height of the points looked at; `outward`: centre, radius, height of the inner lap.
# DEMO_FRAME_COUNT frames per lap, a quarter of that for the turn.
DEMO_WALKS = {
    "seminar-room": {"inward": ((0.0, 0.0), (2.65, 2.05), 1.55, (0.75, 0.65), 0.38), "outward": ((0.0, 0.0), 0.9, 1.55)},
    "lecture-hall": {"inward": ((0.0, 0.1), (4.3, 3.5), 1.7, (1.2, 1.0), 0.4), "outward": ((0.0, -0.4), 1.3, 1.65)},
    "student-lounge": {"inward": ((0.0, 0.0), (2.45, 2.0), 1.5, (0.7, 0.6), 0.35), "outward": ((0.2, -0.6), 0.85, 1.5)},
    "event-tent": {"inward": ((0.0, 0.0), (3.9, 2.65), 1.65, (1.1, 0.8), 0.4), "outward": ((-0.4, 0.0), 1.1, 1.6)},
}


def demo_walk_poses(room, frames_per_lap=DEMO_FRAME_COUNT):
    """The camera walk of a shipped example room, indexed by the frame number."""
    walk = DEMO_WALKS[room]
    inward = inward_lap_poses(*walk["inward"], frames_per_lap)
    outward = circular_camera_poses(*walk["outward"], frames_per_lap)
    return joined_walk(inward, outward, max(2, frames_per_lap // 4))


SEMINAR_WALKS = {
    SEMINAR_FURNITURE_CAPTURE: seminar_furniture_poses,
    "seminar-room-perimeter": seminar_perimeter_poses,
}


def fit_camera_path(scan_dir: Path, centers: np.ndarray):
    """The similarity from a scan's model coordinates to the room's metres: world = s R p + t,
    fitted to where its frames were really taken."""
    cameras = json.loads((scan_dir / "cameras.json").read_text())["cameras"]
    model = np.array([c["position"] for c in cameras])
    truth = np.array([centers[int(c["name"].split("_")[1].split(".")[0])] for c in cameras])
    mm, mt = model.mean(0), truth.mean(0)
    u, sv, vt = np.linalg.svd((truth - mt).T @ (model - mm))
    d = np.diag([1, 1, np.sign(np.linalg.det(u @ vt))])
    rotation = u @ d @ vt
    scale = (sv * np.diag(d)).sum() / ((model - mm) ** 2).sum()
    return scale, rotation, mt - scale * rotation @ mm
