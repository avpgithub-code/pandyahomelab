"""A run: questions asked of one model, saved as plain files.

<results folder>/spend.jsonl       what every run cost; the cap is on its total
<results folder>/<run>/run.json    the settings; a run can only go on with the same ones
                       results.jsonl  a line per finished question: answers, marks, tokens, cost
                       spans.jsonl    the same as traces, with the field names Phoenix uses"""
import fcntl
import hashlib
import json
import re
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cricstat_agent import providers
from cricstat_agent.graph import Agent
from cricstat_agent.loop import Conversation, Toolset, Turn
from cricstat_agent.providers import ModelError, Settings, SettingsError
from cricstat_agent.spending import CapReached, Ledger, append, whole_lines

from cricstat_evals import gold, snapshot, sources, toolsets
from cricstat_evals.cases import Case
from cricstat_evals.fake import Fake
from cricstat_evals.gold import Gold
from cricstat_evals.marking import Attempt, Mark, mark, mark_case
from cricstat_evals.scores import score

IN_A_ROW = 5                     # faults outside the model before the run gives up
MODES = ("tools", "sql")
ENGINES = ("loop", "graph")      # the tool loop alone, or the agent's graph around it


class RunError(Exception):
    pass


def choose(cases: list[Case], core: bool = False, kinds: list[str] | None = None,
           ids: list[str] | None = None, limit: int | None = None) -> list[Case]:
    """`limit` takes questions spread evenly over the list, so that every topic is in it."""
    unknown = set(ids or ()) - {c.id for c in cases}
    if unknown:
        raise RunError("no such question: %s" % ", ".join(sorted(unknown)))
    out = [c for c in cases if (c.core or not core) and (not kinds or c.kind in kinds)
           and (not ids or c.id in ids)]
    if limit and limit < len(out):
        out = [out[i * len(out) // limit] for i in range(limit)]
    if not out:
        raise RunError("no questions chosen")
    return out


def _digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def describe(cases: list[Case], s: Settings, mode: str, tools: Toolset, folder: Path,
             engine: str = "loop") -> dict:
    """Everything that has to stay the same for the results to belong together."""
    return {"settings": s.model_dump(), "mode": mode, "engine": engine,
            "snapshot": snapshot.manifest(folder)["name"],
            "cases": [c.id for c in cases],
            "questions": _digest([[t.ask for t in c.turns] for c in cases]),
            "prompt": _digest([tools.system, tools.schemas])}


@contextmanager
def _opened(folder: Path, about: dict):
    """The run's folder, for this process alone."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunError("%s is already running" % folder.name) from None
        path = folder / "run.json"
        if path.exists():
            before = {"engine": "loop", **json.loads(path.read_text())}     # older runs
            changed = [k for k in about if before.get(k) != about[k]]
            if changed:
                raise RunError("%s was started with different %s; use a new name" % (
                    folder.name, ", ".join(changed)))
        else:
            part = path.with_suffix(".part")
            part.write_text(json.dumps(about, indent=2) + "\n")
            part.rename(path)
        yield


def finished(folder: Path) -> dict[str, dict]:
    """The latest result of each question. One that failed outside the model is asked again."""
    latest = {r["case"]: r for r in whole_lines(Path(folder) / "results.jsonl")}
    return {i: r for i, r in latest.items()
            if not any(t["attempt"]["status"] == "error" for t in r["turns"])}


def ask(case: Case, talk: Conversation) -> list[Turn]:
    """Stops at a turn without an answer: the later ones need it."""
    turns = []
    for t in case.turns:
        turns.append(talk.ask(t.ask))
        if turns[-1].attempt.status != "ok":
            break
    return turns


def marks(case: Case, golds: list[Gold], attempts: list[Attempt]) -> list[Mark]:
    asks = [t.ask for t in case.turns]
    return [mark(case.turns[n].expect, golds[n], a, " ".join(asks[:n + 1]))
            for n, a in enumerate(attempts)]


def run(cases: list[Case], folder: Path, results: Path, name: str, s: Settings, mode: str = "tools",
        cap: float | None = None, paid: bool = False, provider=None, say=print,
        engine: str = "loop") -> str:
    """Ask every question not yet answered. Gives back 'finished', or why it stopped."""
    if mode not in MODES:
        raise RunError("mode must be one of: %s" % ", ".join(MODES))
    if engine not in ENGINES:
        raise RunError("engine must be one of: %s" % ", ".join(ENGINES))
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,79}", name):
        raise RunError("a run's name has only small letters, digits, dots and dashes")
    if s.paid and not (paid and cap and cap > 0):
        raise SettingsError("%s costs money: give --paid and --cap <dollars in total>" % s.model)
    results = Path(results)
    results.mkdir(parents=True, exist_ok=True)
    if provider is None and s.provider != "fake":
        provider = providers.connect(s)
    snapshot.verify(folder)
    golds = gold.resolve_all(cases, folder)
    provider = provider or Fake(cases, golds)
    # Pretend money is kept apart from real money.
    ledger = Ledger(results / ("spend-fake.jsonl" if s.provider == "fake" else "spend.jsonl"),
                    cap or 0, name)
    with snapshot.api(folder) as api:
        tools = toolsets.typed(folder, api) if mode == "tools" else toolsets.text_to_sql(folder)
        out = results / name
        agent = Agent(provider, s, tools, ledger) if engine == "graph" else None
        with _opened(out, describe(cases, s, mode, tools, folder, engine)):
            whole_lines(out / "spans.jsonl")
            done, failed = finished(out), 0
            for n, case in enumerate(cases, 1):
                if case.id in done:
                    continue
                try:
                    talk = (agent.conversation() if agent
                            else Conversation(provider, s, tools, ledger))
                    turns = ask(case, talk)
                except CapReached as e:
                    return "stopped at the spending cap: %s" % e
                except ModelError as e:
                    return "stopped: the provider refused: %s" % e
                given = marks(case, golds[case.id], [t.attempt for t in turns])
                whole = mark_case(given)
                trace = uuid.uuid4().hex
                append(out / "spans.jsonl", *spans(case, turns, given, trace, s))
                append(out / "results.jsonl", {
                    "case": case.id, "trace": trace, "verdict": whole.verdict,
                    "reasons": whole.reasons,
                    "usd": sum(t.usd for t in turns),
                    "turns": [{**t.model_dump(exclude={"steps"}), "mark": m.model_dump(),
                               "tools": [x["name"] for x in t.steps if x["kind"] == "tool"]}
                              for t, m in zip(turns, given, strict=True)]})
                say("%d/%d %-30s %-10s %5.1f s%s  %s" % (
                    n, len(cases), case.id, whole.verdict, sum(t.seconds for t in turns),
                    "  $%.4f" % sum(t.usd for t in turns) if s.paid else "",
                    "; ".join(whole.reasons)[:160]))
                failed = failed + 1 if turns[-1].attempt.status == "error" else 0
                if failed == IN_A_ROW:
                    return "stopped: %d questions in a row failed outside the model: %s" % (
                        failed, turns[-1].attempt.detail)
    return "finished"


# ── traces ──
def _span(name: str, kind: str, trace: str, parent: str | None, start: str, seconds: float,
          ok: bool, **attributes) -> dict:
    end = datetime.fromisoformat(start) + timedelta(seconds=seconds)
    return {"name": name, "span_kind": kind, "parent_id": parent, "start_time": start,
            "end_time": end.astimezone(UTC).isoformat(timespec="milliseconds"),
            "status_code": "OK" if ok else "ERROR",
            "context.trace_id": trace, "context.span_id": uuid.uuid4().hex[:16],
            **{"attributes." + k.replace("__", "."): v for k, v in attributes.items()
               if v is not None}}


def spans(case: Case, turns: list[Turn], given: list[Mark], trace: str, s: Settings) -> list[dict]:
    """OpenInference names: a chain per question, an agent per turn, then model and tool calls."""
    top = _span(case.id, "CHAIN", trace, None, turns[0].started,
                (datetime.fromisoformat(turns[-1].started)
                 - datetime.fromisoformat(turns[0].started)).total_seconds() + turns[-1].seconds,
                turns[-1].attempt.status == "ok", session__id=trace,
                metadata={"case": case.id, "topic": case.topic, "kind": case.kind,
                          "difficulty": case.difficulty})
    out = [top]
    for n, (t, m) in enumerate(zip(turns, given, strict=True), 1):
        a = t.attempt
        turn = _span("turn %d" % n, "AGENT", trace, top["context.span_id"], t.started, t.seconds,
                     a.status == "ok", session__id=trace, input__value=t.ask,
                     output__value=a.response.model_dump_json() if a.response else a.detail,
                     metadata={"verdict": m.verdict, "reasons": m.reasons, "usd": t.usd,
                               "status": a.status, "reminded": t.reminded,
                               **({"notes": t.notes} if t.notes else {})})
        out.append(turn)
        for x in t.steps:
            base = (trace, turn["context.span_id"], x["started"], x["seconds"])
            if x["kind"] == "tool":
                out.append(_span(x["name"], "TOOL", *base, not x["failed"], tool__name=x["name"],
                                 input__value=json.dumps(x["args"], ensure_ascii=False),
                                 output__value=x["result"]))
                continue
            u = providers.Usage(**(x.get("usage") or {}))
            into = u.input + u.cache_read + u.cache_write
            out.append(_span(
                "model", "LLM", *base, "error" not in x, llm__model_name=t.model or s.model,
                llm__provider=s.provider, llm__token_count__prompt=into,
                llm__token_count__completion=u.output, llm__token_count__total=into + u.output,
                llm__token_count__prompt_details__cache_read=u.cache_read,
                llm__token_count__prompt_details__cache_write=u.cache_write,
                llm__cost__total=x["usd"],
                output__value=x.get("error") or json.dumps(
                    {"text": x["text"], "calls": x["calls"]}, ensure_ascii=False)))
    return out


# ── report ──
def report(cases: list[Case], folder: Path, out: Path) -> str:
    """The scores, marked again from the saved answers: a corrected question needs no new run."""
    about = json.loads((Path(out) / "run.json").read_text())
    if about["snapshot"] != snapshot.manifest(folder)["name"]:
        raise RunError("the run used snapshot %s" % about["snapshot"])
    saved = {r["case"]: r for r in whole_lines(Path(out) / "results.jsonl")}
    by_id = {c.id: c for c in cases}
    gone = [i for i in saved if i not in by_id or [t["ask"] for t in saved[i]["turns"]]
            != [t.ask for t in by_id[i].turns][:len(saved[i]["turns"])]]
    asked = [by_id[i] for i in about["cases"] if i in saved and i not in gone]
    golds = gold.resolve_all(asked, folder)
    found = sources.results(out)
    given, unseen, untraced = {}, {}, []
    for c in asked:
        attempts = [Attempt.model_validate(t["attempt"]) for t in saved[c.id]["turns"]]
        turn_marks = marks(c, golds[c.id], attempts)
        if saved[c.id]["trace"] in found:
            facts = [any(not f.optional for f in t.expect.facts) for t in c.turns]
            turn_marks, unseen[c.id] = sources.check(attempts, turn_marks,
                                                     found[saved[c.id]["trace"]], facts)
        else:
            untraced.append(c.id)
        given[c.id] = mark_case(turn_marks)
    turns = [t for r in saved.values() for t in r["turns"]]
    lines = ["%s (%s), %s, %s" % (about["settings"]["model"], about["settings"]["provider"],
                                  about["mode"], about["snapshot"]),
             "%d of %d questions asked" % (len(saved), len(about["cases"]))]
    if gone:
        lines.append("left out, the question has changed since: %s" % ", ".join(gone))
    fallback = about["mode"] == "tools"
    groups = [("", [c for c in asked if not (fallback and c.needs_run_sql)]),
              ("needs run_sql: ", [c for c in asked if fallback and c.needs_run_sql])]
    for title, some in groups:
        found = score(some, {c.id: given[c.id] for c in some})
        for group, x in sorted(found.items()) if not title else [
                ("all", found["all"])] if some else []:
            lines.append("%-30s %3d of %3d right%s%s" % (
                title + group, x.correct, x.correct + x.wrong,
                "  %3.0f%% (%.0f-%.0f%%)" % (100 * x.accuracy, *(100 * i for i in x.interval))
                if x.interval else "", "  %d not scored" % x.not_scored if x.not_scored else ""))
    seconds = sorted(t["seconds"] for t in turns)
    used = sum((providers.Usage(**t["usage"]) for t in turns), providers.Usage())
    lines.append("tokens: %d in, %d from cache, %d written to cache, %d out" % (
        used.input, used.cache_read, used.cache_write, used.output))
    if turns:
        lines.append("time per turn: %.1f s typical, %.1f s longest; reminded %d times" % (
            seconds[len(seconds) // 2], seconds[-1], sum(t["reminded"] for t in turns)))
    typed = sum(bool(t["attempt"].get("as_text")) for t in turns)
    lines.append("written as plain text, not by tool call (counted as answers): %d of %d turns"
                 % (typed, len(turns)))
    hidden = [i for i, m in given.items() if m.notes]
    lines.append("right by the visible text, hidden values off (counted as right): %s" % (
        "%d: %s" % (len(hidden), ", ".join(hidden)) if hidden else "none"))
    if about.get("engine") == "graph":
        held = [i for i, r in saved.items() if any(
            n.startswith("withheld") for t in r["turns"] for n in t.get("notes", []))]
        lines.append("agent graph; replies withheld for having no data: %s" % (
            "%d: %s" % (len(held), ", ".join(held)) if held else "none"))
    lines.append("cost of the saved answers: $%.4f" % sum(r["usd"] for r in saved.values()))
    memory = [i for i, m in given.items()
              if m.reasons and all(r.endswith(sources.FROM_MEMORY) for r in m.reasons)]
    lines.append("%s, so not counted as right: %s" % (
        sources.FROM_MEMORY, "%d: %s" % (len(memory), ", ".join(memory)) if memory else "none"))
    if untraced:
        lines.append("no trace, so not checked for that: %s" % ", ".join(untraced))
    lines += ["wrong: %s: %s" % (i, "; ".join(m.reasons)[:300])
              for i, m in given.items() if m.verdict == "wrong" and i not in memory]
    lines += ["look at: %s: in no tool result: %s" % (i, "; ".join(v)[:300])
              for i, v in unseen.items() if v and given[i].verdict == "correct"]
    return "\n".join(lines)
