import { MATCH_DECISIONS } from "./clusterEvidence";

const formatPoint = point => "(" + point.map(n => n.toFixed(2)).join(", ") + ")";
const clusterName = c => (c.side === "before" ? "Before B" : "After A") + (c.id + 1);

function predictionVerdict(match, withheldStatus) {
  if (withheldStatus === "same local surface") return "Same local surface";
  if (withheldStatus === "uncertain") return "Uncertain";
  if (!match) return "False alarm";
  if (match.partial) return "Matched endpoint* · " + match.label;
  return (match.split ? "Matched* " : "Matched ") + match.label;
}

function eventVerdict(match) {
  if (!match) return "Missed";
  const markers = match.indices.map(index => "#" + (index + 1)).join(" + ");
  if (match.partial) return "Partially detected* " + markers;
  return (match.split ? "Matched* " : "Matched ") + markers;
}

export function ComparisonLists({ events, run, score, withheld, selected, truth, onTruth, onSelect }) {
  const reported = run.predictions.length - (withheld?.filter(Boolean).length ?? 0);
  return <div className="debug-comparison">
    <section>
      <h2>Ground truth <small>{events.length} expected</small></h2>
      <p>Boxes show the objects changed in the scripted scene.</p>
      {events.length === 0 && <p>The before and after layouts are identical.</p>}
      <ul>{events.map(e => {
        const match = score.byLabel.get(e.label);
        return <li key={e.label}><button type="button" aria-pressed={truth === e || Boolean(match?.indices.includes(selected))}
          onClick={() => onTruth(truth === e ? null : e.label)}>
          <span>{e.label} · {e.kind}</span>
          <strong>{eventVerdict(match)}</strong>
        </button></li>;
      })}</ul>
    </section>
    <section>
      <h2>Detector predictions <small>{reported} reported</small></h2>
      <p>{withheld ? "Select a withheld candidate to inspect its evidence." :
        "Spheres show the change type and location inferred from the scans."}</p>
      {run.predictions.length === 0 && <p>The detector reported no changes.</p>}
      <ul>{run.predictions.map((p, i) => (
        <li key={i}><button type="button" aria-pressed={selected === i}
          onClick={() => onSelect(selected === i ? null : i)}>
          <span>#{i + 1} · {p.kind}</span>
          <strong>{predictionVerdict(score.byIndex.get(i), withheld?.[i])}</strong>
        </button></li>
      ))}</ul>
    </section>
  </div>;
}

const cameraMetrics = [
  ["views", "Camera views"],
  ["in_view", "In frame"],
  ["free", "Free space"],
  ["occupied", "Same depth"],
  ["occluded", "Blocked"],
  ["no_depth", "No depth"],
  ["reached", "Reached"],
];

function CameraEvidence({ visibility }) {
  if (!visibility) return <section>
    <h3>Camera evidence</h3>
    <p>This run has no camera measurements. Add them with <code>benchmarks.camera_visibility --output</code>.</p>
  </section>;
  return <section className="debug-camera">
    <h3>Camera evidence</h3>
    <p>Each percentage uses all points in the marker’s cluster. Depth comes from cameras in the opposite scan.</p>
    {["before", "after"].map(side => {
      const depths = [["sparse", "Point cloud"], ["layout", "Known layout"]].filter(([key]) => visibility[key]?.[side]);
      if (!depths.length) return null;
      return <table key={side}>
        <caption>{side === "before" ? "Before" : "After"} scan</caption>
        <thead><tr><th scope="col">Measure</th>{depths.map(([key, label]) => <th key={key} scope="col">{label}</th>)}</tr></thead>
        <tbody>{cameraMetrics.map(([metric, label]) => <tr key={metric}>
          <th scope="row">{label}</th>
          {depths.map(([key]) => {
            const value = visibility[key][side][metric];
            return <td key={key}>{Number.isFinite(value) ? (metric === "views" ? value : Math.round(100 * value) + "%") : "—"}</td>;
          })}
        </tr>)}</tbody>
      </table>;
    })}
    <details><summary>How to read these measures</summary>
      <p>A view counts when at least 5% of the cluster is in frame. Free space means two or more
        frames saw a farther surface, more often than a surface at the same depth. Blocked means
        every available depth stopped in front. Reached includes points seen at the same depth or beyond
        in at least one view. These percentages can overlap.</p>
    </details>
  </section>;
}

function Verification({ verdict }) {
  if (!verdict) return null;
  const { camera, floor, combined } = verdict;
  return <section className="debug-camera">
    <h3>Experimental verification</h3>
    <p>Camera · <strong>{camera.status}</strong>. {camera.reason}.</p>
    <p>{camera.supported_points} of {camera.point_count} points had independent free-space support.
      The largest connected patch had {camera.largest_patch} points and needed {camera.required_points}.</p>
    <p>Floor · {floor.status}, with local surface support for {floor.supported_points} of {floor.point_count} points.</p>
    <p>Combined · <strong>{combined.status}</strong>. {combined.reason}.</p>
  </section>;
}

export function EvidenceInspector({ evidence, partner, onPartner, run, selected, truth, archived, showPoints, onShowPoints,
  withheldStatus, match, truthMatch, onSelect }) {
  const prediction = run.predictions[selected];
  const foundOldLocation = truthMatch?.partial && run.predictions[truthMatch.indices[0]].kind === "missing";
  if (truthMatch?.split) return <>
    <h2>{truthMatch.partial ? "Partially detected move*" : "Matched move endpoints*"}</h2>
    <p><strong>{truth.label}</strong> · {truthMatch.partial
      ? (foundOldLocation ? "Old location detected. New location unconfirmed." : "New location detected. Old location unconfirmed.")
      : "Both locations matched separate reports."}</p>
    <ul className="debug-source-list">{truthMatch.indices.map(index => (
      <li key={index}><button type="button" onClick={() => onSelect(index)}>
        Inspect #{index + 1} · {run.predictions[index].kind}
      </button></li>
    ))}</ul>
  </>;
  if (truth && !prediction) return <>
    <h2>Missed ground truth</h2>
    <p><strong>{truth.label}</strong> · {truth.kind}</p>
    <p>No prediction matched this expected change. Its yellow outline shows the known object bounds.</p>
    <p>{truth.previous_position && formatPoint(truth.previous_position) + " → "}{formatPoint(truth.position)} m</p>
  </>;
  if (!prediction) return <>
    <h2>Inspect a change</h2>
    <p>Select an expected object or a detector report above, or click a sphere in the room.</p>
  </>;
  return <>
    <h2>Prediction #{selected + 1}</h2>
    <p><strong>{prediction.kind}</strong> · {withheldStatus ? "Withheld · " + withheldStatus :
      predictionVerdict(match)}</p>
    <p>{prediction.previous_position && formatPoint(prediction.previous_position) + " → "}{formatPoint(prediction.position)} m</p>
    {!evidence ? <p>{archived
      ? "The saved comparison contains final predictions only. Choose a measured iteration limit to inspect clusters."
      : "This run predates cluster recording. Rerun the alignment benchmark to capture its points and pairing decisions."}</p> : <>
      <h3>Contributing points</h3>
      <label><input type="checkbox" checked={showPoints} onChange={e => onShowPoints(e.target.checked)} /> Highlight cluster points</label>
      <ul className="debug-source-list">{evidence.clusters.map(c => <li key={c.side}>
        <i className={"debug-swatch " + c.side} />{clusterName(c)} · {c.points.length} points
      </li>)}</ul>
      <CameraEvidence visibility={evidence.cameraVisibility} />
      <Verification verdict={evidence.verification} />
      <h3>Move partners</h3>
      {evidence.possible === 0 ? <p>No opposite-scan cluster was available.</p> :
        <p>{evidence.partners.length} of {evidence.possible} possible pairs passed the initial size filter for this prediction.</p>}
      {evidence.partners.length > 0 && <>
        <label>Inspect a pair <select value={evidence.partners.indexOf(partner)}
          onChange={e => onPartner(evidence.partners[Number(e.target.value)] ?? null)}>
          <option value={-1}>Choose a partner</option>
          {evidence.partners.map((p, i) => <option key={i} value={i}>{clusterName(p)} · {MATCH_DECISIONS[p.decision]}</option>)}
        </select></label>
        {partner && <p>{clusterName(partner)} has {partner.points.length} points. {showPoints &&
          (partner.decision === "paired" ? "Both source clusters are highlighted for this accepted move."
            : "Purple points show the tested partner.")}</p>}
      </>}
    </>}
  </>;
}
