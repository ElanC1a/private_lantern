"""Run endpoint-verification variants over every synthetic case and tabulate the scores.

    python -m benchmarks.endpoint_suite --variants baseline today endpoints relaxed \
        --out data/overnight-A/suite

Cases: the four shipped rooms (saved 100-iteration clusters, both directions; group
`shipped-fresh` runs the current detector on them instead), both seminar walks (saved and
fresh, both directions) and generated walks (fresh, both directions) from
benchmarks.endpoint_walks. Saved cases replay the clusters stored in the input reports, so only
the fresh ones follow changes to the detector. Results: one JSON line per case and variant, plus a summary table.
"""

import argparse
import json
import time
from pathlib import Path

from benchmarks.endpoint_verification import evaluate_variant, load_case, variant_from_spec

INPUTS = Path("data/overnight-inputs")
SHIPPED = ["seminar-room", "lecture-hall", "student-lounge", "event-tent"]
WALKS = {"seminar-room-furniture": ("furniture-benchmark", "seminar-furniture"),
         "seminar-room-perimeter": ("perimeter-benchmark", "seminar-perimeter")}


def cases(groups, generated_dir):
    if "shipped" in groups:
        for room in SHIPPED:
            for reverse in (False, True):
                yield (f"shipped/{room}{' rev' if reverse else ''}", "shipped",
                       lambda room=room, reverse=reverse: load_case(INPUTS / "alignment-benchmark/results.json", room,
                                                                    reverse=reverse))
    if "shipped-fresh" in groups:
        for room in SHIPPED:
            for reverse in (False, True):
                yield (f"shipped-fresh/{room}{' rev' if reverse else ''}", "shipped-fresh",
                       lambda room=room, reverse=reverse: load_case(INPUTS / "alignment-benchmark/results.json", room,
                                                                    fresh=True, reverse=reverse))
    if "seminar" in groups:
        for room, (results, manifest) in WALKS.items():
            for fresh in (False, True):
                for reverse in (False, True):
                    name = f"seminar/{room.split('-')[-1]} {'fresh' if fresh else 'saved'}{' rev' if reverse else ''}"
                    yield (name, "seminar",
                           lambda room=room, results=results, manifest=manifest, fresh=fresh, reverse=reverse:
                           load_case(INPUTS / results / "results.json", room, INPUTS / manifest / "manifest.json",
                                     fresh=fresh, reverse=reverse))
    for group in ("generated", "reserved"):
        if group not in groups:
            continue
        from benchmarks.endpoint_walks import load_generated, list_generated

        for key in list_generated(generated_dir, reserved=group == "reserved"):
            for reverse in (False, True):
                yield (f"{group}/{key}{' rev' if reverse else ''}", group,
                       lambda key=key, reverse=reverse: load_generated(generated_dir, key, reverse=reverse))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--variants", nargs="+", default=["baseline", "today", "endpoints"])
    parser.add_argument("--groups", nargs="+", default=["shipped", "seminar", "generated"],
                        choices=["shipped", "shipped-fresh", "seminar", "generated", "reserved"])
    parser.add_argument("--generated", type=Path, default=Path("data/overnight-A/generated"))
    parser.add_argument("--only", help="substring filter on case names")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    variants = [variant_from_spec(spec) for spec in args.variants]
    lines = []
    for name, group, load in cases(args.groups, args.generated):
        if args.only and args.only not in name:
            continue
        start = time.perf_counter()
        report, room, run, events, context = load()
        loaded = time.perf_counter() - start
        for variant in variants:
            begin = time.perf_counter()
            result = evaluate_variant(run, events, context, variant, report["margin_m"])
            lines.append({"case": name, "group": group, "variant": variant.name, "detection": result["detection"],
                          "faded_moves": sum(end["store"] in ("faded", None) for end in result["ends"]),
                          "association": result["association"], "strict": result["strict"],
                          "load_s": round(loaded, 2), "verify_s": round(time.perf_counter() - begin, 2)})
            d, a, s = result["detection"], result["association"], result["strict"]
            print(f"{name:34} {variant.name:30} {d['hits']:2} hit {d['misses']:2} miss {d['false_alarms']:2} FA "
                  f"{d['withheld']:2} held({d['withheld_true']} true) | link {a['correct']} ok {a['wrong']} wrong "
                  f"{a['unresolved_both_ends']} split {a['one_end_only']} one | strict {s['hits']}/{s['false_alarms']}",
                  flush=True)
    (args.out / "lines.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf8")
    (args.out / "summary.md").write_text(summary(lines, [v.name for v in variants]), encoding="utf8")
    print(summary(lines, [v.name for v in variants]))


def summary(lines, names):
    keys = ("hits", "misses", "false_alarms", "withheld", "withheld_true")
    links = ("correct", "wrong", "unresolved_both_ends", "one_end_only")
    rows = ["| group | variant | hits | misses | FA | withheld (true) | links ok / wrong / split / one-end | strict hits/FA |",
            "| --- | --- | ---: | ---: | ---: | ---: | --- | ---: |"]
    for group in dict.fromkeys(line["group"] for line in lines):
        for name in names:
            chosen = [line for line in lines if line["group"] == group and line["variant"] == name]
            d = {k: sum(line["detection"][k] for line in chosen) for k in keys}
            a = {k: sum(line["association"][k] for line in chosen) for k in links}
            s = [sum(line["strict"][k] for line in chosen) for k in ("hits", "false_alarms")]
            rows.append(f"| {group} | {name} | {d['hits']} | {d['misses']} | {d['false_alarms']} | "
                        f"{d['withheld']} ({d['withheld_true']}) | {a['correct']} / {a['wrong']} / "
                        f"{a['unresolved_both_ends']} / {a['one_end_only']} | {s[0]}/{s[1]} |")
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    main()
