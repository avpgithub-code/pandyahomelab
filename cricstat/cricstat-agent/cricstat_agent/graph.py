"""The agent: a LangGraph graph around the tool loop.

    load memory -> answer (the loop) -> check -> save

The whole loop is one step, so the model and tool calls are in Turn.steps, not in the graph.
Memory lasts as long as the Agent does; PHL-46 makes it last longer."""
import time
import uuid
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from cricstat_agent import checks
from cricstat_agent.loop import Conversation, Toolset, Turn
from cricstat_agent.providers import Settings
from cricstat_agent.replies import Response
from cricstat_agent.spending import Ledger


class Memory:
    """What is kept of one conversation."""

    def __init__(self, talk: Conversation):
        self.talk = talk
        self.found: list = []        # data the tools have given so far


class State(TypedDict, total=False):
    thread: str
    question: str
    memory: Memory
    turn: Turn


class Agent:
    def __init__(self, provider, settings: Settings, tools: Toolset, ledger: Ledger,
                 clock=time.monotonic, sleep=time.sleep):
        self.tools = tools
        self._loop = (provider, settings, tools, ledger, clock, sleep)
        self._threads: dict[str, Memory] = {}
        g = StateGraph(State)
        steps = [("load", self._load), ("answer", self._answer), ("check", self._check),
                 ("save", self._save)]
        before = START
        for name, step in steps:
            g.add_node(name, step)
            g.add_edge(before, name)
            before = name
        g.add_edge(before, END)
        self.graph = g.compile()

    def ask(self, thread: str, question: str) -> Turn:
        """CapReached and a fatal ModelError go through, as in the loop."""
        # LangGraph brings LangSmith along. It isn't used, whatever the environment says.
        with tracing_context(enabled=False):
            return self.graph.invoke({"thread": thread, "question": question})["turn"]

    def conversation(self) -> "Thread":
        return Thread(self, uuid.uuid4().hex)

    def _load(self, state: State) -> State:
        memory = self._threads.get(state["thread"])
        return {"memory": memory or Memory(Conversation(*self._loop))}

    def _answer(self, state: State) -> State:
        return {"turn": state["memory"].talk.ask(state["question"])}

    def _check(self, state: State) -> State:
        turn, memory = state["turn"], state["memory"]
        given = turn.attempt.response
        if given is None:
            return {}
        found = memory.found + checks.found_by(turn.steps)
        if checks.from_memory(given, found, self.tools.system):
            note = "withheld, no data behind it: %s" % given.model_dump_json()
            attempt = turn.attempt.model_copy(update={"response": Response(
                outcome="refusal", values=[], text=checks.NO_DATA)})
            return {"turn": turn.model_copy(update={"attempt": attempt, "notes": [note]})}
        odd = checks.unmatched(given, found)
        if odd:
            note = "in no tool result: %s" % ", ".join(odd)
            return {"turn": turn.model_copy(update={"notes": [note]})}
        return {}

    def _save(self, state: State) -> State:
        memory = state["memory"]
        memory.found += checks.found_by(state["turn"].steps)
        self._threads[state["thread"]] = memory
        return {}


class Thread:
    """One conversation, asked like the loop's Conversation."""

    def __init__(self, agent: Agent, thread: str):
        self.agent, self.thread = agent, thread

    def ask(self, question: str) -> Turn:
        return self.agent.ask(self.thread, question)
