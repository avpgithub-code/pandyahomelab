"""The agent: a LangGraph graph around the tool loop.

    answer (the loop) -> check -> save

The whole loop is one step, so the model and tool calls are in Turn.steps, not in the graph. The
checkpointer loads a conversation before the first step and saves it after the last. What it saves
is the plain data in State; the question and the turn are never written."""
import time
import uuid
from collections.abc import Callable
from typing import Annotated, TypedDict

from langgraph.channels.untracked_value import UntrackedValue
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from cricstat_agent import checks, memory
from cricstat_agent.loop import CHECKING, Conversation, Toolset, Turn
from cricstat_agent.providers import Settings
from cricstat_agent.replies import Response
from cricstat_agent.spending import Ledger

DAY = 86400


class State(TypedDict, total=False):
    question: Annotated[str, UntrackedValue]
    turn: Annotated[Turn, UntrackedValue]        # holds the raw tool results
    progress: Annotated[Callable | None, UntrackedValue]
    exchanges: list[dict]                        # question, and the reply the visitor saw
    about: dict                                  # "Interpreted as"
    found: bool                                  # data has been looked up
    started: float                               # seconds since 1970


class Agent:
    def __init__(self, provider, settings: Settings, tools: Toolset, ledger: Ledger,
                 clock=time.monotonic, sleep=time.sleep, checkpointer=None, today=time.time,
                 trace=None):
        """`trace`: called with the conversation's id and each turn, as tracing.Phoenix is."""
        self.tools, self.today, self.trace = tools, today, trace
        self._loop = (provider, settings, tools, ledger, clock, sleep)
        self.saved = checkpointer or memory.saver()
        g = StateGraph(State)
        before = START
        for name, step in [("answer", self._answer), ("check", self._check), ("save", self._save)]:
            g.add_node(name, step)
            g.add_edge(before, name)
            before = name
        g.add_edge(before, END)
        self.graph = g.compile(checkpointer=self.saved)
        self.forget_old()

    def ask(self, thread: str, question: str,
            progress: Callable[[str], None] | None = None) -> Turn:
        """CapReached and a fatal ModelError go through, as in the loop, which `progress` is for."""
        if self.today() - self._forgot >= DAY:
            self.forget_old()
        config = {"configurable": {"thread_id": thread}}
        started = self.graph.get_state(config).values.get("started")
        if started is not None and self._old(started):
            self.saved.delete_thread(thread)
        # LangGraph brings LangSmith along. It isn't used, whatever the environment says.
        with tracing_context(enabled=False):
            # "exit": one checkpoint for each turn, none between the steps.
            turn = self.graph.invoke({"question": question, "progress": progress}, config,
                                     durability="exit")["turn"]
        if self.trace:
            self.trace(thread, turn)
        return turn

    def conversation(self) -> "Thread":
        return Thread(self, uuid.uuid4().hex)

    def forget_old(self) -> int:
        """Delete conversations begun more than memory.DAYS ago. Gives back how many."""
        ages: dict[str, float] = {}
        for c in self.saved.list(None):
            thread = c.config["configurable"]["thread_id"]
            started = c.checkpoint["channel_values"].get("started", 0)     # 0: nothing was saved
            ages[thread] = max(ages.get(thread, 0), started)
        old = [t for t, started in ages.items() if self._old(started)]
        for thread in old:
            self.saved.delete_thread(thread)
        conn = getattr(self.saved, "conn", None)
        if old and conn:                                 # or they stay in SQLite's side file
            with self.saved.lock:                        # another question may be saving
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self._forgot = self.today()
        return len(old)

    def _old(self, started: float) -> bool:
        return self.today() - started > memory.DAYS * DAY

    def _answer(self, state: State) -> State:
        talk = Conversation(*self._loop, context=memory.for_model(
            state.get("about", {}), state.get("exchanges", [])), progress=state.get("progress"))
        return {"turn": talk.ask(state["question"])}

    def _check(self, state: State) -> State:
        turn = state["turn"]
        given = turn.attempt.response
        if given is None:
            return {}
        if state.get("progress"):
            state["progress"](CHECKING)
        found, before = checks.found_by(turn.steps), state.get("found", False)
        if not before and checks.from_memory(given, found, self.tools.system):
            note = "withheld, no data behind it: %s" % given.model_dump_json()
            attempt = turn.attempt.model_copy(update={"response": Response(
                outcome="refusal", values=[], text=checks.NO_DATA)})
            return {"turn": turn.model_copy(update={"attempt": attempt, "notes": [note]})}
        if before:                   # figures already shown may be said again
            found = found + [e["values"] for e in state.get("exchanges", [])]
        odd = checks.unmatched(given, found)
        if odd:
            note = "in no tool result: %s" % ", ".join(odd)
            return {"turn": turn.model_copy(update={"notes": [note]})}
        return {}

    def _save(self, state: State) -> State:
        """A turn without a reply changes nothing."""
        turn, about = state["turn"], state.get("about", {})
        out: State = {"started": state.get("started") or self.today()}
        given = turn.attempt.response
        forecast = False
        if turn.attempt.status == "ok" and given:
            about = memory.interpreted(about, turn.steps)
            earlier = state.get("exchanges", [])
            # With nothing looked up, a reply can only repeat what the last one said.
            forecast = memory.from_predictor(turn.steps) or bool(
                not checks.found_by(turn.steps) and earlier and earlier[-1].get("forecast"))
            exchange = {"question": state["question"], "forecast": forecast, **given.model_dump()}
            out |= {"about": about,
                    "exchanges": [*state.get("exchanges", []), exchange][-memory.KEEP:],
                    "found": state.get("found", False) or bool(checks.found_by(turn.steps))}
        # A label for figures: a clarification or a refusal gives none.
        out["turn"] = turn.model_copy(update={
            "about": memory.shown(about),
            "forecast": forecast and given.outcome == "answer"})
        return out


class Thread:
    """One conversation, asked like the loop's Conversation."""

    def __init__(self, agent: Agent, thread: str):
        self.agent, self.thread = agent, thread

    def ask(self, question: str) -> Turn:
        return self.agent.ask(self.thread, question)
