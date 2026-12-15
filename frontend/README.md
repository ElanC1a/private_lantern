# Frontend

The RoomReset web app: scan a room with the phone, keep and compare scans, look at the 3D result.
Owner: Murat. React 19 with Vite 8 and React Router, three.js through `@react-three/fiber` and
`drei`; built into static files served by nginx (`Dockerfile`, `nginx.conf`). No server-side
rendering and no proxy: the app calls the API on its own host (below).

Colours, type, spacing and motion are design tokens at the top of `src/index.css`, based on the
design reference [DESIGN.md](DESIGN.md) with four RoomReset choices on top: a white canvas, the
system font, 8 px corners on cards and inputs with pill buttons, and one accent colour (amber).
Animations are in `src/motion.css`. Why things are built the way they are:
design decisions 1, 12–15, 24–28 and 30.

## Pages

| URL | Page | What it does |
|---|---|---|
| `/` | Intro (`Welcome.*`) | A big **ROOMRESET** whose misplaced letters slide home, a tagline, the team, links to New scan and the example rooms. With "reduce motion" the finished word. |
| `/scan` | New scan (`Scan.*`, `ScanPoster.jsx`, `ScanPhone.css`, `components/newscan/`) | The three ways to scan as one block of type, **UPLOAD** (`Upload.*`), **LIVE** (`LiveScan.*`) and **AR** (`XrScan.jsx`), a radiogroup that starts on the way this device supports best (`utils/device.js`) and says why. The chosen way opens a spec sheet: what it gives, its instruction, its "?" tutorial (`components/help/`) and Start. On a computer or tablet (720 px and up) a poster over a room of points showing what the chosen way shows while scanning (CSS 3D with a mouse and full motion, else a flat drawing); on a phone and in lite mode rows as wide as the screen. `/xr`, `/live`, `/upload` lead here (decision 30). |
| `/scans` | My scans (`ScanList.jsx`) | The scans and comparisons this browser keeps, plus the example rooms, on two tabs (**Scans**, **Comparisons**); **List** and **Full** views; search by name; sort newest, oldest, largest, smallest or a **custom order** (drag a card, Alt+↑/↓, or Move up/down in the selection bar; `utils/customOrder.js`); **In progress** and **Finished** with a coloured progress bar. **Compare:** drag a scan onto another with a mouse, or choose two and press **Compare** (older = before). **Choosing:** a long press, Ctrl/Cmd/Shift+click or a card's checkbox; a bar at the bottom has Select all, Compare, Delete and ×. Rename with the pencil; delete with 10 s to undo; **Upload (.zip)** imports a scan; example rooms can be hidden and brought back. Gestures: `utils/cardGestures.js`. |
| `/scans/<id>` | Scan viewer (`ScanViewer.*`) | A scan or a comparison in 3D: **Before** / **After** / **Changes** / **Objects** tabs; **Points** (and **Surface** for the example rooms); **Orbit**, **Walk** and, for AR scans, **Measure** in metres; **Photos** (fly to where a frame was taken and fade in the photo); full screen; **Download (.zip)**; **Share** (QR code, Copy link, the system share sheet: `components/ShareScan.jsx`). Changes can be renamed; uncertain changes are marked; gap-fill points are drawn smaller and greyer. Change markers differ by shape as well as colour (`changeColors.js`, Okabe–Ito): new a sky-blue ball, missing a vermillion ring, moved an orange diamond. Keys and buttons below. |
| `/about` | About (`About.*`) | What it is, the team. |
| `/debug/alignment` | Alignment debugger (`AlignmentDebug.*`) | Dev server only (`npm run debug:alignment`): the benchmarks' 3D viewer ([benchmarks](../backend/benchmarks/README.md#the-3d-debugger)). |
| any other | Not found (`NotFound.*`) | A 404 page drawn as a room of points (`components/room/pointRoom.js`). |

**Moving the view** (`components/viewer/viewCommands.js`, one set of commands for keys and
buttons; zoom glides towards the spot under the pointer, at once with "reduce motion" or in lite
mode): while the view has the focus, ← → turn, ↑ ↓ tilt, + − zoom, Shift + arrows pan, Home
overview; in Walk, W A S D or the arrows walk, Q E or Shift + ← → turn, Shift + ↑ ↓ look up and
down; in Measure, Enter picks the point under the centre crosshair. The view's corner has Zoom out,
Zoom in, Pan, Turn left, Reset view and Turn right (`ViewButtons.jsx`).

## How it works

| Folder | What |
|---|---|
| `src/api/` | everything that talks to the backend: `config.js` (where the API is, switches), `http.js` (one client), `library.js` (My scans and the recording flow), `scans.js` (status, export, import), `partUpload.js` (uploads in 8 MiB parts), `videoFrames.js` / `videoRules.js` (splitting a video in the browser), `live.js`, `xr.js`, `viewer.js` (models, previews, cameras, comparisons; the example rooms' static files), `twin.js`, `names.js`, `trash.js`, `examples.js` |
| `src/components/newscan/` | the New scan page's block of words (`ModeScale.jsx`: a radiogroup of the ways as SVG type) and its background room (`ScanRoom.jsx`: `Room3D.jsx` in CSS 3D or a flat SVG, both from `roomModel.js`, with `RoomNote.jsx`, the notes on what the dots mean); `components/room/pointRoom.js` draws rooms as SVG dots (also the 404 page) |
| `src/components/scan/` | the scanning screen both camera modes share: `ScanHud.jsx`, `HintPill.jsx`, `CoverageMap.jsx`, `dotStyles.js` (amber / green / blue) |
| `src/components/xr/` | the AR mode: WebXR session, `keyframes.js`, `capture.js` (keyframes and depth-only frames), `roomMap.js` (the live map, guidance and dots), `pointsLayer.js` and `occlusion.js` (dots drawn over the camera, hidden behind real objects), `Minimap.jsx`, `config.js` |
| `src/components/live/` | the Live mode: `frameGate.js` (which camera images are worth sending), `motion.js` (the overlay follows the gyroscope between server answers), `StructureOverlay.jsx`, `LiveMinimap.jsx` |
| `src/components/viewer/` | the 3D viewer: `RoomViewer.jsx`, `PointCloud.jsx` (points as small disks in their surface, eye-dome lighting, tiers), `ProgressivePreview.jsx` (the model filling in while it processes), `PhotoCameras.jsx`, `Walk.jsx`, `Momentum.jsx` / `momentum.js` (zoom glide, turn and pan damping per second), `viewCommands.js` / `ViewButtons.jsx` (the keys and buttons that move the view), `Measure.jsx`, `ChangeList.jsx` / `ChangeMarkers.jsx`, `TwinPanel.jsx` / `TwinLayer.jsx`, the benchmark markers |
| `src/pages/`, `src/utils/` | pages; device detection, focus handling, the My scans card gestures (`cardGestures.js`: long press, Ctrl+click, dragging a scan onto another), theme, page metadata (`page.js`: titles, `noindex`), storage that survives blocked `localStorage`, the zip reader (`zipIndex.js`) |
| `src/mocks/` | the four example rooms (`scans.js`, `demoRooms.json`); their models are static files in `public/demo/` |
| `public/` | `demo/`, `robots.txt`, `sitemap.xml`, `llms.txt`, `about.md` and `how-it-works.md` (the About and How-it-works text for tools that do not run JavaScript; nginx fills in `{{ORIGIN}}`), the manifest, the icons (`favicon.svg`: two outlined R and a return arrow as paths, classes `rr-back`, `rr-arrow`, `rr-front`; its colours follow the browser's light/dark setting; PNG copies of the light version on a pale tile for browsers without SVG icons, iOS and installed apps) |

**Every recording takes the same path** (`api/library.js`): create a scan (`POST /api/scans`, AR:
`POST /api/xr/scans`); send its frames (Upload: split in the browser and uploaded, or the whole video
in parts for the server to split; Live: the live session; AR: keyframes and depth-only frames);
`process`; poll the status and show the previews. A scan is saved to My scans the moment the server
creates it (`addScan`), before any frame goes up, under a default name ("AR scan · 8 Dec, 14:32",
"Video · <file name>", or the room name typed before uploading) that the result screen and My scans
can rename; a page closed mid-way leaves it listed "In progress" while it still records, then as not
finished. A comparison is `POST /api/comparisons` on two saved scans (an existing one for the same
pair, found with `GET /api/comparisons?before=&after=`, is reused).

**My scans lives in the browser.** The backend knows scans and comparisons but not their names,
dates or who keeps them, so `localStorage` does: the library in `lantern.scans` and `lantern.pairs`,
read and written only through `api/library.js` (keeping it on a server would change that file only);
which twin comparison belongs to which pair in `lantern.twin`; names given to changes and objects in
`roomreset.names`; and settings under `roomreset.*` (theme, language, sort, custom order, view, tab,
hidden examples, lite mode). A scan deleted on the server disappears from the list; another device
sees nothing of it.

**English and German.** The header's EN | DE switch (`components/LanguageSwitch.jsx`, next to the
light/dark switch) sets `<html lang>` and remembers the choice (`roomreset.language`); without one,
the browser's language decides (`index.html`, before the page is drawn). Texts live in
`src/i18n/en.js` and `de.js` under the same key; a component reads them with `const t = useT()` and
`t("about.title")` (`{name}` placeholders: `t("key", { name })`), code outside components with
`translate("key")`. A key missing from `de.js` shows the English text. German is Swiss Standard
German (`ss`, no `ß`), addressing the reader with *du*. The texts every page shares are in `en.js` /
`de.js`; each part of the app has its own file in `src/i18n/areas/` (`newscan`, `recording`,
`scans`, `notfound`, `viewer`) with both languages side by side. Dates and numbers use `useLocale()`
/ `locale()` (`de-CH`, `en-GB`). Left in English on purpose: the mode names AR, Live and Upload, and
messages the backend sends as text (its size names for changes are translated by `changeName()`).

**The scanning screens** share one HUD: chips at the top (frames, sides or walls filmed), one
instruction at a time with a turn arrow, the round map and Finish at the bottom, "?" top right, a
white flash for every kept frame (no vibration). AR dots: amber only the phone saw it, green an
uploaded frame's depth hit it, blue confirmed from two places; dots behind real objects are hidden
using the phone's live depth.

**Progressive enhancement.** Each feature is used only where the browser has it: AR where WebXR with
camera access exists; frosted glass where `backdrop-filter` works and lite mode is off; motion
without `prefers-reduced-motion`; 3D views fall back to text without WebGL 2 (three.js needs it);
an `ErrorBoundary` shows Reload instead of a blank page. Accessibility: keyboard paths everywhere (roving tabindex in
switches, focus kept after actions, focus traps in full screen and the live scan), 44 px touch
targets, `role=status` on progress and hints, light and dark themes.

### Switches and query parameters

| | What |
|---|---|
| `VITE_API_URL` (build) | the API; default `http://localhost:8000` on localhost, else `https://be.<this host>` |
| `VITE_FRAME_SPLIT=server` (build) | always upload whole videos for the server to split (default `auto`: the browser splits videos it can play) |
| `?debug=1` | a line of numbers on the scanning screens (latency, structure age, walls or sectors) |
| `?occlusion=0` | AR dots drawn without hiding the occluded ones |
| `?lite=1` / `?lite=0` | force lite mode on or off (remembered); otherwise set on Save-Data, low memory or no `backdrop-filter` |

### Build

`vite.config.js` targets Safari / iOS 15.4, Chrome 105, Edge 105 and Firefox 110. CSS is minified by
Lightning CSS: write `-webkit-backdrop-filter` **before** `backdrop-filter`, or the standard one is
dropped (`scripts/test-css-prefixes.mjs` checks every stylesheet). Use `vh` before `dvh`, and
`:has()` only as an enhancement.

## Running and testing

```bash
cd frontend
npm install
npm run dev                        # http://localhost:3000, API at http://localhost:8000
npm run build                      # production build into dist/
node --test scripts/test-*.mjs     # CSS prefixes, part upload, zip reader, demo bundle, library, custom order, compared scans, photo lens, zoom glide, view keys, AR occlusion, benchmark scoring
node scripts/bench-xr.mjs          # what the AR page costs the phone per step (--no-depth, --json)
node scripts/export-demo.mjs ../backend/data/demo_rooms/manifest.json   # refresh the example rooms
```

The camera modes need a secure context: localhost, or https on a phone. AR also needs Chrome on
Android with Google Play Services for AR. `export-demo.mjs` copies a local backend's demo-room run
(`backend/reconstruction/demo_rooms.py`) into `public/demo/`; after a comparison change, also run the
demo check ([benchmarks](../backend/benchmarks/README.md#shipped-demo-comparisons)).

## Known limits

- My scans (names, pairs, which scans are kept) is per browser: no accounts, nothing on another
  device, gone when the site's data is cleared.
- Live and Upload models have no real-world scale: no Measure for them.
- AR only on Android with Chrome and ARCore; iPhones scan in Live or Upload.
- The live map's thresholds (frame gate, 80% of a wall) were tuned on a few real scans only.
