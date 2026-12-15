import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { loadBenchmarkPair, loadDemoPair, placePair } from "../api/viewer";
import BenchmarkMarkers from "../components/viewer/BenchmarkMarkers";
import { benchmarkPlacement } from "../components/viewer/benchmarkPlacement";
import { scorePredictions } from "../components/viewer/benchmarkScoring";
import { ComparisonLists, EvidenceInspector } from "../components/viewer/BenchmarkComparison";
import { evidenceFor, verificationFor } from "../components/viewer/clusterEvidence";
import RoomViewer from "../components/viewer/RoomViewer";
import demos from "../mocks/demoRooms.json";
import "./ScanViewer.css";
import "./AlignmentDebug.css";
import { usePageTitle } from "../utils/page";

function hasCapture(capture) {
  return capture?.after_to_before && Array.isArray(capture.before) && capture.before.length > 0 &&
    Array.isArray(capture.after) && capture.after.length > 0;
}

const resultsUrl = "/__debug/alignment-results.json";

async function fetchResults(query) {
  const response = await fetch(resultsUrl + query, { cache: "no-store" });
  if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
    throw new Error("Local benchmarks are unavailable. Start the alignment debugger or choose a results.json.");
  }
  return response.json();
}

function validateReport(report) {
  if (!report.rooms || !Object.keys(report.rooms).length ||
      !Object.entries(report.rooms).every(([key, room]) => (room.capture ? hasCapture(room.capture) : Object.hasOwn(demos, key)) &&
        Array.isArray(room.events) && room.runs?.shipped?.after_to_world &&
        Object.values(room.runs).every(run => run.error ||
          (Array.isArray(run.after_to_world) && Array.isArray(run.missed) && Array.isArray(run.predictions))))) {
    throw new Error("Choose a results.json produced by benchmarks.alignment for the demo rooms.");
  }
  return report;
}

export default function AlignmentDebug() {
  usePageTitle("Alignment debug", { noindex: true }); // only in development (App.jsx)
  const [params, setParams] = useSearchParams();
  const [file, setFile] = useState(null);
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [catalog, setCatalog] = useState(null);
  const [verifyCamera, setVerifyCamera] = useState(false);
  const [checkFloor, setCheckFloor] = useState(false);
  const [requireMoved, setRequireMoved] = useState(true);
  const benchmarks = catalog?.entries ?? [];
  // Older links to a shipped room came from the original alignment report.
  const source = params.get("source") ?? (params.has("room") ? "alignment-benchmark" : benchmarks[0]?.id);

  useEffect(() => {
    let current = true;
    fetchResults("?list").then(entries => {
      if (!Array.isArray(entries)) throw new Error("Restart the alignment debugger to load saved benchmarks.");
      if (current) setCatalog({ entries });
    }).catch(err => { if (current) setCatalog({ entries: [], error: err.message }); });
    return () => { current = false; };
  }, [refresh]);

  useEffect(() => {
    let current = true;
    setReport(null);
    setError("");
    async function load() {
      if (source === "file") {
        if (!file) throw new Error("Choose the results.json beside the report you opened.");
        return validateReport(JSON.parse(await file.text()));
      }
      if (!catalog) return;
      if (catalog.error) throw new Error(catalog.error);
      if (!source) throw new Error("No saved local benchmarks yet. Run the alignment benchmark or choose a results.json.");
      if (!catalog.entries.some(entry => entry.id === source)) {
        throw new Error("This benchmark is unavailable. Choose its results.json or load the latest run.");
      }
      return validateReport(await fetchResults("?benchmark=" + encodeURIComponent(source)));
    }
    load().then(data => { if (current && data) setReport(data); })
      .catch(err => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [file, catalog, source]);

  const rooms = Object.keys(report?.rooms ?? {});
  const room = rooms.includes(params.get("room")) ? params.get("room") :
    rooms.find(name => report.rooms[name].capture) ?? rooms[0];
  const data = report?.rooms[room];
  const runs = Object.keys(data?.runs ?? {});
  const key = runs.includes(params.get("run")) ? params.get("run") : runs.includes("100") ? "100" : runs[0];
  const run = data?.runs[key];
  const marker = Number(params.get("marker")) - 1;
  const truth = data?.events.find(e => e.label === params.get("truth"));
  const selectedMarker = Number.isInteger(marker) && run?.predictions?.[marker] ? marker : null;
  function select(nextRoom, nextRun, index = null, label = null) {
    const query = { room: nextRoom, run: nextRun, source };
    if (index !== null) query.marker = String(index + 1);
    if (label) query.truth = label;
    setParams(query, { replace: true });
  }

  return <div className="viewer-page alignment-debug">
    <h1>Alignment debugger</h1>
    <div className="debug-toolbar">
      <button type="button" onClick={() => {
        setFile(null);
        setParams({}, { replace: true });
        setCatalog(null);
        setRefresh(i => i + 1);
      }}>Load latest run</button>
      {benchmarks.length > 0 && <label>Benchmark <select
        value={source}
        onChange={e => { setFile(null); setParams({ source: e.target.value }, { replace: true }); }}>
        {source === "file" && <option value="file">{file?.name ?? "Other results"}</option>}
        {benchmarks.map(({ id, label }) => <option key={id} value={id}>{label}</option>)}
      </select></label>}
      <label>Other results <input type="file" accept=".json" onChange={e => {
        if (e.target.files[0]) {
          setFile(e.target.files[0]);
          setParams(previous => { previous.set("source","file"); return previous; }, { replace: true });
        }
        e.target.value = "";
      }} /></label>
      {source === "file" && file && !benchmarks.length && <span>{file.name}</span>}
    </div>
    {error && <p role="alert">{error}</p>}
    {!report && !error && <p>Loading benchmark…</p>}
    {data && <>
      <div className="debug-toolbar">
        <label>Room <select value={room} onChange={e => select(e.target.value, key)}>
          {rooms.map(name => <option key={name} value={name}>{name.replaceAll("-", " ")}</option>)}
        </select></label>
        <label>Comparison <select value={key} onChange={e => select(room, e.target.value)}>
          {runs.map(limit => <option key={limit} value={limit}>{limit === "shipped"
            ? (data.capture ? "Saved comparison" : "Shipped example") : limit + " iterations"}</option>)}
        </select></label>
      </div>
      {run.error ? <p role="alert">Alignment failed · {run.error}</p> :
        <DebugRoom key={room} room={room} data={data} run={run} selectedMarker={selectedMarker} truth={truth}
          verifyCamera={verifyCamera} setVerifyCamera={setVerifyCamera} checkFloor={checkFloor} setCheckFloor={setCheckFloor}
          requireMoved={requireMoved} setRequireMoved={setRequireMoved}
          margin={report.margin_m} archived={key === "shipped"} onTruth={label => select(room, key, null, label)}
          onSelect={index => select(room, key, index)} />}
    </>}
  </div>;
}

function DebugRoom({ room, data, run, selectedMarker, truth, margin, archived, onSelect, onTruth,
  verifyCamera, setVerifyCamera, checkFloor, setCheckFloor, requireMoved, setRequireMoved }) {
  const [pair, setPair] = useState(null);
  const [error, setError] = useState("");
  const [mode, setMode] = useState("overlay");
  const [look, setLook] = useState("surface");
  const [status, setStatus] = useState(null);
  const [showTruth, setShowTruth] = useState(true);
  const [showPredictions, setShowPredictions] = useState(true);
  const [showPoints, setShowPoints] = useState(true);
  const [pickedPartner, setPartner] = useState(null);
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [showWithheld, setShowWithheld] = useState(false);
  const [request, setRequest] = useState(null);
  useEffect(() => {
    if (data.capture) return;
    let current = true;
    loadDemoPair(room).then(value => { if (current) setPair(value); })
      .catch(err => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [room, data.capture]);

  const placed = useMemo(() => {
    const loaded = data.capture ? loadBenchmarkPair(data.capture) : pair;
    if (!loaded) return null;
    const { afterToBefore, viewFromWorld } = benchmarkPlacement(loaded.comparison.after_to_before, data.runs.shipped, run, loaded.view);
    const model = placePair(loaded, { after_to_before: afterToBefore, changes: [] });
    return { model, viewFromWorld };
  }, [pair, data, run]);
  const { available, summary, withheld } = useMemo(() => verificationFor(run, verifyCamera, checkFloor),
    [run, verifyCamera, checkFloor]);
  const score = useMemo(() => scorePredictions(data.events, run.predictions, withheld, requireMoved, margin),
    [data.events, run.predictions, withheld, requireMoved, margin]);
  const truthMatch = score.byLabel.get(truth?.label);
  const selected = truth ? (truthMatch?.split ? null : truthMatch?.indices[0] ?? null) : selectedMarker;
  const evidence = useMemo(() => evidenceFor(run.evidence, selected), [run, selected]);
  const partner = evidence?.partners.includes(pickedPartner) ? pickedPartner : null;

  if (error) return <p role="alert">Could not load the demo scans · {error}</p>;
  if (!placed) return <p>Loading the two scans…</p>;
  const active = run.predictions[selected];
  const hasSurface = Boolean(placed.model.surfaces[mode]);
  const applyingVerification = withheld !== null;
  const activeStatus = withheld?.[selected];
  const activeMatch = score.byIndex.get(selected);
  function selectPrediction(index) {
    setShowPredictions(true);
    onSelect(index);
  }

  return <>
    <div className="debug-toolbar" role="group" aria-label="Benchmark scoring">
      <label title="Turn off to score the old and new locations separately.">
        <input type="checkbox" checked={requireMoved} onChange={e => setRequireMoved(e.target.checked)} /> Require “moved”
      </label>
      {available && <>
        <label><input type="checkbox" checked={verifyCamera} onChange={e => setVerifyCamera(e.target.checked)} /> Camera verification</label>
        <label><input type="checkbox" checked={checkFloor} onChange={e => setCheckFloor(e.target.checked)} /> Floor check</label>
      </>}
      {applyingVerification && <label><input type="checkbox" checked={showWithheld}
        onChange={e => setShowWithheld(e.target.checked)} /> Show withheld markers</label>}
    </div>
    <p aria-live="polite">{score.hits} matched
      {score.partialCount > 0 && <> · {score.partialCount} partially detected*</>}
      {" · "}{score.falseAlarms} false alarms · {score.missed.length} missed
      {score.splitCount > 0 && <> · {score.splitCount} split {score.splitCount === 1 ? "match" : "matches"}*</>}
      {applyingVerification && <> · {summary.uncertain} uncertain · {summary.same_local_surface} same local surface</>}</p>
    {(score.splitCount > 0 || score.partialCount > 0) && <p className="debug-score-note">
      * Move credit from separate reports. Two detected endpoints earn one match. One earns partial credit.
    </p>}
    <ComparisonLists events={data.events} run={run} score={score} withheld={withheld} selected={selected} truth={truth}
      onTruth={label => { setShowTruth(true); onTruth(label); }} onSelect={selectPrediction} />
    <details className="debug-provenance"><summary>Where does ground truth come from?</summary>
      <p>These demo rooms are rendered from two programmed furniture layouts in <code>reconstruction/demo_rooms.py</code>.
        The benchmark’s <code>demo_truth.json</code> records the changed objects, their centres and their bounding-box sizes
        in room metres. The detector receives the reconstructed points. The scorer uses the known camera walk to
        convert its reports to those same metres.</p>
      <p>A report must have the expected kind and land within {Math.round(margin * 100)} cm of the object’s 3D bounds.
        With <strong>Require “moved”</strong> off, a missing report at the old location or a new report at
        the new location can earn credit independently. A move is fully matched when both endpoints are detected.
        Each report can earn credit for one expected change.</p>
    </details>
    <div className="debug-toolbar">
      <label>Scans <select value={mode} onChange={e => setMode(e.target.value)}>
        <option value="overlay">Overlay points</option><option value="before">Before</option><option value="after">After</option>
      </select></label>
      {hasSurface && <label>Geometry <select value={look} onChange={e => setLook(e.target.value)}>
        <option value="surface">Surface</option><option value="points">Points</option>
      </select></label>}
      <label><input type="checkbox" checked={showTruth} onChange={e => setShowTruth(e.target.checked)} /> Ground-truth boxes</label>
      <label><input type="checkbox" checked={showPredictions} onChange={e => setShowPredictions(e.target.checked)} /> Prediction markers</label>
      <label><input type="checkbox" disabled={!showPredictions} checked={selectedOnly} onChange={e => setSelectedOnly(e.target.checked)} /> Only selected marker</label>
      <button type="button" onClick={() => { onSelect(null); setRequest({ kind: "overview", at: performance.now() }); }}>Overview</button>
    </div>
    <div className="viewer-layout">
      <div className="viewer-canvas">
        <RoomViewer model={placed.model} mode={mode} look={hasSurface ? look : "points"}
          selected={selected} onSelect={onSelect} onLookStatus={(s) => setStatus(s.status)} viewRequest={request}>
          <BenchmarkMarkers run={run} events={data.events} transform={placed.viewFromWorld}
            score={score} withheld={withheld} showWithheld={showWithheld}
            showTruth={showTruth} showPredictions={showPredictions} selectedOnly={selectedOnly} selected={selected}
            truth={truth} evidence={evidence} partner={partner} showPoints={showPoints} onSelect={onSelect} />
        </RoomViewer>
        {(active || truth) && <div className="marker-label debug-selection" role="status"
          style={{ borderColor: truth ? (truthMatch && !truthMatch.partial ? "#ffffff" : "#ffd451")
            : activeStatus ? "#a8adb8" : activeMatch ? "#79f3c8" : "#ff8da4" }}>
          {truth ? "Ground truth · " + truth.label + " · " + (truthMatch?.partial ? "partially detected*" : truth.kind) :
            "Prediction #" + (selected + 1) + " · " + active.kind + " · " +
            (activeStatus || (activeMatch ? activeMatch.label + (activeMatch.split ? "*" : "") : "false alarm"))}
        </div>}
        {hasSurface && look === "surface" && status && status !== "ready" &&
          <p className="look-status">{status === "loading" ? "Loading geometry…" : status}</p>}
        <p className="viewer-help">Drag to orbit · scroll to zoom · click a marker to focus</p>
      </div>
      <aside className="viewer-sidebar">
        <EvidenceInspector evidence={evidence} partner={partner} onPartner={p => { setPartner(p); setShowPoints(true); }}
          withheldStatus={activeStatus} match={activeMatch} truthMatch={truthMatch} onSelect={selectPrediction}
          run={run} selected={selected} truth={truth} archived={archived} showPoints={showPoints} onShowPoints={setShowPoints} />
        <div className="debug-legend">
          {mode === "overlay" && <p>Scan overlay · blue before, orange after</p>}
          <p>Ground-truth boxes · white detected, yellow unconfirmed</p>
          <p>Prediction spheres · green matched, pink false alarm</p>
          {applyingVerification && showWithheld && <p>Grey spheres · withheld by verification</p>}
        </div>
      </aside>
    </div>
  </>;
}
