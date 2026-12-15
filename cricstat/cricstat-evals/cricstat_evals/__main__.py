"""python -m cricstat_evals snapshot|verify|check|compare"""
import argparse
import sys
from collections import Counter
from pathlib import Path

from cricstat_evals import compare, gold, snapshot
from cricstat_evals.cases import CASES, load


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="cricstat_evals")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot", help="freeze a copy of the databases")
    s.add_argument("source", type=Path, help="folder with cricstat.sqlite and forecast.sqlite")
    s.add_argument("parent", type=Path, help="where to put the snapshot folder")
    s = sub.add_parser("verify", help="check a snapshot's checksums")
    s.add_argument("snapshot", type=Path)
    s = sub.add_parser("check", help="load the questions and show their expected answers")
    s.add_argument("snapshot", type=Path)
    s.add_argument("--cases", type=Path, default=CASES)
    s = sub.add_parser("compare", help="check the expected answers against the real tools")
    s.add_argument("snapshot", type=Path)
    s.add_argument("--cases", type=Path, default=CASES)
    a = p.parse_args(argv)
    try:
        if a.cmd == "snapshot":
            print(snapshot.create(a.source, a.parent))
        elif a.cmd == "verify":
            print("%(name)s: unchanged" % snapshot.verify(a.snapshot))
        elif a.cmd == "compare":
            agreed, different, unchecked = compare.compare(load(a.cases), a.snapshot)
            print("\n".join(different))
            print("%d agree, %d differ, %d without a tool call: %s" % (
                agreed, len(different), len(unchecked), ", ".join(unchecked) or "-"))
            return 1 if different else 0
        else:
            cases = load(a.cases)
            for c_id, turns in gold.resolve_all(cases, a.snapshot).items():
                case = next(c for c in cases if c.id == c_id)
                for t, g in zip(case.turns, turns, strict=True):
                    print("%-28s %s" % (c_id, t.ask))
                    print("%-28s → %s: %s" % ("", "/".join(t.expect.outcome), "; ".join(
                        "%s%s = %s" % (v.label, " (optional)" if v.optional else "", v.value)
                        for v in g.values + g.options) or "-"))
            print("%d cases: %s" % (len(cases), dict(Counter(c.kind for c in cases))))
    except (snapshot.SnapshotError, gold.GoldError, ValueError, OSError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
