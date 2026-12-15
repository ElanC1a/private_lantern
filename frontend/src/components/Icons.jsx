// Small line icons for icon buttons: the pencil and the trash can on the My scans cards, the cross
// that closes the selection bar and its actions, the buttons that move the 3D view. Inline SVG drawn in currentColor, so they follow the theme and the
// button's own colour; hidden from screen readers, as the button's aria-label says what it does.
const props = { width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true, focusable: "false" };

export function PencilIcon() {
  return (
    <svg {...props}>
      <path d="M4 20h4L19 9l-4-4L4 16v4z" />
      <path d="M13.5 6.5l4 4" />
    </svg>
  );
}

export function TrashIcon() {
  return (
    <svg {...props}>
      <path d="M4 7h16" />
      <path d="M10 4h4" />
      <path d="M6 7l1 13h10l1-13" />
      <path d="M10 11v5M14 11v5" />
    </svg>
  );
}

export function CloseIcon() {
  return (
    <svg {...props}>
      <path d="M6 6l12 12M18 6L6 18" />
    </svg>
  );
}

// The selection bar of My scans (SelectionBar.jsx): tick all (two ticked boxes), move the one
// ticked entry up or down, download (an arrow into a tray, as on the 3D model's corner).
export function SelectAllIcon() {
  return (
    <svg {...props}>
      <rect x="3.5" y="7.5" width="13" height="13" rx="2.5" />
      <path d="M7.5 3.5h10a3 3 0 0 1 3 3v10" />
      <path d="M7 14l2.5 2.5L13.5 11" />
    </svg>
  );
}

export function ArrowUpIcon() {
  return (
    <svg {...props}>
      <path d="M12 19V5M6.5 10.5L12 5l5.5 5.5" />
    </svg>
  );
}

export function ArrowDownIcon() {
  return (
    <svg {...props}>
      <path d="M12 5v14M6.5 13.5L12 19l5.5-5.5" />
    </svg>
  );
}

export function DownloadArrowIcon() {
  return (
    <svg {...props}>
      <path d="M12 4v11M7 10.5l5 5 5-5M5 19.5h14" />
    </svg>
  );
}

// The two ways to fill My scans to try it (ScanList.jsx, DemoScans.jsx): demo scans (a scan as a
// cube of points going up) and the example comparisons (a before and an after, side by side).
export function DemoScansIcon() {
  return (
    <svg {...props}>
      <path d="M12 3.5l7 4v9l-7 4-7-4v-9z" />
      <path d="M5 7.5l7 4 7-4M12 11.5v9" />
    </svg>
  );
}

export function ExampleComparisonsIcon() {
  return (
    <svg {...props}>
      <rect x="3" y="5.5" width="7.5" height="13" rx="1.5" />
      <rect x="13.5" y="5.5" width="7.5" height="13" rx="1.5" />
      <path d="M6.75 9.5v5M17.25 9.5v5" strokeDasharray="1 2.2" />
    </svg>
  );
}

// The three ways to scan, on the chosen way's tag (New scan, pages/Scan.jsx).
// Upload: a video goes up. Live: a video camera. AR: a cube standing in space, in the phone's corner
// marks (the phone knows where it is).
export function UploadIcon({ size = 18 }) {
  return (
    <svg {...props} width={size} height={size}>
      <path d="M12 15V4" />
      <path d="M7.5 8.5L12 4l4.5 4.5" />
      <path d="M4 14v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4" />
    </svg>
  );
}

export function LiveIcon({ size = 18 }) {
  return (
    <svg {...props} width={size} height={size}>
      <rect x="3" y="7" width="12.5" height="10" rx="2" />
      <path d="M15.5 10.5L21 7.5v9l-5.5-3" />
      <circle cx="7" cy="10.5" r="1" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function ArIcon({ size = 18 }) {
  return (
    <svg {...props} width={size} height={size}>
      <path d="M3 7.5V4.5A1.5 1.5 0 0 1 4.5 3h3M16.5 3h3A1.5 1.5 0 0 1 21 4.5v3M21 16.5v3a1.5 1.5 0 0 1-1.5 1.5h-3M7.5 21h-3A1.5 1.5 0 0 1 3 19.5v-3" />
      <path d="M12 7l4.5 2.5v5L12 17l-4.5-2.5v-5L12 7z" />
      <path d="M7.5 9.5L12 12l4.5-2.5M12 12v5" />
    </svg>
  );
}

// Moving the 3D view (components/viewer/ViewButtons.jsx, the walking pad): turn left and right
// (an arrow going round), zoom in and out, back to the overview (a house), pan (four arrows).
export function TurnLeftIcon() {
  return (
    <svg {...props}>
      <path d="M5.5 12.5a7 7 0 1 0 2.3-5.2" />
      <path d="M7.8 3v4.3H3.5" />
    </svg>
  );
}

export function TurnRightIcon() {
  return (
    <svg {...props}>
      <path d="M18.5 12.5a7 7 0 1 1-2.3-5.2" />
      <path d="M16.2 3v4.3h4.3" />
    </svg>
  );
}

export function ZoomInIcon() {
  return (
    <svg {...props}>
      <path d="M12 5v14M5 12h14" />
    </svg>
  );
}

export function ZoomOutIcon() {
  return (
    <svg {...props}>
      <path d="M5 12h14" />
    </svg>
  );
}

export function OverviewIcon() {
  return (
    <svg {...props}>
      <path d="M4 11l8-6.5 8 6.5" />
      <path d="M6.5 9.5V19h11V9.5" />
    </svg>
  );
}

export function PanIcon() {
  return (
    <svg {...props}>
      <path d="M12 3v18M3 12h18" />
      <path d="M9.5 5.5L12 3l2.5 2.5M9.5 18.5L12 21l2.5-2.5M5.5 9.5L3 12l2.5 2.5M18.5 9.5L21 12l-2.5 2.5" />
    </svg>
  );
}

// The shape of a kind of change, as its marker has it in 3D (components/viewer/ChangeMarkers.jsx,
// changeColors.js), for the list and its headings, which are the legend: "dot" (new), "ring"
// (missing: an empty place), "diamond" (moved). Filled with `color`; `faded` for an uncertain change.
export function ChangeShapeIcon({ shape, color, faded = false }) {
  return (
    <svg className={`change-shape${faded ? " uncertain" : ""}`} width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" focusable="false" style={{ color }}>
      {shape === "ring" ? (
        <circle cx="6" cy="6" r="4.1" fill="none" stroke="currentColor" strokeWidth="2.4" />
      ) : shape === "diamond" ? (
        <path d="M6 0.6L11.4 6 6 11.4 0.6 6z" fill="currentColor" />
      ) : (
        <circle cx="6" cy="6" r="5" fill="currentColor" />
      )}
    </svg>
  );
}
