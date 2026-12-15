"""Markdown tables from move_pairing JSON rows: groups of cases, one line per variant and rule.

    python -m benchmarks.move_pairing_table data/move-pairing/shipped.json --variants baseline
"""

import argparse
import json
from pathlib import Path

KEYS = ("hits", "misses", "false_alarms", "withheld", "link_correct", "link_wrong", "link_swapped_identical",
        "move_paired", "move_split", "move_wrong", "move_one_end", "move_none", "strict_hits", "strict_false_alarms")
RULES = {"raw": None, "today": "verified_today", "per_end": "verified_per_end", "first": "verified_first",
         "linkveto": "verified_linkveto"}


def group_of(case):
    if case.startswith("synthetic:"):
        return "synthetic " + case.split(":", 1)[1].split("/")[0]
    if case.startswith("seminar-room-"):
        return "seminar walks (inward + perimeter)"
    return case


def tables(rows, variants, rules):
    groups = {}
    for row in rows:
        groups.setdefault(group_of(row["case"]), []).append(row)
    lines = ["| group (runs) | variant | rule | endpoint hits / misses / FA | withheld | links ok / wrong (identical swap) "
             "| truth moves paired / split / wrong / one end / none | strict hits / FA |",
             "| --- | --- | --- | --- | ---: | --- | --- | --- |"]
    for group, members in groups.items():
        for variant in variants:
            for rule in rules:
                total = dict.fromkeys(KEYS, 0)
                for row in members:
                    summary = row["variants"].get(variant)
                    if summary is None:
                        continue
                    summary = summary if RULES[rule] is None else summary.get(RULES[rule])
                    if summary is None:
                        break
                    for key in KEYS:
                        total[key] += summary.get(key, 0)
                else:
                    t = total
                    lines.append(f"| {group} ({len(members)}) | {variant} | {rule} | {t['hits']} / {t['misses']} / {t['false_alarms']} "
                                 f"| {t['withheld']} | {t['link_correct']} / {t['link_wrong']} ({t['link_swapped_identical']}) "
                                 f"| {t['move_paired']} / {t['move_split']} / {t['move_wrong']} / {t['move_one_end']} / {t['move_none']} "
                                 f"| {t['strict_hits']} / {t['strict_false_alarms']} |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+")
    parser.add_argument("--variants", nargs="+", default=["baseline"])
    parser.add_argument("--rules", nargs="+", default=list(RULES), choices=list(RULES))
    args = parser.parse_args()
    rows = [row for path in args.results for row in json.loads(path.read_text())["rows"]]
    print(tables(rows, args.variants, args.rules))


if __name__ == "__main__":
    main()
