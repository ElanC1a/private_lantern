# Final report and poster

- `paper/report.tex`: the report (at most 4 pages) in the VGTC conference format (class and bib styles from
  github.com/ieeevgtc/vgtc_conference_latex, release 2024.02.14). Compile with pdfLaTeX + BibTeX
  (`latexmk -pdf report.tex` in `paper/`). Output: `paper/report.pdf`, 4 pages.
- `poster/poster.tex` (setting file) + `poster/poster_content.tex` (text): A0 portrait poster on the
  official ETH "Scientific poster" LaTeX template (2021), variant **Poster-portrait-white**: ETH logo and
  unit on top, white page, the title in a coloured box, numbered section headings in colour, sections in a
  faint tint (1 and 8) or very light grey, two columns, references box. Colour scheme: the app's amber
  (`poster.tex` builds it, `poster.pdf`); alternatives `poster-brown.tex` (favicon brown band) and
  `poster-petrol.tex` (ETH Petrol band). Class files
  (`a0poster.cls`, `a0size.sty`, `a0header.ps`) are the template's. Compile with pdfLaTeX in `poster/`
  (`-no-shell-escape`). Output: `poster/poster.pdf`, 1 page A0. Section heights are written to the log
  (`POSTERSEC`, `POSTERCOL`) to keep the columns balanced.
- `build-report.sh`, `build-poster.sh`: local builds (need TeX Live with `latexmk`; page previews in `previews/` if poppler's `pdftoppm` is installed).

The same sources live in the team's Overleaf project; this folder is a copy of it plus the tools. The compiled PDFs are in [`../submission/`](../submission/).

Keep the folders together: the poster takes every figure from `../paper/figures/`.

Open points are marked in red with `\todo{...}` (search for `TODO`). Placeholders are red boxes labelled
PLACEHOLDER with the expected file name.

## Figures (`paper/figures/`)

All screenshots are of the real app: `origin/main` at `8dc4b07` (9 Dec 2026), built with Vite and served
locally; every API call was answered by a Playwright route mock (nothing reached a deployed server). The
example rooms in `public/demo/` render without a server. Captured with headless Chromium at device scale
factor 2 (scripts in `tools/screenshots/`, crops in `crops.py`).

| File | What | How | Used in |
|---|---|---|---|
| `viewer.png` | Viewer, Changes tab, example room "Event tent, day 2" | screenshot 1280 px wide, cropped | report teaser, poster section 1 |
| `newscan.png` | New scan on a desktop, AR selected (room of points with dimensions) | screenshot | report teaser |
| `ar-scan-early.jpg`, `ar-scan-late.jpg` | AR scanning view on a phone in a real room, early (9 keyframes +10 depth, 3/16 sides) and late (194 keyframes +178 depth, 15/16 sides), honest dots, turn hints, coverage map | the team's phone screenshots (user-provided, copied unchanged; the status bar overlaps the HUD chips, so it was not cropped) | report teaser, poster section 3 |
| `live-hud.png` | Live scanning HUD on a phone (coverage ring, hint) | phone viewport, fake camera fed with one real AR keyframe of the seminar room (`--use-file-for-fake-video-capture`), live messages mocked (9 of 12 directions) | poster section 3 |
| `live-hud-de.png` | Same in German, dark | as above | poster |
| `newscan-phone.png` | New scan, phone layout | screenshot | report Fig. 3, poster |
| `myscans.png` | My scans while one scan is dragged onto another ("Let go to compare the two") | 4 scans seeded in `localStorage`, mouse drag held mid-way | report Fig. 3, poster |
| `empty.png` | Empty-state doodle | screenshot, cropped | report Fig. 3, poster |
| `failed.png` | Failed comparison with illustration and fix | example "Library group room 2" | report Fig. 3, poster |
| `notfound.png` | 404 page (game) on a phone | screenshot | report Fig. 3, poster |
| `help-ar.png`, `help-live.png` | "?" tutorials (AR, Live) on a phone | button clicked | report Fig. 3 / poster |
| `newscan-de-dark.png` | New scan, desktop, German, dark | screenshot | poster |
| `viewer-de-phone.png` | Viewer on a phone in German | screenshot | poster |
| `debugger.png` | 3D alignment debugger (`/debug/alignment`), seminar room, prediction #2 selected | `python -m benchmarks.alignment --iterations 35 100` on the shipped example rooms (14 s, in a worktree), Vite dev server, screenshot | poster |
| `render-hge5-rgb.png`, `render-hge5-tiers.png` | Real AR scan of lecture hall HG E5 (85k points after dropping the ceiling), photo colours and by tier | `tools/render_points.py` (matplotlib, offscreen) on a copy of the scan's `points.ply` reconstructed with the gated depth calibration (scratch copy, not committed) | report Fig. 5, poster |
| `chart-icp-iterations.pdf` | ICP iteration cap vs. false alarms (35/60/100/150 → 179/19/19/19) | `tools/charts.py`; numbers from `TODO.md` at `871749d` (4 Dec, Robin), removed from the repo in `82d5730` | poster |
| `chart-benchmark-switches.pdf` | Injected-change benchmark, switches off vs. on | `tools/charts.py`; `synthetic_moves.py` results, 8 Dec (technical report 10.2, `changes/README.md`) | report Fig. 8, poster |
| `chart-error-multiplier.pdf` | Error multiplier k: recall vs. false alarms | `tools/charts.py`; same source | spare |
| `chart-depth-calibration.pdf` | Held-out depth error per real scan, applied or not (MR !153) | `tools/charts.py`; `backend/reconstruction/README.md` table, 9 Dec, decision 31 | spare (report text has the numbers) |
| `chart-*-poster.pdf` | Poster variants of the ICP, benchmark and calibration charts, drawn small with 8 pt text so labels are about 19 pt at their poster size | `tools/charts.py` | poster 4, 6, 7 |
| `doc-02-hge5-drift-check-row.jpg` | HG E5: photo, deployed, base (!82), with the depth check (!88); covered depth 47.5% → 64% | crop of `docs/figures/02-hge5-holes-before-after.jpg` (first row) | poster 4 |
| `doc-03-live-dots-blue-green-amber.png` | AR dots on a simulated room (amber, green, blue) | copy of `docs/figures/03-…` | poster 3 |
| `doc-04-…`, `doc-07-…`, `doc-08-…` | glossy-floor reflections; desk false alarms; stuz2 one shared wall | copies of `docs/figures/` | spares |
| `favicon-light.png`, `favicon-dark.png` | the adaptive favicon (MR !164) at 512 px in a light and a dark browser | `frontend/public/favicon.svg` at `1d4a5de`, rendered with Chromium (`prefers-color-scheme` emulated) | poster 2 |
| `render-hge5-*-crop.png` | the HG E5 renders with the dark margins cropped | Pillow crop | report Fig. 5 |
| `diag-*.pdf` | Architecture, capture modes, AR pipeline, change detection, chunked upload | TikZ, sources in `figures/diagrams/` (`build.sh`) | report Figs. 2, 4–7 (the poster draws its own diagrams inline in TikZ at full size) |
| `viewer-seminar.png`, `viewer-dark.png`, `newscan-live.png`, `empty-dark.png`, `myscans-list.png`, `notfound-desk.png`, `welcome.png` | spares | screenshots | not placed |

## Placeholders still to fill

None. The former `ar-photo.png` placeholder (a photo of an AR scan of a real room) is replaced by the two
AR screenshots `ar-scan-early.jpg` and `ar-scan-late.jpg`.

## Tools

- `tools/charts.py`: the charts (needs matplotlib); every number has its source in a comment.
- `tools/render_points.py`: offscreen point-cloud render coloured by photo colour and by tier.
- `tools/screenshots/`: the Playwright scripts used for the screenshots, run against a local Vite build with the API mocked. Set `PLAYWRIGHT_MODULES` (a `node_modules` with playwright), `CHROMIUM` (browser binary) and `SHOTS_DIR` (output) as needed; `crops.py` writes into `paper/figures/` (or `FIGURES_DIR`).
