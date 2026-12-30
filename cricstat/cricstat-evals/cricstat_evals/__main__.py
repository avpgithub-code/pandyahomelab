"""python -m cricstat_evals snapshot|verify|check|compare|run|report|traces"""
import argparse
import sys
from collections import Counter
from pathlib import Path

import httpx
from cricstat_agent import providers, tracing

from cricstat_evals import compare, gold, live, runs, snapshot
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
    s = sub.add_parser("run", help="ask a model the questions; LLM_* settings choose the model")
    s.add_argument("snapshot", type=Path)
    s.add_argument("results", type=Path, help="folder for all runs; the cap is on their total")
    s.add_argument("name", help="this run's name; the same name again goes on where it stopped")
    s.add_argument("--cases", type=Path, default=CASES)
    s.add_argument("--mode", choices=runs.MODES, default="tools")
    s.add_argument("--engine", choices=(*runs.ENGINES, "service"), default="loop",
                   help="the tool loop alone, the agent's graph around it, or the running service")
    s.add_argument("--url", default="http://127.0.0.1:8041", help="the service")
    s.add_argument("--phoenix", default="http://127.0.0.1:8042", help="the service's traces")
    s.add_argument("--skip", action="append", help="leave this question out")
    s.add_argument("--core", action="store_true", help="only the core questions")
    s.add_argument("--kind", action="append", choices=["single", "conversation", "clarify",
                                                       "refusal"])
    s.add_argument("--id", action="append")
    s.add_argument("--limit", type=int, help="this many, spread evenly")
    s.add_argument("--paid", action="store_true", help="yes, this run costs money")
    s.add_argument("--cap", type=float, help="dollars, for all runs in the folder together")
    s = sub.add_parser("report", help="a run's scores, marked again from its saved answers")
    s.add_argument("snapshot", type=Path)
    s.add_argument("run", type=Path, help="the run's folder")
    s.add_argument("--cases", type=Path, default=CASES)
    s = sub.add_parser("traces", help="load every run's saved traces into Phoenix")
    s.add_argument("results", type=Path, help="the folder for all runs")
    s.add_argument("--url", default="http://127.0.0.1:8042")
    s.add_argument("--project", default="cricstat-evals")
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
        elif a.cmd == "run":
            cases = runs.choose(load(a.cases), a.core, a.kind, a.id, a.limit, a.skip)
            if a.engine == "service":
                if a.mode != "tools":
                    raise runs.RunError("the service has only the tools")
                with (httpx.Client(base_url=a.url, trust_env=False) as http,
                      tracing.client(a.phoenix, 30) as phoenix):
                    end = live.run(cases, a.snapshot, a.results, a.name, http, phoenix, a.cap,
                                   a.paid)
            else:
                end = runs.run(cases, a.snapshot, a.results, a.name, providers.settings(),
                               a.mode, a.cap, a.paid, engine=a.engine)
            print(end)
            return 0 if end == "finished" else 3
        elif a.cmd == "traces":
            runs.load_traces(a.results, a.url, a.project)
        elif a.cmd == "report":
            print(runs.report(load(a.cases), a.snapshot, a.run))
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
    except (snapshot.SnapshotError, gold.GoldError, runs.RunError, ValueError, OSError,
            httpx.HTTPError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
