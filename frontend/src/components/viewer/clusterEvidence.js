export const MATCH_DECISIONS = {
  paired: "Paired as a move",
  ambiguous: "Shape fits · pairing is ambiguous",
  spread: "Rejected · spreads differ",
  shape: "Rejected · shapes do not align",
};

export function verificationFor(run, camera, floor) {
  const sources = run.evidence?.sources;
  const summaries = sources && run.verification_summary;
  const mode = camera && floor ? "combined" : camera ? "camera" : floor ? "floor" : "baseline";
  const summary = summaries?.[mode] ?? run;
  const withheld = mode !== "baseline" && summary !== run ? sources.map(source => {
    const status = source.verification?.[mode]?.status;
    return status === "uncertain" || status === "same local surface" ? status : null;
  }) : null;
  return { available: Boolean(summaries), summary, withheld };
}

export function evidenceFor(evidence, marker) {
  const sources = evidence?.sources[marker];
  if (!sources) return null;
  const clusters = [];
  for (const side of ["before", "after"]) {
    const id = sources[side];
    if (id != null) clusters.push({ side, id, points: evidence[side][id] });
  }
  const partners = [];
  for (const edge of evidence.tested) {
    let side;
    if (edge.before === sources.before) side = "after";
    else if (edge.after === sources.after) side = "before";
    else continue;
    const id = edge[side];
    partners.push({ side, id, points: evidence[side][id], decision: edge.decision });
  }
  // A moved report has two source clusters. Their own shared edge counts once.
  let possible = 0;
  if (sources.before != null) possible += evidence.after.length;
  if (sources.after != null) possible += evidence.before.length;
  if (clusters.length === 2) possible--;
  return { clusters, partners, possible, cameraVisibility: sources.camera_visibility, verification: sources.verification };
}
