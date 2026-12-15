import { useState } from "react";
import { Link, useLocation } from "react-router";
import { box, chair, cloud, faceX, faceZ, flat, legs, pole, project, range, shelfBack, shelfLeft, table } from "../components/room/pointRoom";
import { CHANGE_COLORS } from "../components/viewer/changeColors";
import { useT } from "../i18n";
import { usePageTitle } from "../utils/page";
import "./NotFound.css";

export default function NotFound() {
  const t = useT();
  usePageTitle(t("notfound.pageTitle"), { noindex: true });
  const { pathname } = useLocation();
  return (
    <div className="not-found">
      <h1>{t("notfound.title")}</h1>
      <p className="muted">
        {t("notfound.textBefore")}
        <code>{pathname}</code>
        {t("notfound.textAfter")}
      </p>
      <div className="not-found-actions">
        <Link to="/scans" className="button">
          {t("nav.myScans")}
        </Link>
        <Link to="/scan" className="button secondary">
          {t("nav.newScan")}
        </Link>
      </div>
      {/* The easter egg: delete this line, everything below this component and NotFound.css
          (plus its import above) to get the plain 404 back. */}
      <MissingPageReport path={pathname} />
    </div>
  );
}

// ---------- the easter egg: the 404 as a change-detection result, and a small game ----------
// "We compared this room before and after. One thing is missing: the page you were looking for."
// A small point-cloud room drawn as SVG dots, with a Missing marker over the empty spot where
// a sheet of paper (the page) used to lie. The page is somewhere else in the room: every piece of
// furniture has a spot to look at, and each look says whether you are getting warmer. Finding it
// puts a New marker there (in the viewer's colours, changeColors.js). The room is one of ROOMS, a
// different one on every visit, and the page hides in a different place every time.
// Every animation is CSS (NotFound.css).

// ---------- drawing: a room in metres → dots on the screen ----------
// The drawing itself (projection, dots, furniture) is shared: components/room/pointRoom.js.
const SIZE = { w: 3.6, d: 2.8, h: 1.3 }; // every room has the same walls; the furniture differs
const STICK = 0.85; // how far a marker floats above what it marks

// ---------- the rooms ----------
// A piece of furniture: its dots, where its marker stands (`at`), and the words for looking there
// (`where`: a key of i18n/areas/notfound.js; "<where>.start" is the same place at a sentence's start).
// `home` is where the page lay: a rectangle on top of the piece numbered `on` (the dots under it
// are left out, as a hole in the scan). The page never hides at that piece: it would be found
// right under its own Missing marker.
const ROOMS = [
  {
    name: "notfound.room.office",
    home: { x0: 1.85, x1: 2.25, z0: 0.18, z1: 0.62, y: 0.75, on: 0 },
    pieces: [
      { where: "notfound.office.underDesk", dots: table(1.4, 2.8, 0.05, 0.75, 0.75), at: [2.6, 0.75, 0.4] },
      { where: "notfound.office.onChair", dots: chair(1.8, 2.25, 1.05, 1.5), at: [2.02, 0.45, 1.27] },
      { where: "notfound.office.onShelf", dots: shelfLeft(0.4, 1.0, 2.3, 1.2), at: [0.4, 1.2, 1.65] },
      { where: "notfound.office.inBin", dots: box(3.1, 3.4, 0.2, 0.5, 0.35), at: [3.25, 0.35, 0.35] },
    ],
  },
  {
    name: "notfound.room.lounge",
    home: { x0: 1.55, x1: 1.95, z0: 1.4, z1: 1.8, y: 0.35, on: 1 },
    pieces: [
      { where: "notfound.lounge.sofa", dots: [...box(0.9, 2.7, 0.15, 0.8, 0.4), ...faceZ(0.2, 0.9, 2.7, 0.5, 0.85)], at: [2.3, 0.4, 0.5] },
      { where: "notfound.lounge.underCoffeeTable", dots: table(1.3, 2.3, 1.3, 1.9, 0.35), at: [2.15, 0.35, 1.6] },
      { where: "notfound.lounge.behindLamp", dots: pole(3.25, 0.3, 1.2), at: [3.25, 1.2, 0.3] },
      { where: "notfound.lounge.onArmchair", dots: chair(0.2, 0.75, 1.3, 1.85, 0.4, 0.85), at: [0.47, 0.4, 1.57] },
    ],
  },
  {
    name: "notfound.room.meeting",
    home: { x0: 1.7, x1: 2.1, z0: 1.1, z1: 1.5, y: 0.72, on: 0 },
    pieces: [
      { where: "notfound.meeting.underTable", dots: table(1.0, 2.8, 0.9, 1.7, 0.72), at: [2.6, 0.72, 1.3] },
      { where: "notfound.meeting.nearChair", dots: chair(1.2, 1.6, 2.0, 2.4), at: [1.4, 0.45, 2.2] },
      { where: "notfound.meeting.otherChair", dots: chair(2.1, 2.5, 2.0, 2.4), at: [2.3, 0.45, 2.2] },
      { where: "notfound.meeting.behindWhiteboard", dots: faceZ(0.04, 1.1, 2.7, 0.5, 1.15, 0.07, 0.07), at: [1.3, 1.15, 0.04] },
      { where: "notfound.meeting.endChair", dots: chair(3.0, 3.4, 1.1, 1.5), at: [3.2, 0.45, 1.3] },
    ],
  },
  {
    name: "notfound.room.storeroom",
    home: { x0: 0.15, x1: 0.55, z0: 1.55, z1: 1.95, y: 0.8, on: 0 },
    pieces: [
      { where: "notfound.storeroom.underWorkbench", dots: [...flat(0.05, 0.65, 1.2, 2.4, 0.8), ...faceX(0.65, 1.2, 2.4, 0.66, 0.74, 0.07, 0.07), ...legs(0.1, 0.65, 1.2, 2.4, 0.8)], at: [0.35, 0.8, 2.25] },
      { where: "notfound.storeroom.onShelf", dots: shelfBack(0.4, 0.7, 2.2, 1.2), at: [1.45, 1.2, 0.4] },
      { where: "notfound.storeroom.bigCrate", dots: box(2.6, 3.2, 0.3, 0.9, 0.5), at: [2.9, 0.5, 0.6] },
      { where: "notfound.storeroom.smallCrate", dots: box(2.5, 2.9, 1.5, 1.9, 0.35), at: [2.7, 0.35, 1.7] },
    ],
  },
];

// Everything the page draws for one room: the dots as paths, the page's outline, the markers.
function buildRoom({ name, home, pieces }) {
  const floor = [];
  for (const x of range(0.2, SIZE.w, 0.4)) for (const z of range(0.2, SIZE.d, 0.4)) floor.push([x, 0, z]);

  const walls = [];
  for (const y of range(0.1, SIZE.h, 0.2)) {
    for (const x of range(0, SIZE.w, 0.2)) walls.push([x, y, 0]);
    for (const z of range(0.2, SIZE.d, 0.2)) walls.push([0, y, z]);
  }
  // denser edges where the walls meet the floor and each other, so the corner reads
  for (const x of range(0.07, SIZE.w, 0.07)) walls.push([x, 0, 0]);
  for (const z of range(0.07, SIZE.d, 0.07)) walls.push([0, 0, z]);
  for (const y of range(0.07, SIZE.h, 0.07)) walls.push([0, y, 0]);

  // The empty spot is a hole in the scan: no dots where the page lay.
  const onHome = ([x, y, z]) => Math.abs(y - home.y) < 0.01 && x > home.x0 - 0.02 && x < home.x1 + 0.02 && z > home.z0 - 0.02 && z < home.z1 + 0.02;

  const sheet = [[home.x0, home.z0], [home.x1, home.z0], [home.x1, home.z1], [home.x0, home.z1]]
    .map(([x, z]) => project([x, home.y, z]).map((v) => v.toFixed(1)).join(","))
    .join(" ");
  const missingBase = [(home.x0 + home.x1) / 2, home.y, (home.z0 + home.z1) / 2];
  const top = (base) => project([base[0], base[1] + STICK, base[2]]);

  // The drawing's bounds, with room above the markers for their labels.
  const corners = [[0, SIZE.h, 0], [SIZE.w, 0, 0], [0, 0, SIZE.d], [SIZE.w, 0, SIZE.d]].map(project);
  const pad = 12;
  const minX = Math.min(...corners.map((c) => c[0])) - pad;
  const maxX = Math.max(...corners.map((c) => c[0])) + pad;
  const minY = Math.min(...corners.map((c) => c[1]), ...[missingBase, ...pieces.map((p) => p.at)].map((base) => top(base)[1] - 40)) - pad;
  const maxY = Math.max(...corners.map((c) => c[1])) + pad;
  const width = maxX - minX;
  const height = maxY - minY;
  const share = ([sx, sy]) => ({ left: `${(((sx - minX) / width) * 100).toFixed(2)}%`, top: `${(((sy - minY) / height) * 100).toFixed(2)}%` });

  // A marker: its stick in the drawing, and where its head sits as a share of the drawing (the
  // head is HTML laid over the SVG, so it can be a real button).
  const marker = (base) => {
    const [bx, by] = project(base);
    const [tx, ty] = top(base);
    return { stick: { x1: bx, y1: by, x2: tx, y2: ty }, ...share([tx, ty]) };
  };

  return {
    name,
    viewBox: `${minX.toFixed(1)} ${minY.toFixed(1)} ${width.toFixed(1)} ${height.toFixed(1)}`,
    aspect: `${width.toFixed(1)} / ${height.toFixed(1)}`,
    floor: cloud(floor, 11),
    walls: cloud(walls, 23),
    sheet,
    missing: marker(missingBase),
    // per piece: its dots, the place to look at (on the piece itself), and the marker for a find
    pieces: pieces.map((piece, n) => ({ where: piece.where, at: piece.at, dots: cloud(piece.dots.filter((p) => !onHome(p)), 37 + n), spot: share(project(piece.at)), found: marker(piece.at) })),
  };
}

const DRAWINGS = ROOMS.map(buildRoom); // built once, when the page's code loads

// A new game: a room (not the one just played) and the piece the page hides at.
function newGame(not = -1) {
  let room = Math.floor(Math.random() * ROOMS.length);
  if (room === not) room = (room + 1) % ROOMS.length;
  const places = ROOMS[room].pieces.map((_, n) => n).filter((n) => n !== ROOMS[room].home.on);
  return { room, hiding: places[Math.floor(Math.random() * places.length)], looked: [] };
}

const apart = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

function MissingPageReport({ path }) {
  const t = useT();
  // looked: the pieces looked at so far, in order (their numbers); the last one may be the find.
  const [{ room: roomIndex, hiding, looked }, setGame] = useState(newGame);
  const room = DRAWINGS[roomIndex];
  // A place in both forms, for the sentences around it: {where} inside one, {Where} at its start.
  const place = (n) => ({ where: t(room.pieces[n].where), Where: t(`${room.pieces[n].where}.start`) });
  const found = looked.includes(hiding);
  const last = looked.at(-1);

  function look(n) {
    if (found || looked.includes(n)) return;
    setGame((game) => ({ ...game, looked: [...game.looked, n] }));
  }

  // What the last look found. A miss says whether it was nearer to the page than the look before.
  let message = t("notfound.start");
  if (found) {
    message = looked.length === 1 ? t("notfound.foundFirst", place(hiding)) : t("notfound.foundAfter", { ...place(hiding), count: looked.length });
  } else if (last != null) {
    const before = looked.at(-2);
    const far = (n) => apart(room.pieces[n].at, room.pieces[hiding].at);
    const trend = before == null ? "" : far(last) < far(before) ? t("notfound.warmer") : t("notfound.colder");
    message = t("notfound.lookedNothing", place(last)) + trend;
  }

  return (
    <section
      className="nf-report"
      aria-labelledby="nf-report-title"
      style={{ "--nf-missing": CHANGE_COLORS.missing, "--nf-new": CHANGE_COLORS.new }}
    >
      <div className="nf-head">
        <span className="nf-kicker">
          <span aria-hidden="true">{t("notfound.beforeAfter")}</span>
          {t(room.name)}
        </span>
        <h2 id="nf-report-title" className="nf-chip">
          {t("notfound.changes")}<span className="sr-only">:</span> <span className="nf-count">{found ? 2 : 1}</span>
          <span className="sr-only">{t("notfound.found")}</span>
        </h2>
      </div>

      {/* key: a new room is a new element, so the scanning line crosses it again */}
      <div key={roomIndex} className="nf-scene" style={{ aspectRatio: room.aspect }} data-found={found || undefined}>
        <svg className="nf-cloud" viewBox={room.viewBox} aria-hidden="true" focusable="false">
          <path className="nf-dots nf-floor" d={room.floor} />
          <path className="nf-dots nf-walls" d={room.walls} />
          {room.pieces.map((piece, n) => (
            // a piece that was looked at and held nothing fades a little
            <path key={n} className={`nf-dots nf-things${looked.includes(n) && n !== hiding ? " nf-empty" : ""}`} d={piece.dots} />
          ))}
          <polygon className="nf-sheet" points={room.sheet} />
          <line className="nf-stick nf-stick-missing" {...room.missing.stick} />
          {found && <line className="nf-stick nf-stick-new" {...room.pieces[hiding].found.stick} />}
        </svg>
        <span className="nf-sweep" aria-hidden="true" />

        <div className="nf-marker nf-marker-missing" style={{ "--x": room.missing.left, "--y": room.missing.top }} aria-hidden="true">
          <span className="nf-pin" />
          <span className="nf-label">
            <span className="nf-label-path">{path} · {t("change.missingLower")}</span>
          </span>
        </div>

        {/* The places to look: one button on each piece of furniture. One that cannot be used any
            more (looked at, or the page is found) says so (aria-disabled) but keeps its place in
            the Tab order: a real `disabled` would drop the keyboard focus that is on it to the
            page's start (WCAG 2.4.3). A press on it does nothing (look()). */}
        {room.pieces.map((piece, n) => {
          const empty = looked.includes(n) && n !== hiding;
          return (
            <button
              key={n}
              type="button"
              className={`nf-spot${empty ? " nf-spot-empty" : ""}`}
              style={{ "--x": piece.spot.left, "--y": piece.spot.top }}
              aria-label={empty ? t("notfound.nothingThere", place(n)) : t("notfound.look", place(n))}
              title={t("notfound.look", place(n))}
              aria-disabled={found || empty || undefined}
              onClick={() => look(n)}
            >
              <span className="nf-spot-ring" />
            </button>
          );
        })}

        {found && (
          <div className="nf-marker nf-marker-new" style={{ "--x": room.pieces[hiding].found.left, "--y": room.pieces[hiding].found.top }} aria-hidden="true">
            <span className="nf-pin" />
            <span className="nf-label">
              {t("notfound.page")} · {t("change.newLower")}
            </span>
          </div>
        )}
      </div>

      <ul className="nf-list">
        <li className="nf-row">
          <span className="nf-dot nf-dot-missing" />
          <span>
            <strong>{t("notfound.page")}</strong> — {t("change.missing")}
          </span>
        </li>
        {found && (
          <li className="nf-row nf-row-new">
            <span className="nf-dot nf-dot-new" />
            <span>
              <strong>{t("notfound.page")}</strong> — {t("change.new")}<span className="muted"> · {place(hiding).where}</span>
            </span>
          </li>
        )}
      </ul>

      {/* role="status": a screen reader says what each look found */}
      <p className="nf-status" role="status">
        {message}
        {found && (
          <>
            {" "}
            {t("notfound.notWanted")} <Link to="/scans">{t("notfound.tryMyScans")}</Link>
          </>
        )}
      </p>
      <p className="nf-again">
        <button type="button" className="link-button" onClick={() => setGame(newGame(roomIndex))}>
          {found ? t("notfound.loseAgain") : t("notfound.anotherRoom")}
        </button>
      </p>
    </section>
  );
}
