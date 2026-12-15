"""Charts for the report and poster, from numbers documented in the repository (see README.md).
Run: PYTHONPATH=<matplotlib> python tools/charts.py  (writes paper/figures/chart-*.pdf)"""
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parents[1] / "paper" / "figures"
INK, MUTED, GRID = "#1f1f1e", "#6b6b66", "#e4e3de"
BLUE, AMBER, PINK = "#0072B2", "#E69F00", "#CC79A7"   # Okabe-Ito, validated (dataviz validator)
OFF = "#8a897f"
plt.rcParams.update({
    "pdf.use14corefonts": True, "font.family": "sans-serif", "font.sans-serif": ["Helvetica"],
    "font.size": 8, "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED,
    "ytick.color": MUTED, "axes.linewidth": 0.6, "xtick.major.width": 0.6, "ytick.major.width": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "text.color": INK,
})

def save(fig, name):
    fig.savefig(OUT / f"{name}.pdf", bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)

# 1. ICP iteration cap vs false alarms (TODO.md at 871749d, 4 Dec 2026; four exported demo pairs,
#    point-to-point ICP; "at 60 and 150 the counts were the same as at 100").
fig, ax = plt.subplots(figsize=(3.3, 1.55))
its, fa = [35, 60, 100, 150], [179, 19, 19, 19]
cols = [OFF, OFF, BLUE, OFF]
bars = ax.bar([str(i) for i in its], fa, color=cols, width=0.6)
for b_, v in zip(bars, fa):
    ax.text(b_.get_x() + b_.get_width() / 2, v + 4, str(v), ha="center", va="bottom", fontsize=8, color=INK)
ax.set_ylabel("false alarms (4 rooms)")
ax.set_xlabel("ICP iteration cap")
ax.set_ylim(0, 205)
ax.yaxis.grid(True, color=GRID, lw=0.5); ax.set_axisbelow(True)
ax.text(1.0, 0.97, "alignment time\n3.1–3.8 s at 35\n7.0–8.3 s at 100", transform=ax.transAxes, ha="right", va="top", fontsize=6.5, color=MUTED)
save(fig, "chart-icp-iterations")

# 2. Injected-change benchmark, before -> after the !93/!105/!107 changes (development history) (synthetic_moves.py, 8 Dec 2026, k = 3, 1,260 cases).
rows = [("Changes found (1,020)", 68.5, 79.4), ("Moves reported as moved (571)", 51.7, 72.3),
        ("Moves with a 30% ghost (34)", 0.0, 61.8), ("Moves into gap fill (32)", 0.0, 15.6)]
fig, ax = plt.subplots(figsize=(3.3, 1.45))
for i, (lab, a, b) in enumerate(rows):
    y = len(rows) - 1 - i
    ax.plot([a, b], [y, y], color=GRID, lw=2.2, solid_capstyle="round", zorder=1)
    ax.scatter([a], [y], s=22, facecolor="white", edgecolor=OFF, lw=1.2, zorder=2)
    ax.scatter([b], [y], s=26, color=BLUE, zorder=3)
    ax.text(b + 2, y, f"{b:.1f}%", va="center", fontsize=7, color=INK)
    ax.text(a - 2, y, f"{a:.1f}%", va="center", ha="right", fontsize=7, color=MUTED) if a > 10 else None
ax.set_yticks(range(len(rows))); ax.set_yticklabels([r[0] for r in rows][::-1], fontsize=7, color=INK)
ax.set_xlim(-3, 100); ax.set_xlabel("share of injected cases (%)")
ax.xaxis.grid(True, color=GRID, lw=0.5); ax.set_axisbelow(True)
ax.tick_params(axis="y", length=0)
ax.scatter([], [], s=22, facecolor="white", edgecolor=OFF, lw=1.2, label="before MR !105")
ax.scatter([], [], s=26, color=BLUE, label="after MR !105")
ax.legend(loc="lower right", fontsize=6.5, frameon=False, handletextpad=0.2, borderaxespad=0.1)
save(fig, "chart-benchmark-switches")

# 3. Error multiplier k: recall vs false alarms (synthetic_moves.py, 8 Dec 2026, 885 cases, 4 seeds).
fig, ax = plt.subplots(figsize=(3.3, 1.45))
pts = [("off", 41.0, 65.0), ("k = 3", 17.8, 65.8), ("k = 4", 5.8, 62.5), ("k = 5", 0.5, 57.6)]
ax.plot([p[1] for p in pts], [p[2] for p in pts], color=GRID, lw=1.6, zorder=1)
for lab, x, y in pts:
    sel = lab == "k = 3"
    ax.scatter([x], [y], s=30 if sel else 20, color=BLUE if sel else OFF, zorder=2)
    ax.annotate(f"{lab}\n{x:g} FA, {y:g}%", (x, y), xytext=(0, 7) if lab != "k = 5" else (8, -3), textcoords="offset points",
                ha="center" if lab != "k = 5" else "left", fontsize=6.5, color=INK if sel else MUTED)
ax.set_xlabel("false alarms on an unchanged desk copy")
ax.set_ylabel("changes found (%)")
ax.set_xlim(-4, 46); ax.set_ylim(54, 70)
ax.grid(True, color=GRID, lw=0.5); ax.set_axisbelow(True)
save(fig, "chart-error-multiplier")

# 4. Depth calibration (backend/reconstruction/README.md, 9 Dec 2026, MR !153, decision 31).
scans = [("desk a", 1.81, 1.81, False), ("desk b", 1.76, 1.71, False), ("seminar room", 3.33, 2.90, True),
         ("office", 5.61, 4.17, True), ("stuz2 a", 6.62, 6.30, False), ("stuz2 b", 5.06, 5.00, False),
         ("8 Dec scan*", 4.55, 4.40, False)]
fig, ax = plt.subplots(figsize=(3.3, 1.75))
for i, (lab, a, b, app) in enumerate(scans):
    y = len(scans) - 1 - i
    ax.plot([a, b], [y, y], color=BLUE if app else GRID, lw=2.0, zorder=1, solid_capstyle="round")
    ax.scatter([a], [y], s=20, facecolor="white", edgecolor=OFF, lw=1.1, zorder=2)
    ax.scatter([b], [y], s=24, color=BLUE if app else OFF, zorder=3)
    ax.text(max(a, b) + 0.3, y, ("applied: " if app else "kept raw: ") + f"{a:.2f} to {b:.2f}%", va="center",
            fontsize=6.3, color=INK if app else MUTED)
ax.set_yticks(range(len(scans))); ax.set_yticklabels([s[0] for s in scans][::-1], fontsize=7, color=INK)
ax.tick_params(axis="y", length=0)
ax.set_xlim(1, 10.2); ax.set_xlabel("held-out median relative depth error (%)")
ax.xaxis.grid(True, color=GRID, lw=0.5); ax.set_axisbelow(True)
save(fig, "chart-depth-calibration")

# ---------------------------------------------------------------------------------------------
# Poster variants: drawn small with 8 pt text so that, placed at their size on the A0 poster
# (about 2.4x), every label is about 19 pt. Same numbers as above.
def poster_icp():
    fig, ax = plt.subplots(figsize=(2.2, 1.3))
    bars = ax.bar([str(i) for i in its], fa, color=cols, width=0.62)
    for b_, v in zip(bars, fa):
        ax.text(b_.get_x() + b_.get_width() / 2, v + 4, str(v), ha="center", va="bottom", fontsize=8, color=INK)
    ax.set_ylabel("false alarms"); ax.set_xlabel("ICP iteration cap")
    ax.set_ylim(0, 215); ax.set_yticks([0, 100, 200])
    ax.yaxis.grid(True, color=GRID, lw=0.5); ax.set_axisbelow(True)
    save(fig, "chart-icp-iterations-poster")

def poster_bench():
    short = [("changes found", 68.5, 79.4), ("moves as moves", 51.7, 72.3), ("30% ghost moves", 0.0, 61.8), ("into gap fill", 0.0, 15.6)]
    fig, ax = plt.subplots(figsize=(3.2, 1.6))
    for i, (lab, a, b) in enumerate(short):
        y = len(short) - 1 - i
        ax.plot([a, b], [y, y], color=GRID, lw=2.4, solid_capstyle="round", zorder=1)
        ax.scatter([a], [y], s=24, facecolor="white", edgecolor=OFF, lw=1.2, zorder=2)
        ax.scatter([b], [y], s=28, color=BLUE, zorder=3)
        ax.text(b + 3, y, f"{b:.0f}%", va="center", fontsize=8, color=INK)
    ax.set_yticks(range(len(short))); ax.set_yticklabels([r[0] for r in short][::-1], fontsize=8, color=INK)
    ax.set_xlim(-3, 100); ax.set_xticks([0, 50, 100]); ax.set_xlabel("share of injected cases (%)")
    ax.xaxis.grid(True, color=GRID, lw=0.5); ax.set_axisbelow(True); ax.tick_params(axis="y", length=0)
    ax.scatter([], [], s=24, facecolor="white", edgecolor=OFF, lw=1.2, label="before")
    ax.scatter([], [], s=28, color=BLUE, label="after")
    ax.legend(loc="lower right", fontsize=8, frameon=False, handletextpad=0.1, borderaxespad=0.0)
    save(fig, "chart-benchmark-switches-poster")

def poster_calib():
    fig, ax = plt.subplots(figsize=(2.6, 1.55))
    for i, (lab, a, b, app) in enumerate(scans):
        y = len(scans) - 1 - i
        ax.plot([a, b], [y, y], color=BLUE if app else GRID, lw=2.2, zorder=1, solid_capstyle="round")
        ax.scatter([a], [y], s=20, facecolor="white", edgecolor=OFF, lw=1.1, zorder=2)
        ax.scatter([b], [y], s=24, color=BLUE if app else OFF, zorder=3)
    ax.set_yticks(range(len(scans))); ax.set_yticklabels([s_[0] for s_ in scans][::-1], fontsize=8, color=INK)
    ax.tick_params(axis="y", length=0)
    ax.set_xlim(1, 7.2); ax.set_xticks([2, 4, 6]); ax.set_xlabel("held-out depth error (%)")
    ax.xaxis.grid(True, color=GRID, lw=0.5); ax.set_axisbelow(True)
    ax.scatter([], [], s=24, color=BLUE, label="applied"); ax.scatter([], [], s=24, color=OFF, label="kept raw")
    ax.legend(loc="upper right", fontsize=8, frameon=False, handletextpad=0.1, borderaxespad=0.0)
    save(fig, "chart-depth-calibration-poster")

poster_icp(); poster_bench(); poster_calib()
print("ok")
