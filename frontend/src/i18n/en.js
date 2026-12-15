// English: every text of the page, by key. de.js has the same keys in German.
// Keys are grouped by where the text appears: "nav." the header, "about." the About page, ….
// {name} is filled in by the code (see translate() in index.js).
export default {
  // header (components/Layout.jsx)
  "nav.skip": "Skip to content",
  "nav.label": "Main",
  "nav.newScan": "New scan",
  "nav.myScans": "My scans",
  "nav.home": "RoomReset, home", // the logo link
  "nav.menu": "Menu", // the button that opens the links on a phone (components/MobileMenu.jsx)

  // light / dark switch (components/ThemeToggle.jsx)
  "theme.toLight": "Switch to light mode",
  "theme.toDark": "Switch to dark mode",

  // EN | DE switch in the header (components/LanguageSwitch.jsx)
  "language.label": "Language",

  // footer (components/Footer.jsx)
  "footer.credits": "by Murat, Glib, Vincent and Robin",
  "footer.label": "Footer",
  "footer.about": "About",

  // shared
  "common.startScan": "Start a scan",
  "common.exploreExamples": "Explore example rooms",
  "common.loadingViewer": "Loading viewer…",

  // intro page (pages/Welcome.jsx)
  "welcome.taglineBefore": "Scan a room before. Scan it after.",
  "welcome.taglineAfter": "See what moved, what is missing and what is new.",
  "welcome.replay": "Click to replay",
  "welcome.exploreRooms": "Explore rooms",

  // About page (pages/About.jsx)
  "about.pageTitle": "About",
  "about.pageDescription": "What RoomReset is, how a before/after room scan works, and who built it.",
  "about.title": "About RoomReset",
  "about.lead":
    "Scan a room twice with a phone and see what changed in between: what moved, what is missing and what is new. Made for event organisers, room managers and shared labs who want a quick hand-over check, not a 3D modelling tool.",
  "about.howItWorks": "How it works",
  "about.step1.title": "Scan the room before",
  "about.step1.text":
    "Walk through the room with your phone. AR and Live scanning show the room's points as you film; you can also upload a video.",
  "about.step2.title": "Scan it again after",
  "about.step2.text": "Once the event is over or the room has been used, scan it the same way.",
  "about.step3.title": "See what changed",
  "about.step3.text":
    "RoomReset builds a 3D model of each scan, lines the two up and lists what moved, what is missing and what is new. Tap a change to find it in the room.",
  "about.team": "Team",
  "about.part.frontend": "Frontend",
  "about.part.api": "API and deployment",
  "about.part.reconstruction": "3D reconstruction and live scan feedback",
  "about.part.changes": "Change detection",

  // a part of the page that crashed (components/ErrorBoundary.jsx)
  "crash.downloadTitle": "This page could not be loaded",
  "crash.title": "Something went wrong",
  "crash.downloadText":
    "Part of the app did not download: the connection may have dropped, or a new version is out. Reloading usually fixes it.",
  "crash.text": "This part of the page stopped working. Your scans are safe: try again, or reload the page.",
  "crash.reload": "Reload",
  "crash.retry": "Try again",

  // words every page shares: the kinds of change, the three ways to scan (never translated)
  "change.moved": "Moved",
  "change.missing": "Missing",
  "change.new": "New",
  "change.movedLower": "moved",
  "change.missingLower": "missing",
  "change.newLower": "new",
  "mode.upload": "Upload",
  "common.cancel": "Cancel",
  "common.close": "Close",
  "common.retry": "Try again",
  "common.delete": "Delete",
  "common.rename": "Rename",
  "common.undo": "Undo",
  "common.loading": "Loading…",


  // Share on a scan's page (components/ShareScan.jsx)
  "share.button": "Share",
  "share.title": "Share this result",
  "share.qrLabel": "QR code of the link to this result",
  "share.hint": "Scan the code or send the link: it opens this result on any device. The name you gave it stays on this one.",
  "share.address": "Link to this result",
  "share.copy": "Copy link",
  "share.copied": "Link copied",
  "share.native": "Share…",

  // status badge on cards and scan pages (utils/warning.js)
  "warning.processing": "Processing…",
  "warning.failed": "Scan failed",
  "warning.incomplete": "Needs more footage",
  "warning.model": "3D model",
  "warning.none": "Untouched",
  "warning.low": "Minor changes",
  "warning.medium": "Several changes",
  "warning.high": "Many changes",

  // the server's size names for a change (backend/changes/names.py), see changeName() in index.js
  "change.size.small": "Small item",
  "change.size.chair": "Chair-sized object",
  "change.size.large": "Large object",
};
