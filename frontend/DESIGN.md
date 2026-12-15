# Design reference

The style reference RoomReset's design tokens started from: a reference extracted from the Pravah
site, "an engineering dossier on warm parchment". The tokens the app uses are at the top of
`src/index.css`, which takes this palette, type scale, spacing and radii and adds four RoomReset
choices on top:

- **a white canvas**; Parchment is the soft fill of tracks, chips and segmented controls;
- **the system font** (San Francisco on Apple devices) instead of ABCfavorit;
- **8 px corners** on cards and inputs (the most this reference allows), pills for buttons;
- **one accent colour**, lantern amber (`--color-accent`); this reference has none.

Dark mode, the accent's shades and the contrast-checked colours (field borders, header glass) are
RoomReset's own and documented in `src/index.css`. The motion tokens below are RoomReset's.

## Tokens — Colors

| Name | Value | In `src/index.css` | Role |
|------|-------|-------|------|
| Parchment | `#f3f1ed` | `--color-parchment` | Primary page canvas — the warm off-white that gives the entire system its editorial, non-digital feel |
| Pure White | `#ffffff` | `--color-canvas` | Card surfaces, badge fills, and inset panels — sits one step above the parchment canvas to create gentle elevation without shadows |
| Ink Black | `#181011` | `--color-ink` | Primary text, default borders, nav strokes, and structural outlines — the dominant typographic and border color across all contexts |
| Charcoal | `#222222` | `--color-charcoal` | Secondary headings and heavier-weight text where slightly softer than Ink Black is desired |
| Aubergine Black | `#302023` | not a token (the help dialog, `help.css`) | Dramatic dark-section backgrounds (Problem, full-bleed inverse bands) — the only near-saturated tone, used to invert the page temperature |
| Ash | `#aaaaaa` | `--color-ash` | Muted text, inactive states, and lighter border treatments where Ink Black would be too heavy |
| Dim | `#666666` | `--color-dim` | Captions, timestamps, and tertiary metadata where hierarchy needs to recede |
| Bone | `#d8d4d4` | `--color-bone` | Hairline borders, illustration fills, and low-emphasis dividers — the lightest structural line color |

## Tokens — Typography

### ABCfavorit Book (RoomReset: the system font)

One family carries all text; hierarchy comes from two weights (400 body, 700 emphasis) and size,
not colour. Letter spacing −0.02em on display and headlines, 0.10em on uppercase labels and badges.
Substitute: Inter or any neutral grotesque with a similar x-height.

### Type Scale

| Role | Family | Weight | Size | Line Height | Letter Spacing | Token |
|------|--------|--------|------|-------------|----------------|-------|
| caption | — | — | 12px | 1.4 | 0.1px | `--text-caption` |
| body-sm | — | — | 14px | 1.5 | — | `--text-body-sm` |
| body-lg | — | — | 17px | 1.5 | — | `--text-body-lg` |
| subheading | — | — | 20px | 1.4 | — | `--text-subheading` |
| heading-sm | — | — | 28px | 1.3 | — | `--text-heading-sm` |
| heading | — | — | 32px | 1.3 | -0.02px | `--text-heading` |
| heading-lg | — | — | 40px | 1.2 | -0.02px | `--text-heading-lg` |
| display | — | — | 48px | 1.1 | -0.02px | `--text-display` |

## Tokens — Spacing & Shapes

**Base unit:** 8px

**Density:** comfortable

### Spacing Scale

| Name | Value | Token |
|------|-------|-------|
| 8 | 8px | `--spacing-8` |
| 16 | 16px | `--spacing-16` |
| 24 | 24px | `--spacing-24` |
| 32 | 32px | `--spacing-32` |
| 48 | 48px | `--spacing-48` |
| 64 | 64px | `--spacing-64` |
| 80 | 80px | `--spacing-80` |
| 96 | 96px | `--spacing-96` |
| 112 | 112px | `--spacing-112` |
| 160 | 160px | `--spacing-160` |

### Border Radius

| Element | Value |
|---------|-------|
| cards | 4px |
| badges | 4px |
| inputs | 4px |
| buttons | 100px |

### Motion (RoomReset)

| Token | Value | For |
|-------|-------|-----|
| `--motion-fast` | 120ms | press, a value that changes, something leaving |
| `--motion-base` | 200ms | something appearing: menu, message, dialog, page |
| `--motion-slow` | 320ms | a panel unfolding, a card closing up, the theme icon |
| `--ease-out` | cubic-bezier(0.23, 1, 0.32, 1) | everything arriving or answering a touch |

All animations live in `src/motion.css`, on top of styles that are already the end state: only with `prefers-reduced-motion: no-preference` (reduced: a plain fade at most), never in lite mode (`<html data-lite>`), transform and opacity over the camera.

### Layout

- **Page max-width:** 1200px
- **Section gap:** 64px
- **Card padding:** 24px
- **Element gap:** 8px

## Components

### Pill CTA Button
**Role:** Primary call-to-action

Fully rounded (100px radius) ghost button. Ink Black (#181011) 1px border on transparent fill, ABCfavorit 400 at 15px, Ink Black text. Padding 8px 20px. No fill state — always outlined. The extreme radius makes the button read as soft and approachable against the technical surroundings.

### Square Outlined Button
**Role:** Secondary action in dense areas

4px radius, Ink Black 1px border, 4px 16px padding. ABCfavorit 400 at 14-15px. Used where a pill shape would feel too soft for a technical context.

### Uppercase Section Label
**Role:** Section and status tags (RoomReset's `.label` class in `src/index.css` keeps the text of it: 12 px, 0.1em, uppercase, dim, no fill)

White (#ffffff) fill, 4px radius, 2px 8px padding. ABCfavorit 400 at 12px in Ink Black with 0.10em letter-spacing. Uppercase tracked text reads like a field classification tag. In dark sections, the fill becomes the dark surface with white text or stays white-on-dark.

### Glass Notification Card
**Role:** Overlay alert/widget on hero imagery

Semi-transparent white fill over the hero image, 4-8px radius, soft blur backdrop. ABCfavorit 400 at 14px for body, 700 for the title. Padding 12-16px. (RoomReset: the frosted glass of the header and dialogs, decision 24.)

## Do's and Don'ts

The reference's own rules, kept as a guide; RoomReset's four choices at the top override them where
they conflict.

### Do
- Use ABCfavorit Book at weight 400 for all body and most display text — the 700 weight is reserved for emphasis lines, nav, and specific heading accents, never decorative
- Set letter-spacing to -0.02em on all text 28px and above, and 0.10em on all uppercase labels and badges 12px or smaller
- Enable font features 'ss04' and 'ss11' globally on all ABCfavorit instances to preserve the custom glyph character
- Use the Parchment (#f3f1ed) canvas for all default page backgrounds and reserve Aubergine Black (#302023) for full-bleed section inversions only
- Apply 4px radius to all cards, badges, and buttons except primary CTAs, which use 100px (pill shape)
- Use the uppercase tracked label pattern (12px, 0.10em, 2px 8px padding, 4px radius) for all section classifications and status tags
- Separate list items in the dark sections with 1px Ink Black dividers at 30% opacity, not extra vertical padding

### Don't
- Do not introduce chromatic accent colors — the entire palette is warm-neutral, and any blue, green, or red will break the editorial-engineering tone
- Do not use shadows for card or button elevation — depth comes from surface tone shifts and 1px borders only
- Do not mix multiple font families — ABCfavorit Book is the sole typeface, and hierarchy must be achieved through weight and size alone
- Do not use the 700 weight for body text or long-form copy — it is reserved for short emphatic lines and navigation
- Do not use the Aubergine Black background for inline elements or small components — it belongs only in full-bleed section inversions
- Do not use gradients on text, buttons, or backgrounds — the system is flat and printed in feel
- Do not use rounded corners above 8px on cards or containers — only the pill CTA gets the 100px radius

## Surfaces

| Level | Name | Value | Purpose |
|-------|------|-------|---------|
| 0 | Parchment Canvas | `#f3f1ed` | Base page background across most sections |
| 1 | White Card | `#ffffff` | Inset panels, alert cards, and badge fills one level above canvas |
| 2 | Aubergine Inversion | `#302023` | Full-bleed dark sections that flip tonal register for dramatic contrast |

## Elevation

- **Glass Notification Card:** `0 4px 20px rgba(0,0,0,0.15), backdrop-filter: blur(8px)`
- **Everything else:** none; a 1px Bone border defines a surface
