"""Change detection: compares two room models. Owner: Robin."""

from models import Change, RoomModel

from .alignment import Alignment, align
from .candidates import Clusters, candidate_clusters, find_clusters
from .matching import MatchTrace, match_moves
from .names import NamedObject, size_name, twin_label
from .options import CompareOptions


def compare(before: RoomModel, after: RoomModel, *, after_to_before: Alignment | None = None,
            options: CompareOptions = CompareOptions(), metric: bool = False,
            named: tuple[list[NamedObject], list[NamedObject]] = ([], [])) -> list[Change]:
    """Return moved, missing and new regions in before-scan coordinates.

    Raises AlignmentError if the scans cannot be aligned. Changes are inferred
    from the observed geometry and can be affected by differences in coverage.
    `metric`: both models are in metres (AR scans). `named`: objects the twin has named in the
    before and the after scan, each in its own scan's coordinates (names.py), if any.
    """
    if after_to_before is None:
        after_to_before = align(before, after, metric=metric)
    found = find_clusters(before, after, after_to_before, options=options, metric=metric)
    trace = MatchTrace()
    changes = match_moves(found.missing, found.new, trace=trace, faded=found.faded, metre=found.metre, cell=found.cell)
    return describe(changes, trace, found, (named[0], [o.placed(after_to_before) for o in named[1]]))


def describe(changes: list[Change], trace: MatchTrace, found: Clusters,
             named: tuple[list[NamedObject], list[NamedObject]] = ([], [])) -> list[Change]:
    """`changes` from match_moves (with `trace`) on `found`, with `uncertain` and `label` set.
    `named`: the twin's objects of both scans, both in before coordinates."""
    return [_describe(change, index, trace, found, named) for index, change in enumerate(changes)]


def _describe(change: Change, index: int, trace: MatchTrace, found: Clusters,
              named: tuple[list[NamedObject], list[NamedObject]]) -> Change:
    """The change with `uncertain` (M2: mostly gap fill) and `label` (P1: the twin's class, else
    the size, names.py) from the clusters it was made of."""
    i, j = trace.sources[index]
    ends = ([(found.missing[i], found.missing_gap[i])] if i is not None else []) + \
           ([(found.new[j], found.new_gap[j])] if j is not None else [])
    if index in trace.faded:
        ends.append((found.faded[trace.faded[index]], 0.0))
    update = {}
    if any(gap > 0.5 for _, gap in ends):
        update["uncertain"] = True
    label = None
    if change.previous_position is not None:
        label = twin_label(change.previous_position, named[0], found.metre)
    label = label or twin_label(change.position, named[0] if change.kind == "missing" else named[1], found.metre)
    largest = max((points for points, _ in ends), key=len)
    update["label"] = label or size_name(largest, found.metre)
    return change.model_copy(update=update)
