import { translate } from "../../i18n";
// The room as the phone has seen it so far, and what to film next: built on the phone from the
// WebXR poses (and depth, when the phone has it), updated every frame, no server involved. Plain
// JavaScript without the DOM, so scripts/bench-xr.mjs can time it in Node.
//
// Three things are kept:
//   - the walked path (for the minimap, and to know where the scan started),
//   - what each keyframe looked at: a few points from its depth map, or without depth the spots
//     defaultDepth ahead of it across its field of view,
//   - a top-down grid of 10 cm cells with the surface points seen there (from depth): tall cells
//     are walls and furniture; cells some uploaded frame's depth hit are "done". A coarser 3D set
//     of the same points (5 cm cubes) is drawn over the camera image (pointsLayer.js), in three
//     states that say what the server will have, least to most visible:
//       amber      only the phone's live depth saw it (MIN_HITS times: one hit is mostly noise);
//                  not in the upload: small and faint,
//       green      the depth of an uploaded frame (keyframe or depth-only) hit it: medium,
//       blue       confirmed (large, opaque, a white ring): uploaded depth from two places at
//                  least MIN_PARALLAX apart, each within CONFIRM_RANGE, hit it: two independent
//                  readings and poses agree on the same cube. Per cube only the first such
//                  place is kept, so it stays cheap.
//     When there are MAX_POINTS cubes, the unshown ones go, then the cubes neither near the
//     phone (KEEP_NEAR) nor hit by its depth lately (KEEP_RECENT) are thinned evenly instead of
//     whole areas deleted: per COARSE cell (10 cm, then 20, 50, 100 cm while still too many,
//     farthest cells first) only one cube stays, the one in the highest state (blue, green,
//     amber). So every part of the room keeps at least a sparse dot, what the phone looks at now
//     keeps every cube, and new depth always adds dots (filming a thinned part again fills it in).
//
// Coverage, with WebXR's wall planes (plane detection, setPlanes) when the phone finds enough of
// them: each wall is cut into WALL_BIN strips; a strip is filmed once at least MIN_VIEWS
// keyframes looked at it from places at least MIN_PARALLAX apart (the server triangulates from
// two different places, not from turning on the spot). A wall is done when WALL_FILMED_SHARE of
// its strips are; the room is complete when every wall is done and the walls surround the walk
// (SURROUND_SECTORS of the SECTORS directions around it have a wall).
//
// Without planes (phone without plane detection, or switched off): the room is split into
// SECTORS directions around the middle of the walked path, filmed by the same rule from where
// the keyframes looked. `guide` turns either into one instruction: film this wall, turn to the
// next missing one, walk back to the start to close the loop, or done.
//
// `export()` is what the server gets at the end (backend/reconstruction/xr/roommap.py).

export const MAP_DEFAULTS = {
  cell: 0.1, // metres, minimap grid
  voxel: 0.05, // metres, 3D points drawn over the camera
  sectors: 16,
  defaultDepth: 2.5, // metres to what a keyframe shows, without depth
  maxDepth: 5,
  minViews: 2,
  minParallax: 0.3, // metres between the places that filmed a direction (or confirmed a 3D cell)
  wallHeight: 1.2, // metres of points above the floor that make a cell a wall (or tall furniture)
  maxPoints: 80000, // 3D cells kept; past it the ones away from the phone are thinned (makeRoom)
  keepNear: 2.5, // metres around the phone where makeRoom thins nothing...
  keepRecent: 50, // ...nor among the cubes hit by the last this many depth maps (addPoints calls: ~5-10 s)
  coarse: [0.1, 0.2, 0.5, 1.0], // metres, the cells makeRoom thins to, one cube each, finest first
  minHits: 2, // live depth hits before a 3D cell is drawn
  confirmRange: 3, // metres from the phone: farther depth is too noisy to confirm a 5 cm cube with
  loopDistance: 0.8, // metres from the start that count as "back at the start"
  pathStep: 0.1, // metres between stored path points
  wallBin: 0.5, // metres, strips of a wall plane
  minWallLength: 0.5, // shorter vertical planes are furniture sides
  minWallsTotal: 4, // metres of wall planes before guiding by walls
  halfFov: 25, // degrees either side of where a keyframe looks that it films (portrait phone)
  wallFilmedShare: 0.8,
  surroundSectors: 13, // of `sectors`
  maxPolygon: 200, // points per plane sent to the server
};

// States of a 3D cell (the dots over the camera).
const SEEN = 0; // amber
const SENT = 1; // green
const CONFIRMED = 2; // blue

const key3 = (i, j, k) => ((i + 1024) * 2048 + (j + 1024)) * 2048 + (k + 1024);
const key2 = (i, k) => (i + 32768) * 65536 + (k + 32768);
const coarseKey = (x, y, z, size) => key3(Math.floor(x / size), Math.floor(y / size), Math.floor(z / size));

export function createRoomMap(options = {}) {
  const o = { ...MAP_DEFAULTS, ...options };
  const cells = new Map(); // key2 → { i, k, minY, maxY, filmed }
  const voxels = new Map(); // key3 → { x, y, z, hits, state, fx, fy, fz (first uploading place within confirmRange, or NaN), last (depth map that hit it last) }
  const views = []; // per keyframe: { position, targets: [[x, z], ...] }
  const path = [];
  const planes = new Map(); // id → { orientation, polygon (flat world xyz) }
  let wallCache = null;
  let coverageCache = null; // { key, value }
  let floorY = Infinity;
  let here = [0, 0, 0]; // the phone, for making room among the 3D cells
  let depthMaps = 0; // addPoints calls so far: makeRoom keeps what the latest ones hit
  let loopClosed = false;
  let version = 0; // bumps when the points change, so the overlay re-uploads them
  const shownCount = [0, 0, 0]; // 3D cells drawn, per state: points() lays each state's run out from them
  const confirmRange2 = o.confirmRange ** 2;
  const keepNear2 = o.keepNear ** 2;
  const minParallax2 = o.minParallax ** 2;

  // A surface point; `from`: where the phone was for an uploaded frame's depth, null for live depth.
  function addPoint(x, y, z, from) {
    floorY = Math.min(floorY, y);
    const i = Math.floor(x / o.cell);
    const k = Math.floor(z / o.cell);
    const c2 = key2(i, k);
    let cell = cells.get(c2);
    if (!cell) cells.set(c2, (cell = { i, k, minY: y, maxY: y, filmed: false }));
    cell.minY = Math.min(cell.minY, y);
    cell.maxY = Math.max(cell.maxY, y);
    if (from) cell.filmed = true;

    const c3 = key3(Math.floor(x / o.voxel), Math.floor(y / o.voxel), Math.floor(z / o.voxel));
    let voxel = voxels.get(c3);
    if (!voxel) {
      if (voxels.size >= o.maxPoints) makeRoom();
      voxel = { x, y, z, hits: 0, state: SEEN, fx: NaN, fy: NaN, fz: NaN, last: 0 };
      voxels.set(c3, voxel);
    }
    voxel.hits++;
    voxel.last = depthMaps;
    if (voxel.hits === o.minHits && voxel.state === SEEN) {
      shownCount[SEEN]++;
      version++;
    }
    if (!from || voxel.state === CONFIRMED) return;
    if (voxel.state === SEEN) {
      if (voxel.hits >= o.minHits) shownCount[SEEN]--;
      shownCount[SENT]++;
      voxel.state = SENT;
      version++;
    }
    const [px, py, pz] = from;
    if ((x - px) ** 2 + (y - py) ** 2 + (z - pz) ** 2 > confirmRange2) return;
    if (Number.isNaN(voxel.fx)) {
      voxel.fx = px;
      voxel.fy = py;
      voxel.fz = pz;
    } else if ((voxel.fx - px) ** 2 + (voxel.fy - py) ** 2 + (voxel.fz - pz) ** 2 >= minParallax2) {
      voxel.state = CONFIRMED;
      shownCount[SENT]--;
      shownCount[CONFIRMED]++;
      version++;
    }
  }

  const shown = (v) => v.state !== SEEN || v.hits >= o.minHits;

  // Down to 3/4 of maxPoints: first the cells not shown yet (seen once: noise, mostly), then the
  // cubes away from the phone and not hit lately thinned to one per coarse cell, the finest
  // coarse size that is enough, farthest cells first; only if that is still too many, what is
  // kept around the phone shrinks. Runs once per maxPoints / 4 new cubes; a few passes over them.
  function makeRoom() {
    const keep = Math.floor(o.maxPoints * 0.75);
    for (const [k, v] of voxels) if (!shown(v)) voxels.delete(k);
    for (let near2 = keepNear2, recent = o.keepRecent; voxels.size > keep; near2 /= 4, recent = Math.floor(recent / 2)) {
      for (let level = 0; level < o.coarse.length && voxels.size > keep; level++) thin(o.coarse[level], near2, depthMaps - recent, keep);
      if (near2 < 1e-4 && !recent) break; // one cube per coarsest cell everywhere: cannot be fewer
    }
    version++;
  }

  // One cube per `size` cell among the cubes farther than sqrt(near2) from the phone and last hit
  // before depth map `since`, the farthest first, until `keep` are left. The one that stays has
  // the highest state (then the most hits).
  function thin(size, near2, since, keep) {
    const best = new Map(); // coarse cell → { k, v, d2 } of the cube that stays
    const others = []; // { k, v, d2 } of the rest
    for (const [k, v] of voxels) {
      const d2 = (v.x - here[0]) ** 2 + (v.y - here[1]) ** 2 + (v.z - here[2]) ** 2;
      if (v.last >= since || d2 <= near2) continue;
      const g = coarseKey(v.x, v.y, v.z, size);
      const b = best.get(g);
      if (!b) best.set(g, { k, v, d2 });
      else if (v.state > b.v.state || (v.state === b.v.state && v.hits > b.v.hits)) {
        others.push(b);
        best.set(g, { k, v, d2 });
      } else others.push({ k, v, d2 });
    }
    others.sort((a, b) => b.d2 - a.d2);
    for (let i = 0; i < others.length && voxels.size > keep; i++) {
      voxels.delete(others[i].k);
      shownCount[others[i].v.state]--; // only shown cells are left here
    }
  }

  return {
    /** Where the phone is now (every frame). */
    addPose(position) {
      here = position;
      const lastPoint = path[path.length - 1];
      if (!lastPoint || Math.hypot(position[0] - lastPoint[0], position[2] - lastPoint[2]) >= o.pathStep) path.push(position.slice());
      const atStart = path.length > 1 && Math.hypot(position[0] - path[0][0], position[2] - path[0][2]) < o.loopDistance;
      if (!loopClosed && atStart && pathLength() > 4 * o.loopDistance && coverage().complete) {
        loopClosed = true;
      }
    },

    /** Surface points (flat [x, y, z, ...] in the WebXR world) from a depth map. `from`: for an
     * uploaded frame's depth (keyframe or depth-only), where the phone was ([x, y, z]); null for
     * the live depth. */
    addPoints(points, from = null) {
      depthMaps++;
      for (let p = 0; p + 2 < points.length; p += 3) addPoint(points[p], points[p + 1], points[p + 2], from);
    },

    /** A new keyframe: its pose ({ position, forward }) and, with depth, a few of its surface points (flat xyz). */
    addKeyframe(pose, points = null) {
      const targets = [];
      if (points && points.length >= 3) {
        const step = Math.max(1, Math.floor(points.length / 3 / 9)) * 3; // about 9 of them
        for (let p = 0; p + 2 < points.length; p += step) targets.push([points[p], points[p + 2]]);
      } else {
        const [x, , z] = pose.position;
        const heading = Math.atan2(pose.forward[0], pose.forward[2]);
        for (const off of [-0.45, -0.22, 0, 0.22, 0.45]) {
          // across a phone camera's ~65° field of view
          targets.push([x + Math.sin(heading + off) * o.defaultDepth, z + Math.cos(heading + off) * o.defaultDepth]);
        }
      }
      views.push({ position: pose.position.slice(), forward: pose.forward.slice(), targets });
    },

    /** WebXR's detected planes ([{ id, orientation, polygon }], see xrSession.js), replacing the last set. */
    setPlanes(list) {
      planes.clear();
      for (const p of list) planes.set(p.id, p);
      wallCache = null;
      coverageCache = null;
    },

    /** The map for the server: cells, planes, walls with their filmed strips, the path. */
    export() {
      const r = (v) => Math.round(v * 1000) / 1000;
      const cov = coverage();
      return {
        version: 1,
        cell: o.cell,
        floor_y: Number.isFinite(floorY) ? r(floorY) : null,
        cells: [...cells.values()].map((c) => [c.i, c.k, r(c.minY), r(c.maxY), c.filmed ? 1 : 0]),
        planes: [...planes.values()].map((p) => ({ orientation: p.orientation, polygon: polygonPoints(p.polygon, o.maxPolygon).map((q) => q.map(r)) })),
        walls: cov.mode === "walls" ? cov.walls.map((w) => ({ a: w.a.map(r), b: w.b.map(r), filmed: w.filmed.map((f) => (f ? 1 : 0)) })) : [],
        path: path.map((p) => p.map(r)),
      };
    },

    coverage,

    /** One instruction for where the phone looks now ({ position, forward }). */
    guide(pose) {
      if (views.length < 3) return { code: "start", message: translate("recording.hint.start"), level: "info" };
      const cov = coverage();
      if (cov.complete) {
        if (loopClosed) return { code: "complete", message: translate("recording.hint.complete"), level: "ok" };
        return { code: "close_loop", message: translate("recording.hint.closeLoop"), level: "info" };
      }
      if (cov.mode === "walls") return guideByWalls(pose, cov);
      const here = sectorOf(cov.centre, target(pose, cov.radius));
      if (!cov.sectors[here]) return { code: "film_here", message: translate("recording.hint.filmSide"), level: "info", sector: here };
      const n = cov.sectors.length;
      for (let step = 1; step <= n / 2; step++) {
        for (const s of [(here + step) % n, (here - step + n) % n]) {
          if (cov.sectors[s]) continue;
          const angle = turnTowards(pose, sectorPoint(cov, s));
          return angle > 0
            ? { code: "turn_right", message: translate("recording.hint.turnRightSide"), level: "info", sector: s, turn: angle }
            : { code: "turn_left", message: translate("recording.hint.turnLeftSide"), level: "info", sector: s, turn: angle };
        }
      }
      return null;
    },

    /** What the minimap draws. */
    snapshot() {
      const cov = coverage();
      const wallY = floorY + o.wallHeight;
      const drawn = [];
      for (const c of cells.values()) drawn.push({ x: (c.i + 0.5) * o.cell, z: (c.k + 0.5) * o.cell, wall: c.maxY > wallY, filmed: c.filmed });
      return { cells: drawn, cell: o.cell, path, views, coverage: cov, start: path[0] ?? null, mode: cov.mode };
    },

    /** Flat xyz and states (0 amber: only seen, 1 green: in the upload, 2 blue: confirmed) of the
     * 3D points, and a version that changes when they do. In the order amber, green, blue: the
     * overlay draws them in one call in this order, so where dots overlap blue is on top and
     * amber underneath. Still one pass: the counts per state say where each state's run starts. */
    points() {
      const [seen, sent, confirmed] = shownCount;
      const n = seen + sent + confirmed;
      const xyz = new Float32Array(n * 3);
      const state = new Uint8Array(n);
      state.fill(SENT, seen, seen + sent);
      state.fill(CONFIRMED, seen + sent);
      const next = [0, seen, seen + sent]; // per state, where its next point goes
      for (const v of voxels.values()) {
        if (!shown(v)) continue;
        const at = 3 * next[v.state]++;
        xyz[at] = v.x;
        xyz[at + 1] = v.y;
        xyz[at + 2] = v.z;
      }
      return { xyz, state, version };
    },

    get version() {
      return version;
    },
  };

  function pathLength() {
    let total = 0;
    for (let i = 1; i < path.length; i++) total += Math.hypot(path[i][0] - path[i - 1][0], path[i][2] - path[i - 1][2]);
    return total;
  }

  function pathCentre() {
    const centre = [0, 0];
    for (const p of path) {
      centre[0] += p[0] / (path.length || 1);
      centre[1] += p[2] / (path.length || 1);
    }
    return centre;
  }

  // Walls or directions: recomputed only when keyframes, planes or the path changed.
  function coverage() {
    const key = `${views.length}/${path.length}`;
    if (coverageCache?.key === key) return coverageCache.value;
    const ws = walls();
    const total = ws.reduce((sum, w) => sum + w.length, 0);
    const value = ws.length >= 2 && total >= o.minWallsTotal ? wallCoverage(ws) : sectorCoverage();
    coverageCache = { key, value };
    return value;
  }

  // Vertical planes as walls seen from above: the segment between the polygon's extremes along
  // its main direction, cut into strips.
  function walls() {
    if (wallCache) return wallCache;
    wallCache = [];
    for (const p of planes.values()) {
      if (p.orientation !== "vertical" || p.polygon.length < 6) continue;
      const n = p.polygon.length / 3;
      let mx = 0;
      let mz = 0;
      for (let i = 0; i < n; i++) {
        mx += p.polygon[3 * i] / n;
        mz += p.polygon[3 * i + 2] / n;
      }
      let sxx = 0;
      let sxz = 0;
      let szz = 0;
      for (let i = 0; i < n; i++) {
        const x = p.polygon[3 * i] - mx;
        const z = p.polygon[3 * i + 2] - mz;
        sxx += x * x;
        sxz += x * z;
        szz += z * z;
      }
      const angle = 0.5 * Math.atan2(2 * sxz, sxx - szz);
      const dx = Math.cos(angle);
      const dz = Math.sin(angle);
      let lo = Infinity;
      let hi = -Infinity;
      for (let i = 0; i < n; i++) {
        const t = (p.polygon[3 * i] - mx) * dx + (p.polygon[3 * i + 2] - mz) * dz;
        lo = Math.min(lo, t);
        hi = Math.max(hi, t);
      }
      const length = hi - lo;
      if (length < o.minWallLength) continue;
      const count = Math.max(1, Math.round(length / o.wallBin));
      const bins = [];
      for (let b = 0; b < count; b++) {
        const t = lo + ((b + 0.5) / count) * length;
        bins.push([mx + t * dx, mz + t * dz]);
      }
      wallCache.push({ id: p.id, a: [mx + lo * dx, mz + lo * dz], b: [mx + hi * dx, mz + hi * dz], length, bins });
    }
    return wallCache;
  }

  // Did this keyframe film this spot ([x, z]) of a wall? In front of it, within its field of view.
  function sees(view, spot) {
    const dx = spot[0] - view.position[0];
    const dz = spot[1] - view.position[2];
    const d = Math.hypot(dx, dz);
    const flat = Math.hypot(view.forward[0], view.forward[2]);
    if (d < 0.3 || d > o.maxDepth || flat < 0.5) return false; // too close, too far, or looking at the floor or ceiling
    return (dx * view.forward[0] + dz * view.forward[2]) / (d * flat) >= Math.cos((o.halfFov * Math.PI) / 180);
  }

  function wallCoverage(ws) {
    const centre = pathCentre();
    const around = new Array(o.sectors).fill(false);
    const distances = [];
    let done = 0;
    const out = ws.map((w) => {
      const filmed = w.bins.map((spot) => {
        around[sectorOf(centre, spot)] = true;
        distances.push(Math.hypot(spot[0] - centre[0], spot[1] - centre[1]));
        const places = [];
        for (const v of views) if (sees(v, spot)) places.push(v.position);
        return places.length >= o.minViews && spread(places) >= o.minParallax;
      });
      const wallDone = filmed.filter(Boolean).length >= o.wallFilmedShare * filmed.length;
      if (wallDone) done++;
      return { id: w.id, a: w.a, b: w.b, bins: w.bins, filmed, done: wallDone };
    });
    const surrounded = around.filter(Boolean).length >= o.surroundSectors;
    return {
      mode: "walls",
      walls: out,
      sectors: around,
      surrounded,
      filmed: done,
      total: out.length,
      complete: surrounded && done === out.length,
      centre,
      radius: median(distances) ?? o.defaultDepth,
    };
  }

  // One instruction from the walls: film the one in view, turn to the nearest unfilmed strip, or
  // look for walls not on the map yet.
  function guideByWalls(pose, cov) {
    const view = { position: pose.position, forward: pose.forward };
    let inView = null;
    let nearest = Infinity;
    cov.walls.forEach((w, i) =>
      w.bins.forEach((spot) => {
        const d = Math.hypot(spot[0] - pose.position[0], spot[1] - pose.position[2]);
        if (sees(view, spot) && d < nearest) {
          nearest = d;
          inView = i;
        }
      })
    );
    if (inView != null && !cov.walls[inView].done) return { code: "film_wall", message: translate("recording.hint.filmWall"), level: "info", wall: inView };
    let best = null;
    cov.walls.forEach((w, i) => {
      if (w.done) return;
      w.bins.forEach((spot, b) => {
        if (w.filmed[b]) return;
        const angle = turnTowards(pose, spot);
        if (!best || Math.abs(angle) < Math.abs(best.angle)) best = { angle, wall: i };
      });
    });
    if (best) {
      const side = best.angle > 0 ? "right" : "left";
      return { code: `turn_${side}`, message: translate(side === "right" ? "recording.hint.turnRightWall" : "recording.hint.turnLeftWall"), level: "info", wall: best.wall, turn: best.angle };
    }
    // Every wall found is filmed, but they do not surround the walk yet: turn to the nearest gap.
    let gap = null;
    cov.sectors.forEach((has, s) => {
      if (has) return;
      const angle = turnTowards(pose, sectorPoint(cov, s));
      if (gap == null || Math.abs(angle) < Math.abs(gap)) gap = angle;
    });
    if (gap == null) return null;
    return { code: "find_wall", message: translate(gap > 0 ? "recording.hint.findWallRight" : "recording.hint.findWallLeft"), level: "info", turn: gap };
  }

  // Which directions are filmed, around the middle of the walk (without wall planes).
  function sectorCoverage() {
    const n = o.sectors;
    const centre = pathCentre();
    const seenFrom = Array.from({ length: n }, () => []);
    const distances = [];
    for (const view of views) {
      const hit = new Set();
      for (const t of view.targets) {
        hit.add(sectorOf(centre, t));
        distances.push(Math.hypot(t[0] - centre[0], t[1] - centre[1]));
      }
      for (const s of hit) seenFrom[s].push(view.position);
    }
    const sectors = seenFrom.map((places) => places.length >= o.minViews && spread(places) >= o.minParallax);
    const filmed = sectors.filter(Boolean).length;
    return { mode: "sectors", sectors, filmed, total: n, complete: filmed === n, centre, radius: median(distances) ?? o.defaultDepth };
  }

  function sectorOf(centre, point) {
    const angle = Math.atan2(point[0] - centre[0], -(point[1] - centre[1])); // 0 towards -z, clockwise seen from above
    return Math.min(o.sectors - 1, Math.floor(((angle + Math.PI) / (2 * Math.PI)) * o.sectors));
  }

  function sectorPoint(cov, s) {
    const angle = ((s + 0.5) / o.sectors) * 2 * Math.PI - Math.PI;
    return [cov.centre[0] + Math.sin(angle) * cov.radius, cov.centre[1] - Math.cos(angle) * cov.radius];
  }

  function target(pose, distance) {
    const [fx, , fz] = pose.forward;
    const flat = Math.hypot(fx, fz) || 1;
    return [pose.position[0] + (fx / flat) * distance, pose.position[2] + (fz / flat) * distance];
  }
}

// Signed horizontal angle (degrees) from where the phone looks to `point` ([x, z]); positive = to the right.
export function turnTowards(pose, point) {
  const yaw = (x, z) => Math.atan2(x, -z);
  let d = yaw(point[0] - pose.position[0], point[1] - pose.position[2]) - yaw(pose.forward[0], pose.forward[2]);
  while (d > Math.PI) d -= 2 * Math.PI;
  while (d < -Math.PI) d += 2 * Math.PI;
  return (d * 180) / Math.PI;
}

// [[x, y, z], ...] of a flat polygon, at most `max` of them (every k-th).
function polygonPoints(flat, max) {
  const n = flat.length / 3;
  const step = Math.max(1, Math.ceil(n / max));
  const out = [];
  for (let i = 0; i < n; i += step) out.push([flat[3 * i], flat[3 * i + 1], flat[3 * i + 2]]);
  return out;
}

// Largest distance of the places from their first one (enough to tell "one spot" from "walked").
function spread(places) {
  let best = 0;
  for (const p of places) best = Math.max(best, Math.hypot(p[0] - places[0][0], p[2] - places[0][2]));
  return best;
}

function median(values) {
  if (!values.length) return null;
  const s = [...values].sort((a, b) => a - b);
  return s[s.length >> 1];
}
