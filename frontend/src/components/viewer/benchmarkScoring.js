function boxDistance(point, centre, size) {
  if (!point || !centre) return Infinity;
  return Math.hypot(...centre.map((value, axis) => Math.max(0, Math.abs(point[axis] - value) - size[axis] / 2)));
}

// Credit as many reports as possible, then prefer complete events and closer
// matches. Each report can be used once. The demo rooms have few changes.
function bestAssignment(choices) {
  const used = new Set();
  const current = [];
  let best = [];
  let bestCredits = 0;
  let bestComplete = 0;
  let bestDistance = 0;
  let bestCentreDistance = 0;

  function search(event, complete, distance, centreDistance) {
    if (used.size + 2 * (choices.length - event) < bestCredits) return;
    if (event === choices.length) {
      const closer = distance < bestDistance || (distance === bestDistance && centreDistance < bestCentreDistance);
      if (used.size > bestCredits || (used.size === bestCredits &&
        (complete > bestComplete || (complete === bestComplete && closer)))) {
        best = [...current];
        bestCredits = used.size;
        bestComplete = complete;
        bestDistance = distance;
        bestCentreDistance = centreDistance;
      }
      return;
    }
    search(event + 1, complete, distance, centreDistance);
    for (const candidate of choices[event]) {
      if (candidate.indices.some(index => used.has(index))) continue;
      candidate.indices.forEach(index => used.add(index));
      current.push(candidate);
      search(event + 1, complete + (candidate.partial ? 0 : 1),
        distance + candidate.distance, centreDistance + (candidate.centreDistance ?? 0));
      current.pop();
      candidate.indices.forEach(index => used.delete(index));
    }
  }
  search(0, 0, 0, 0);
  return best;
}

function directChoices(event, available, margin) {
  return available.flatMap(({ prediction, index }) => {
    if (event.kind !== prediction.kind) return [];
    const after = boxDistance(prediction.position, event.position, event.size);
    const before = event.kind === "moved"
      ? boxDistance(prediction.previous_position, event.previous_position, event.size)
      : 0;
    if (!(Math.max(after, before) <= margin)) return [];
    return [{ label: event.label, indices: [index], distance: after + before, split: false }];
  });
}

function splitChoices(event, available, margin, moveCount) {
  function endpoints(kind, position) {
    return available.filter(({ prediction }) => prediction.kind === kind)
      .map(({ prediction, index }) => ({
        index,
        distance: boxDistance(prediction.position, position, event.size),
        centreDistance: boxDistance(prediction.position, position, [0, 0, 0]),
      }))
      .filter(({ distance }) => distance <= margin)
      // Each other move consumes at most one endpoint of each kind. Keeping the
      // closest moveCount endpoints of each kind is enough for an optimal match.
      .sort((a, b) => a.distance - b.distance || a.centreDistance - b.centreDistance || a.index - b.index)
      .slice(0, moveCount);
  }
  const old = endpoints("missing", event.previous_position);
  const added = endpoints("new", event.position);
  const match = (...ends) => ({
    label: event.label,
    indices: ends.map(end => end.index),
    distance: ends.reduce((sum, end) => sum + end.distance, 0),
    centreDistance: ends.reduce((sum, end) => sum + end.centreDistance, 0),
    split: true,
    partial: ends.length === 1,
  });
  return [
    ...old.flatMap(before => added.map(after => match(before, after))),
    ...old.map(before => match(before)),
    ...added.map(after => match(after)),
  ];
}

export function scorePredictions(events, predictions, withheld, requireMoved, margin = 0.2) {
  const available = predictions.map((prediction, index) => ({ prediction, index }))
    .filter(({ index }) => !withheld?.[index]);
  const matches = bestAssignment(events.map(event => directChoices(event, available, margin)));
  const byLabel = new Map(matches.map(match => [match.label, match]));
  const byIndex = new Map(matches.flatMap(match => match.indices.map(index => [index, match])));

  if (!requireMoved) {
    const remaining = available.filter(({ index }) => !byIndex.has(index));
    const moves = events.filter(event => event.kind === "moved" && !byLabel.has(event.label));
    for (const match of bestAssignment(moves.map(event => splitChoices(event, remaining, margin, moves.length)))) {
      byLabel.set(match.label, match);
      match.indices.forEach(index => byIndex.set(index, match));
    }
  }
  const partialCount = [...byLabel.values()].filter(match => match.partial).length;
  return {
    hits: byLabel.size - partialCount,
    falseAlarms: available.length - byIndex.size,
    missed: events.filter(event => !byLabel.has(event.label)).map(event => event.label),
    byLabel,
    byIndex,
    splitCount: byLabel.size - matches.length - partialCount,
    partialCount,
  };
}
