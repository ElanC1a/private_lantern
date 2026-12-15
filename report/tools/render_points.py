"""Offscreen render of a real AR reconstruction (points.ply with error and tier), coloured by
photo colour and by tier. Usage: python tools/render_points.py <points.ply> <out-prefix> [yaw] [pitch]"""
import sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

path, out = sys.argv[1], sys.argv[2]
yaw = float(sys.argv[3]) if len(sys.argv) > 3 else 35.0
pitch = float(sys.argv[4]) if len(sys.argv) > 4 else 38.0
with open(path, "rb") as f:
    n = 0
    while True:
        line = f.readline()
        if line.startswith(b"element vertex"):
            n = int(line.split()[-1])
        if line.startswith(b"end_header"):
            break
    dt = np.dtype([("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("nx", "<f4"), ("ny", "<f4"), ("nz", "<f4"),
                   ("r", "u1"), ("g", "u1"), ("b", "u1"), ("err", "<f4"), ("tier", "u1")])
    v = np.frombuffer(f.read(n * dt.itemsize), dtype=dt, count=n)
P = np.stack([v["x"], v["y"], v["z"]], 1).astype(float)
rgb = np.stack([v["r"], v["g"], v["b"]], 1) / 255.0
tier = v["tier"]
# drop the ceiling so the room reads from above: keep points below the 90th height percentile
keep = P[:, 1] < np.percentile(P[:, 1], 88)
P, rgb, tier = P[keep], rgb[keep], tier[keep]
P -= np.median(P, 0)
a, b = np.radians(yaw), np.radians(pitch)
Ry = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
Rx = np.array([[1, 0, 0], [0, np.cos(b), -np.sin(b)], [0, np.sin(b), np.cos(b)]])
Q = P @ Ry.T @ Rx.T
order = np.argsort(Q[:, 2])          # far first (painter's order)
Q, rgb, tier = Q[order], rgb[order], tier[order]
TIER = np.array([[0.337, 0.706, 0.914], [0.902, 0.624, 0.0], [0.8, 0.475, 0.655]])  # Okabe-Ito sky blue, orange, reddish purple  # core, gap, last resort
for name, col in [("rgb", rgb), ("tiers", TIER[tier])]:
    fig = plt.figure(figsize=(8, 5.2), dpi=300)
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_axis_off(); fig.patch.set_facecolor("#15161a")
    size = np.where(tier == 0, 0.5, 0.9) if name == "tiers" else 0.6
    ax.scatter(Q[:, 0], Q[:, 1], s=size, c=col, linewidths=0, rasterized=True)
    ax.set_aspect("equal")
    lo, hi = np.percentile(Q[:, :2], 0.5, 0), np.percentile(Q[:, :2], 99.5, 0)
    pad = (hi - lo) * 0.03
    ax.set_xlim(lo[0] - pad[0], hi[0] + pad[0]); ax.set_ylim(lo[1] - pad[1], hi[1] + pad[1])
    fig.savefig(f"{out}-{name}.png", dpi=300, facecolor="#15161a")
    plt.close(fig)
print(len(P), np.bincount(tier))
