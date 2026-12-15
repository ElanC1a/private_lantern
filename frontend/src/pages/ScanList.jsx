import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { errorText } from "../api/http";
import { comparePair, pairOfChosen } from "../api/library";
import { getScans, isKept, isListed } from "../api/scans";
import { MOCK_SCANS } from "../mocks/scans";
import { examplesShown, removedExamples as removedExampleIds, showExamples } from "../api/examples";
import { missingDemoScans } from "../api/demoScans";
import { getEntries, restoreExamples, subscribe } from "../api/trash";
import { AddDemoScansButton, DemoScansStatus, useDemoScans } from "../components/DemoScans";
import EmptyRoomDoodle from "../components/EmptyRoomDoodle";
import { ExampleComparisonsIcon } from "../components/Icons";
import ScanCard from "../components/ScanCard";
import SelectionBar from "../components/SelectionBar";
import { UploadScanButton, UploadScanStatus, useScanImport } from "../components/UploadScan";
import { useCardGestures } from "../utils/cardGestures";
import { byOrder, currentOrder, loadOrder, moveBy, moveTo, saveOrder, seedOrder } from "../utils/customOrder";
import { useFlip } from "../utils/flip";
import { useKeepFocus } from "../utils/focus";
import { arrowKeys } from "../utils/keys";
import { usePageTitle } from "../utils/page";
import { liteMode, reducedMotion, useLeaving } from "../utils/motion";
import { readSetting, writeSetting } from "../utils/storage";
import { useLanguage, useT } from "../i18n";

// The ways the list can be sorted. `compare` is what Array.sort() uses: negative = a goes first.
// "Custom order" is the order the person made by moving entries (utils/customOrder.js), one per
// tab; moving an entry switches to it, and choosing another sort leaves it saved for later.
const SORTS = {
  newest: { label: "scans.sort.newest", compare: (a, b) => new Date(b.createdAt) - new Date(a.createdAt) },
  oldest: { label: "scans.sort.oldest", compare: (a, b) => new Date(a.createdAt) - new Date(b.createdAt) },
  largest: { label: "scans.sort.largest", compare: (a, b) => (b.sizeMb ?? 0) - (a.sizeMb ?? 0) },
  smallest: { label: "scans.sort.smallest", compare: (a, b) => (a.sizeMb ?? 0) - (b.sizeMb ?? 0) },
  custom: { label: "scans.sort.custom", compare: null },
};

// How the cards look. See ScanCard.jsx for what each view shows.
const VIEWS = {
  list: "scans.view.list",
  full: "scans.view.full",
};

// My scans has two tabs: your scans (one recording each) and the comparisons of two of them,
// with the example rooms (each a before and an after) once they were asked for ("Add demo scans",
// or an "Explore rooms" link: api/examples.js). The chosen tab is remembered in the browser.
// Search, sort, view and choosing (long press) work on the tab that is open.
const TABS = {
  scans: "scans.tab.scans",
  comparisons: "scans.tab.comparisons",
};
const tabOf = (scan) => (scan.kind === "single" ? "scans" : "comparisons");

// The order the page shows under `compare`: the entries in progress first (their own section),
// then the finished ones, each sorted by `compare`.
const sectionCompare = (compare) => (a, b) => (a.status === "processing") === (b.status === "processing") ? compare(a, b) : a.status === "processing" ? -1 : 1;

// While choosing scans, a click inside these keeps the choosing; anywhere else ends it (a tab too).
const KEEPS_SELECTION = ".scan-card, .selection-bar, .scan-toolbar";

// Said when two scans were compared: they leave the Scans tab for the comparison (api/scans.js).
const MOVED_INTO = "scans.movedInto";

// What other tabs write that this list shows: the library (api/library.js) and the examples
// (api/examples.js). Not the order, sort, view or tab, which are this tab's own choices.
const LIBRARY_KEYS = /^(lantern\.(scans|pairs)|roomreset\.(examples|hiddenExamples))$/;

// How often the list asks the server again while one of your scans is still being processed.
const REFRESH_MS = 4000;

export default function ScanList() {
  const t = useT();
  usePageTitle(t("nav.myScans"), { description: t("scans.pageDescription") });
  const [scans, setScans] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  // The chosen sort is remembered in the browser, so it is still there next time.
  const [sortKey, setSortKey] = useState(() => {
    const saved = readSetting("roomreset.sort");
    return SORTS[saved] ? saved : "newest";
  });
  const [query, setQuery] = useState(""); // the search text; not remembered, starts empty
  const [view, setView] = useState(() => {
    const saved = readSetting("roomreset.view");
    return VIEWS[saved] ? saved : "list";
  });
  const [tab, setTab] = useState(() => {
    const saved = readSetting("roomreset.tab");
    return TABS[saved] ? saved : "scans";
  });
  const comparing = tab === "comparisons";
  // Choosing scans, to delete several together or compare two (the bar at the bottom,
  // SelectionBar.jsx). While it is on, a click on a card ticks it instead of opening it
  // (ScanCard.jsx). `selected` holds the ids of the ticked cards.
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState(() => new Set());
  // The custom order of each tab, as saved in this browser (null: none yet).
  const [orders, setOrders] = useState(() => ({ scans: loadOrder("scans"), comparisons: loadOrder("comparisons") }));
  // What a move did, for screen readers ("Moved … to position 3 of 8."): the live region below.
  // The same words twice in a row are still read out: they alternate with an invisible character.
  const [moveNote, setMoveNoteText] = useState("");
  const setMoveNote = (text) => setMoveNoteText((old) => (old === text ? `${text}\u200b` : text));

  // Only the newest load counts: an older answer must not replace a newer one.
  const loads = useRef(0);
  const load = useCallback(() => {
    const current = ++loads.current;
    return getScans()
      .then((list) => {
        if (current !== loads.current) return;
        setScans(list);
        setError(null);
      })
      .catch((err) => current === loads.current && setError(errorText(err)))
      .finally(() => setLoading(false));
  }, []);

  // Upload: a scan's zip back in (components/UploadScan.jsx). The list loads again with it on top.
  const importer = useScanImport(load);
  // "Add demo scans" (components/DemoScans.jsx): scans of the example rooms, to try comparing.
  const demo = useDemoScans(load);

  // Deleted scans (and comparisons) are left out at once, and come back if Undo is pressed
  // (api/trash.js; "Deleted … Undo" is the bar at the bottom, components/UndoBar.jsx).
  // Following the store re-renders this page whenever something is deleted or brought back.
  useSyncExternalStore(subscribe, getEntries);

  // Load the scans once, when the page opens, and again in another language (the example rooms'
  // names and the steps worded here, api/scans.js).
  const language = useLanguage();
  useEffect(() => {
    load();
  }, [load, language]);

  // Another tab of this browser changed the library (a scan added, compared, deleted, demo scans
  // or examples added or removed): this list loads again, so it never offers what is there already.
  useEffect(() => {
    const onStorage = (event) => (event.key === null || LIBRARY_KEYS.test(event.key)) && load();
    addEventListener("storage", onStorage);
    return () => removeEventListener("storage", onStorage);
  }, [load]);

  // While one of your own scans is processing, load again a few seconds after each answer,
  // so its progress bar moves. (The examples never change, so they don't count.)
  const busy = scans.some((scan) => scan.status === "processing" && !scan.example);
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(load, REFRESH_MS);
    return () => clearTimeout(timer);
  }, [busy, scans, load]);

  // The entries glide to their new places (utils/flip.js): capture() just before they change.
  const lists = useRef(null);
  const glide = useFlip(lists);

  // Another sort re-sorts at once, gliding. "Custom order" gives back the saved order; a tab
  // that has none yet keeps the order it shows now, which becomes its custom order.
  function chooseSort(key) {
    if (key === sortKey) return;
    glide();
    if (key === "custom" && !orders[tab]) keepOrder(seedOrder(keptInTab, sectionCompare(SORTS[sortKey].compare)));
    setSortKey(key);
    writeSetting("roomreset.sort", key);
  }

  function keepOrder(order) {
    saveOrder(tab, order);
    setOrders((old) => ({ ...old, [tab]: order }));
  }

  function chooseView(key) {
    setView(key);
    writeSetting("roomreset.view", key);
  }

  // Another tab: the choosing ends (its ticks were on the other tab), and so does an old message.
  function chooseTab(key) {
    setTab(key);
    writeSetting("roomreset.tab", key);
    stopSelecting();
    setNote(null);
  }

  // Search: keep the scans whose name contains every typed word, ignoring upper/lower case.
  // "cab g51" finds "Seminar room CAB G51".
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  // Kept: still in My scans (not waiting to be deleted). Shown: listed in a tab, which leaves out
  // the scans moved into a comparison (api/scans.js isListed); they keep their place in the
  // custom order, and count as there for the demo scans, as they are.
  const kept = scans.filter(isKept);
  const shown = scans.filter(isListed);
  const counts = { scans: shown.filter((scan) => tabOf(scan) === "scans").length };
  counts.comparisons = shown.length - counts.scans;
  const inTab = shown.filter((scan) => tabOf(scan) === tab);
  const keptInTab = kept.filter((scan) => tabOf(scan) === tab);
  const matches = inTab.filter((scan) => words.every((word) => scan.name.toLowerCase().includes(word)));

  const removedExamples = removedExampleIds().length; // read on every render: a delete re-renders the page
  const missingDemos = missingDemoScans(kept).length; // deleted ones count as missing: they can be added again
  // "Add demo scans" has something to add: demo scans that are missing, or the example rooms.
  const offerDemos = missingDemos > 0 || !examplesShown();
  const comparedAway = kept.some((scan) => tabOf(scan) === "scans" && !isListed(scan)); // scans moved into comparisons
  // "Add example comparisons" has something to add: the examples are off, or some were removed.
  const offerExamples = !examplesShown() || removedExamples > 0;

  const custom = sortKey === "custom";
  const compare = custom ? byOrder(orders[tab]) : SORTS[sortKey].compare;
  const inProgress = matches.filter((scan) => scan.status === "processing").sort(compare);
  const finished = matches.filter((scan) => scan.status !== "processing").sort(compare);

  // ---------- moving entries (Custom order) ----------

  // The order the tab shows now, as a custom order: the saved one brought up to date (new entries
  // first, deleted ones gone), or, under another sort, the order of that sort, as the page shows
  // it (in progress first). Every entry of the tab, not only those a search shows, and the scans
  // moved into a comparison too: one that comes back is in its old place.
  const orderNow = () => (custom ? currentOrder(orders[tab], keptInTab) : seedOrder(keptInTab, sectionCompare(compare)));

  // Makes `order` the tab's custom order and shows it, gliding (the focus stays on the entry that
  // moved: keepFocus below). Says where `id` is now.
  function reorder(id, order) {
    glide();
    keepOrder(order);
    if (!custom) {
      setSortKey("custom");
      writeSetting("roomreset.sort", "custom");
    }
    const next = byOrder(order);
    const all = [...matches.filter((scan) => scan.status === "processing").sort(next), ...matches.filter((scan) => scan.status !== "processing").sort(next)];
    const at = all.findIndex((scan) => scan.id === id);
    const name = all[at]?.name ?? t("scans.fallbackName");
    setMoveNote(t(custom ? "scans.moveNote" : "scans.moveNoteSorted", { name, position: at + 1, total: all.length }));
    keepFocus.current = document.activeElement;
    reveal.current = id;
  }

  // One place up (-1) or down (+1) within its section (Alt+↑/↓, or Move up/down in the bar).
  function moveStep(id, step) {
    const section = (inProgress.some((scan) => scan.id === id) ? inProgress : finished).map((scan) => scan.id);
    const moved = moveBy(orderNow(), id, step, section);
    const name = matches.find((scan) => scan.id === id)?.name ?? t("scans.fallbackName");
    if (!moved) return setMoveNote(t(step < 0 ? "scans.alreadyFirst" : "scans.alreadyLast", { name }));
    reorder(id, moved.order);
  }

  // A card dragged to a new place (utils/cardGestures.js: the list showed it there while dragged).
  function dropMove(id, targetId, place) {
    reorder(id, moveTo(orderNow(), id, targetId, place));
  }

  // Alt+↑/↓ on a card moves it one place earlier or later (in the Full view's grid too). Not
  // Alt+←/→: browsers go back and forward with those.
  function onListKey(event) {
    if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const step = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    const card = step && event.target.closest?.("[data-flip-id]");
    if (!card || event.target.closest("input:not([type=checkbox]), textarea, select")) return;
    event.preventDefault();
    moveStep(card.dataset.flipId, step);
  }

  // The element that had the keyboard focus before a move keeps it after (React moves the cards'
  // elements, which can drop the focus in some browsers).
  // The entry that moved is then scrolled into sight if it is not (Move up/down in the bar keep the
  // focus in the bar; Alt+↑/↓ keep it on the card): clear of the header and the bars at the
  // bottom (html's scroll-padding, App.css; WCAG 2.4.11). After its glide (utils/flip.js), whose
  // first frame is still the old place.
  const keepFocus = useRef(null);
  const reveal = useRef(null);
  useEffect(() => {
    const el = keepFocus.current;
    keepFocus.current = null;
    if (el?.isConnected && document.activeElement !== el && el !== document.body) el.focus({ preventScroll: true });
    const card = reveal.current && lists.current?.querySelector(`[data-flip-id="${CSS.escape(reveal.current)}"]`);
    reveal.current = null;
    if (!card) return;
    const glides = (card.getAnimations?.() ?? []).filter((a) => a.effect?.getTiming?.().iterations !== Infinity).map((a) => a.finished);
    const show = () => card.isConnected && card.scrollIntoView({ block: "nearest", behavior: reducedMotion() || liteMode() ? "auto" : "smooth" });
    Promise.all(glides).then(show, show);
  });


  // Only a card that is on the page can be ticked: a scan that the search no longer shows, or that
  // was deleted, drops out of the selection, so "Delete 3" never deletes something out of sight.
  const chosen = [...inProgress, ...finished].filter((scan) => selected.has(scan.id));
  const shownIds = matches.map((scan) => scan.id).join(" ");

  // Where a selected entry can move to (the bar's Move up / Move down): one entry ticked.
  const single = chosen.length === 1 ? chosen[0] : null;
  const singleSection = single ? (single.status === "processing" ? inProgress : finished) : [];
  const moveLimits = single ? { up: singleSection[0]?.id !== single.id, down: singleSection.at(-1)?.id !== single.id } : null;
  useEffect(() => {
    const ids = new Set(shownIds.split(" "));
    setSelected((old) => ([...old].every((id) => ids.has(id)) ? old : new Set([...old].filter((id) => ids.has(id)))));
  }, [shownIds]);

  // A new Set each time: React only re-renders for a new object, not for a changed one. Not
  // choosing yet (a card's corner checkbox): the choosing starts with that card.
  function toggle(id) {
    if (!selecting) return pick(id);
    setSelected((old) => {
      const next = new Set(old);
      if (!next.delete(id)) next.add(id); // delete() says whether it was in: if not, tick it
      return next;
    });
  }

  // Choosing starts with one card ticked: a long press on it, Ctrl/Cmd/Shift+click, or its
  // corner checkbox (utils/cardGestures.js, ScanCard.jsx). There is no "Select" button.
  function pick(id) {
    setSelecting(true);
    setSelected(new Set([id]));
    setNote(null);
  }

  // The last tick taken away (or searched away): the choosing ends.
  useEffect(() => {
    if (selecting && selected.size === 0) setSelecting(false);
  }, [selecting, selected]);

  function stopSelecting() {
    setSelecting(false);
    setSelected(new Set());
  }

  // Escape leaves the choosing, wherever the keyboard focus is. (The search field and the
  // "Delete 3 scans?" question use Escape themselves first, and stop it from coming here.)
  useEffect(() => {
    if (!selecting) return;
    const onKeyDown = (event) => event.key === "Escape" && stopSelecting();
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [selecting]);

  // So does a click anywhere but a card, the bar with "Delete 3" or the toolbar (searching narrows
  // what can be ticked); a tab too (its ticks were on the other tab). A click, not a pointerdown: a
  // swipe that scrolls the list keeps the choosing. The path is read as it was when clicked:
  // "Delete 3" turns into the question while the click is still on its way up, so the button
  // itself is no longer on the page.
  useEffect(() => {
    if (!selecting) return;
    const onClick = (event) => {
      const path = event.composedPath?.() ?? [event.target];
      if (!path.some((node) => node instanceof Element && node.matches(KEEPS_SELECTION))) stopSelecting();
    };
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, [selecting]);

  // A new comparison: from the bar's "Compare" or a drop. The choosing ends, the Comparisons tab
  // opens and the list loads again with the comparison in it, where it settles in (data-fresh,
  // motion.css); the keyboard focus, whose button is gone, goes to its card (to the tab when the
  // search leaves it out). `after`: the list it is not in yet.
  const [focusCard, setFocusCard] = useState(null);
  const [fresh, setFresh] = useState(null);
  function compared(pair) {
    chooseTab("comparisons");
    setMoveNote(t(MOVED_INTO));
    setFocusCard({ id: pair.id, after: scans });
    setFresh(pair.id);
    load();
  }
  // The same when a comparison was started elsewhere (ComparePicker.jsx, after a recording or in
  // the viewer), which comes here with { compared: id }; the keyboard focus is the page's then, as
  // after any page change (Layout.jsx). Taken off the history entry, so going back or reloading
  // does not do it again.
  const location = useLocation();
  const navigate = useNavigate();
  const startedElsewhere = location.state?.compared;
  useEffect(() => {
    if (!startedElsewhere) return;
    chooseTab("comparisons");
    setMoveNote(t(MOVED_INTO));
    setFresh(startedElsewhere);
    navigate(".", { replace: true, state: null });
  }, [startedElsewhere]); // eslint-disable-line react-hooks/exhaustive-deps
  // "Explore rooms" (Welcome.jsx) and "Explore example rooms" (About.jsx) come here with
  // { examples: true }: the example rooms are listed from now on, and their tab opens. Taken off
  // the history entry too.
  const exploring = location.state?.examples;
  useEffect(() => {
    if (!exploring) return;
    showExamples();
    chooseTab("comparisons");
    load();
    navigate(".", { replace: true, state: null });
  }, [exploring]); // eslint-disable-line react-hooks/exhaustive-deps
  // "Add example comparisons": the built-in examples, every one of them (also those removed one by
  // one), at once: no upload (api/examples.js). Their tab opens, and a screen reader hears it.
  function addExamples() {
    showExamples();
    restoreExamples();
    chooseTab("comparisons");
    setMoveNote(t("scans.examples.added", { count: MOCK_SCANS.length }));
    load();
  }
  useEffect(() => {
    if (!focusCard || scans === focusCard.after) return;
    const link = document.querySelector(`.scan-card-link[href$="/scans/${CSS.escape(focusCard.id)}"]`);
    (link ?? document.getElementById("scan-tab-comparisons"))?.focus();
    setFocusCard(null);
  }, [focusCard, scans]);
  useEffect(() => {
    if (!fresh) return;
    const timer = setTimeout(() => setFresh(null), 3000);
    return () => clearTimeout(timer);
  }, [fresh]);

  // With a mouse, dragging a scan onto another compares the two (utils/cardGestures.js), by the
  // rules of the bar's Compare (api/library.js pairOfChosen). The line above the list says how,
  // what a drop would do or why it cannot (`note`: { kind: "lifted" | "over" | "busy" | "error",
  // text, hint, refuse }).
  const [note, setNote] = useState(null);
  const byId = (id) => scans.find((scan) => scan.id === id);
  const reasonFor = (a, b) => pairOfChosen([byId(a), byId(b)].filter(Boolean)).reason ?? null;
  async function dropped(a, b) {
    const pair = pairOfChosen([byId(a), byId(b)]);
    setNote({ kind: "busy", text: t("scans.startingComparison") });
    try {
      compared(await comparePair(pair.name, pair.before, pair.after));
    } catch (err) {
      setNote({ kind: "error", text: err.message, hint: err.hint });
    }
  }
  const lifted = {
    kind: "lifted",
    text: comparing ? t("scans.drag.liftedComparisons") : t("scans.drag.lifted"),
  };
  const over = (where) =>
    where === undefined ? lifted : where.kind === "move" ? { kind: "over", text: t("scans.drag.overMove") } : { kind: "over", text: where.reason ?? t("scans.drag.overCompare"), refuse: Boolean(where.reason) };
  const dragNote = note && note.kind !== "error" ? note.text : "";
  useCardGestures(lists, {
    on: !selecting && shown.length > 0, // (the cards are there: the gestures are set on them)
    drag: true,
    compare: !comparing, // on the Comparisons tab a drag only moves
    onPick: pick,
    check: reasonFor,
    onDrop: dropped,
    onMove: dropMove,
    onRefuse: (reason) => setNote({ kind: "error", text: reason }),
    onLift: (up) => setNote(up ? lifted : (old) => (old?.kind === "lifted" || old?.kind === "over" ? null : old)),
    onHover: (where) => setNote(over(where)),
  });

  // The choosing ends from the bar (Cancel, Delete, Compare): the keyboard, which was there, goes
  // to the open tab.
  const tabButton = useRef(null);
  useKeepFocus(tabButton, selecting);

  const selection = { selecting, selected, onSelect: toggle }; // for every card, through ScanSection
  // A card that leaves the list because it was deleted, or moved into a comparison, shrinks away;
  // one the search leaves out goes at once. Asked of the card as the list has it now.
  const leavesSlowly = (scan) => !isListed(scans.find((now) => now.id === scan.id) ?? scan);
  const sections = { view, onRenamed: load, selection, fresh, leavesSlowly };

  // A .zip dropped anywhere on the list is uploaded as with the button. data-selecting: room at the
  // bottom for the bar docked there, so it never covers the last card, where the footer cannot
  // make it (App.css; with :has(), html's scroll padding and the footer do).
  return (
    <div className={`scan-list-page ${importer.dragging ? "dragging" : ""}`} data-selecting={selecting ? "" : undefined} {...importer.dropProps}>
      <div className="page-header">
        <h1>{t("nav.myScans")}</h1>
        <div className="page-header-actions">
          <UploadScanButton importer={importer} />
          <Link to="/scan" className="button">
            {t("nav.newScan")}
          </Link>
        </div>
      </div>

      {/* Read out (WCAG 4.1.3): what letting a dragged card go would do, and what a move did. On the
          page from its start, empty, whatever the list shows: a screen reader only follows a live
          region that was there before its text changed. */}
      <p className="sr-only" role="status" aria-live="polite">
        {dragNote}
      </p>
      <p className="sr-only" role="status" aria-live="polite">
        {moveNote}
      </p>

      <UploadScanStatus importer={importer} />
      <DemoScansStatus demo={demo} />

      {loading && <p className="muted" role="status">{t("scans.loading")}</p>}
      {error && <p className="error" role="alert">{t("scans.loadError", { error })}</p>}
      {!loading && !error && shown.length === 0 && (
        <>
          <NoScans demo={demo} compared={comparedAway} offerDemos={offerDemos} onAddExamples={offerExamples ? addExamples : null} />
        </>
      )}

      {shown.length > 0 && (
        <div className="mode-switch scan-tabs" role="tablist" aria-label={t("scans.tabsLabel")} onKeyDown={arrowKeys}>
          {Object.entries(TABS).map(([key, label]) => (
            <button
              key={key}
              ref={tab === key ? tabButton : undefined}
              id={`scan-tab-${key}`}
              type="button"
              role="tab"
              aria-selected={tab === key}
              aria-controls="scan-tab-panel"
              tabIndex={tab === key ? 0 : -1}
              className={tab === key ? "active" : ""}
              onClick={() => tab !== key && chooseTab(key)}
            >
              {t(label)} <span className="scan-tab-count">{counts[key]}</span>
            </button>
          ))}
        </div>
      )}

      {shown.length > 0 && (
        <div id="scan-tab-panel" role="tabpanel" aria-labelledby={`scan-tab-${tab}`}>
          {inTab.length > 0 && (
            <div className="scan-toolbar">
              <label className="scan-search">
                <span className="sr-only">{t(comparing ? "scans.searchComparisons" : "scans.searchScans")}</span>
                <input
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  onKeyDown={(event) => event.key === "Escape" && query && (event.stopPropagation(), setQuery(""))}
                  placeholder={t("scans.searchPlaceholder")}
                  autoComplete="off"
                  enterKeyHint="search"
                />
              </label>
              <label className="sort-select">
                <span className="label">{t("scans.sortLabel")}</span>
                <select value={sortKey} onChange={(event) => chooseSort(event.target.value)}>
                  {Object.entries(SORTS).map(([key, { label }]) => (
                    <option key={key} value={key}>
                      {t(label)}
                    </option>
                  ))}
                </select>
              </label>
              <div className="mode-switch view-switch" role="radiogroup" aria-label={t("scans.viewLabel")} onKeyDown={arrowKeys}>
                {Object.entries(VIEWS).map(([key, label]) => (
                  <button key={key} type="button" className={view === key ? "active" : ""} onClick={() => chooseView(key)} role="radio" aria-checked={view === key} tabIndex={view === key ? 0 : -1}>
                    {t(label)}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* How to choose and compare, in a line, with the keyboard's way too (the card's box: Tab,
              Space); while a scan is dragged, what letting go does; while choosing, how to go on.
              Read out by the live region below, which is always there (a region switched on with
              its text is often missed). It never comes and goes, and is as tall whatever it says
              (HintLine): the list under it stays where it is. */}
          {inTab.length > 0 && (
            <HintLine className={`list-hint muted ${note?.refuse && !selecting ? "refuse" : ""}`} shown={selecting ? "selecting" : dragNote ? dragNote : inTab.length < 2 ? "select" : comparing ? "reorder" : "compare"} />
          )}
          {note?.kind === "error" && !selecting && (
            <p className="error list-note" role="alert">
              {note.text} {note.hint && <span className="muted">{note.hint}</span>}
            </p>
          )}

          {!loading && tab === "scans" && inTab.length === 0 && <NoScans demo={demo} compared={comparedAway} offerDemos={offerDemos} />}
          {!loading && comparing && inTab.length === 0 && (
            <p className="muted scan-no-match">
              {t("scans.noComparisons")}
              {offerDemos && (
                <>
                  {" "}
                  {t("scans.tryComparing")} <AddDemoScansButton demo={demo} link />
                </>
              )}
              {offerExamples && (
                <>
                  {" "}
                  <AddExamplesButton onClick={addExamples} link />
                </>
              )}
            </p>
          )}

          {words.length > 0 && inTab.length > 0 && matches.length === 0 && (
            <p className="muted scan-no-match" role="status">
              {t(comparing ? "scans.noMatchComparison" : "scans.noMatchScan", { query: query.trim() })}{" "}
              <button type="button" className="link-button" onClick={() => setQuery("")}>
                {t("scans.clearSearch")}
              </button>
            </p>
          )}

          {/* Alt+↑/↓ on a card moves it (onListKey). */}
          <div ref={lists} onKeyDown={onListKey}>
            <ScanSection title={t("scans.section.inProgress")} scans={inProgress} {...sections} />
            <ScanSection title={t("scans.section.finished")} scans={finished} {...sections} />
          </div>

          {/* Some demo scans are not in the list (none yet, or deleted), or the example rooms are not
              on yet: they can be added, quietly. */}
          {!loading && tab === "scans" && inTab.length > 0 && offerDemos && (
            <p className="muted demo-scans-more">
              {t("scans.tryComparing")} <AddDemoScansButton demo={demo} link />
            </p>
          )}

          {/* Removed examples are only left out of the list (api/examples.js): they can come back. */}
          {!loading && comparing && inTab.length > 0 && <ExamplesRemoved count={removedExamples} onRestore={() => (restoreExamples(), load())} />}
          {/* Examples off (your own comparisons listed): they can be added, quietly. */}
          {!loading && comparing && inTab.length > 0 && !examplesShown() && (
            <p className="muted examples-more">
              {t("scans.examples.more")} <AddExamplesButton onClick={addExamples} link />
            </p>
          )}
        </div>
      )}

      <SelectionBar shown={selecting} chosen={chosen} total={matches.length} onSelectAll={() => setSelected(new Set(matches.map((scan) => scan.id)))} onCancel={stopSelecting} onDeleted={stopSelecting} canCompare={!comparing} onCompared={compared} moveLimits={moveLimits} onMove={(step) => single && moveStep(single.id, step)} />
    </div>
  );
}

// The line over the list: `shown` is one of HINTS (by key), or a text of its own (what letting go of
// a dragged card does). Every line it can show is in it, stacked in one place, all but the one
// shown invisible (App.css .hint-stack), so it is as tall as its longest, whichever it shows, on
// either tab: choosing, dragging or switching tabs never moves the list under it. A text of its
// own (why a drop is refused, or the same words as one of them) goes on top of the others.
const HINTS = {
  select: ["scans.hint.selectFine", "scans.hint.selectCoarse"],
  reorder: ["scans.hint.reorderFine", "scans.hint.reorderCoarse"],
  compare: ["scans.hint.compareFine", "scans.hint.compareCoarse"],
  selecting: ["scans.hint.selectingFine", "scans.hint.selectingCoarse"],
  lifted: ["scans.drag.lifted"],
  liftedComparisons: ["scans.drag.liftedComparisons"],
  overMove: ["scans.drag.overMove"],
  overCompare: ["scans.drag.overCompare"],
  busy: ["scans.startingComparison"],
};
function HintLine({ className, shown }) {
  const t = useT();
  const own = HINTS[shown] ? null : shown;
  const line = ([fine, coarse]) =>
    coarse ? (
      <>
        <span className="hint-fine">{t(fine)}</span>
        <span className="hint-coarse">{t(coarse)}</span>
      </>
    ) : (
      t(fine)
    );
  return (
    <p className={`${className} hint-stack`}>
      {own != null && <span>{own}</span>}
      {Object.entries(HINTS).map(([key, keys]) => (
        <span key={key} className={key === shown ? undefined : "hint-ghost"} aria-hidden={key === shown ? undefined : true}>
          {line(keys)}
        </span>
      ))}
    </p>
  );
}

// What the Scans tab shows when it has no scan (and the page, when nothing at all is listed): a
// doodle of an empty room, one line, and "Add demo scans". The ways to scan are behind "New scan"
// in the header. `compared`: there are scans, all moved into comparisons (their tab has them);
// then "Add demo scans" only while it has something to add (`offerDemos`). `onAddExamples`: the
// page is empty and the example comparisons can be added too ("Add example comparisons").
function NoScans({ demo, compared = false, offerDemos = false, onAddExamples = null }) {
  const t = useT();
  return (
    <section className="no-scans">
      <EmptyRoomDoodle />
      <h2>{t(compared ? "scans.allCompared" : "scans.noScans")}</h2>
      <div className="no-scans-actions">
        {(!compared || offerDemos) && <AddDemoScansButton demo={demo} />}
        {onAddExamples && <AddExamplesButton onClick={onAddExamples} />}
      </div>
    </section>
  );
}

// "Add example comparisons": the built-in example rooms only, at once (no upload), unlike "Add
// demo scans", which uploads the demo scans and turns these on as well. `link`: a text link.
function AddExamplesButton({ onClick, link = false }) {
  const t = useT();
  return (
    <button type="button" className={link ? "link-button with-icon" : "button secondary"} onClick={onClick}>
      <ExampleComparisonsIcon />
      {t("scans.examples.add")}
    </button>
  );
}

// "2 example rooms are removed from this list. Bring them back": nothing while none is removed.
function ExamplesRemoved({ count, onRestore }) {
  const t = useT();
  if (count === 0) return null;
  return (
    <p className="muted examples-removed">
      {t(count === 1 ? "scans.examplesRemoved.one" : "scans.examplesRemoved.other", { count })}{" "}
      <button type="button" className="link-button" onClick={onRestore}>
        {t(count === 1 ? "scans.bringBack.one" : "scans.bringBack.other")}
      </button>
    </p>
  );
}

// A heading with its number of scans, then the cards. Nothing at all when it is empty.
// `onRenamed` goes to every card: called after one of them got a new name.
// `selection`: { selecting, selected, onSelect } for choosing scans (see ScanList).
// `fresh`: the id of a comparison just made, which settles in (motion.css).
// A deleted card shrinks away where it was (useLeaving, motion.css); one the search leaves out
// goes at once. The grid is keyed by the view, so the cards come in again in their new shape.
function ScanSection({ title, scans, view, onRenamed, selection, fresh, leavesSlowly }) {
  const [cards, gone] = useLeaving(scans, (scan) => scan.id, leavesSlowly);
  if (cards.length === 0) return null;
  return (
    <section className="scan-section">
      <h2 className="scan-section-title">
        {title} <span className="scan-section-count">{scans.length}</span>
      </h2>
      <div key={view} className={`scan-grid scan-grid-${view}`}>
        {cards.map(({ item: scan, key, leaving }) => (
          <ScanCard
            key={key}
            scan={scan}
            view={view}
            deletable
            onRenamed={onRenamed}
            selecting={selection.selecting}
            selected={selection.selected.has(scan.id)}
            onSelect={selection.onSelect}
            leaving={leaving}
            onGone={() => gone(key)}
            fresh={scan.id === fresh}
          />
        ))}
      </div>
    </section>
  );
}
