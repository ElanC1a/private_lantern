// A room drawn as scanned points: SVG dots on its floor, walls and furniture, seen isometrically
// from the front corner. Shared by the New scan page's background (components/newscan/ScanRoom.jsx)
// and the 404 page's easter egg (pages/NotFound.jsx).
//
// Lengths are in metres: x goes to the right-back, z to the left-back, y up. project() turns a
// point into SVG user units (SCALE per metre); the SVG's viewBox does the rest.

export const SCALE = 40; // viewBox units per metre
export const project = ([x, y, z]) => [(x - z) * 0.866 * SCALE, ((x + z) * 0.5 - y) * SCALE];

// A fixed scatter (the same on every visit), so the dots look scanned rather than ruled.
export function scatter(seed) {
  let s = seed;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s / 2147483647 - 0.5) * 0.03;
  };
}

export function range(a, b, step) {
  const out = [];
  for (let v = a; v <= b + 1e-6; v += step) out.push(v);
  return out;
}

// One SVG path of zero-length strokes with round caps, a dot per point (stroke-linecap: round):
// one element instead of hundreds of circles.
export function cloud(points, seed) {
  const jitter = scatter(seed);
  return points
    .map(([x, y, z]) => {
      const [sx, sy] = project([x + jitter(), y + jitter(), z + jitter()]);
      return `M${sx.toFixed(1)} ${sy.toFixed(1)}h0`;
    })
    .join("");
}

// ---------- furniture, as points ----------
// Small building blocks first: a flat surface, the two kinds of upright face, four legs.
export const flat = (x0, x1, z0, z1, y, sx = 0.1, sz = 0.13) => range(x0, x1, sx).flatMap((x) => range(z0, z1, sz).map((z) => [x, y, z]));
export const faceX = (x, z0, z1, y0, y1, sz = 0.1, sy = 0.14) => range(z0, z1, sz).flatMap((z) => range(y0, y1, sy).map((y) => [x, y, z])); // faces right
export const faceZ = (z, x0, x1, y0, y1, sx = 0.1, sy = 0.14) => range(x0, x1, sx).flatMap((x) => range(y0, y1, sy).map((y) => [x, y, z])); // faces left
export const legs = (x0, x1, z0, z1, top) => [[x0, z0], [x1, z0], [x0, z1], [x1, z1]].flatMap(([x, z]) => range(0.05, top - 0.08, 0.1).map((y) => [x, y, z]));

// A table or desk: its top, a denser front edge, four legs.
export const table = (x0, x1, z0, z1, top) => [...flat(x0, x1, z0, z1, top), ...range(x0, x1, 0.07).map((x) => [x, top - 0.05, z1]), ...legs(x0, x1, z0, z1, top)];
// A chair, its back towards the viewer.
export const chair = (x0, x1, z0, z1, seat = 0.45, back = 0.95) => [...flat(x0, x1, z0, z1, seat, 0.09, 0.11), ...faceZ(z1, x0, x1, seat + 0.1, back, 0.09, 0.1), ...legs(x0, x1, z0, z1, seat)];
// A closed box (a crate, a bin, a sofa's seat): its top and the two sides you can see.
export const box = (x0, x1, z0, z1, h) => [...flat(x0, x1, z0, z1, h), ...faceX(x1, z0, z1, 0.05, h - 0.08), ...faceZ(z1, x0, x1, 0.05, h - 0.08)];
// A shelf against the left wall: its front, with denser boards.
export const shelfLeft = (x1, z0, z1, h) => [...faceX(x1, z0, z1, 0, h, 0.1, 0.15), ...[0.425, 0.85, h].flatMap((y) => range(z0, z1, 0.05).map((z) => [x1, y, z]))];
// A shelf against the back wall.
export const shelfBack = (z1, x0, x1, h) => [...faceZ(z1, x0, x1, 0, h, 0.1, 0.15), ...[0.425, 0.85, h].flatMap((y) => range(x0, x1, 0.05).map((x) => [x, y, z1]))];
// Something tall and thin with a head: a floor lamp, a plant.
export const pole = (x, z, h) => [...range(0.05, h - 0.2, 0.06).map((y) => [x, y, z]), ...flat(x - 0.14, x + 0.14, z - 0.14, z + 0.14, h, 0.07, 0.07), ...flat(x - 0.1, x + 0.1, z - 0.1, z + 0.1, h - 0.14, 0.07, 0.07)];
