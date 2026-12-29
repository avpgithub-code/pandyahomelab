# cricstat-agent

Ask the Analyst (PHL-4): the model, the [typed tools](../cricstat-tools/README.md) and the checks on a reply, run as a
LangGraph graph. No service yet: that comes with PHL-48. The [evals](../cricstat-evals/README.md) score it.

```
load memory -> answer -> check -> save memory
```

- **Memory** is loaded and saved by LangGraph's checkpointer: see [below](#memory).
- **answer** is the tool loop (`loop.py`): the model calls tools until it submits an answer. It is one step of the graph,
  so the model and tool calls are recorded in the turn, not as graph steps.
- **check** (`checks.py`) looks at where the figures came from:
  - Figures are stated but no tool has given data in this conversation: the visitor is asked to try again instead.
    Figures that are in the instructions, such as the data's end date, are allowed.
  - A number in no tool result is only noted, because some answers are calculated. In a follow-up, figures already
    shown to the visitor may be said again.

The loop, the providers, the spending cap, the instructions and the tools live here, and the evals import them, so
that what is scored is what visitors will get. The model is chosen by settings, as
[described for the evals](../cricstat-evals/README.md#running-a-model). Claude is called through `providers.py`, with
prompt caching; `langchain-anthropic` isn't used. LangSmith is turned off, whatever the environment says.

## Memory
Kept for each conversation:
- the last 6 questions, each with the reply the visitor saw. A withheld reply is kept as the "please ask again" line,
  not with its figures. A turn without a reply isn't kept.
- "Interpreted as": the players, teams and formats in question, worked out in code from the arguments of the tool
  calls, with no extra model call. What a turn says nothing about stays. It is returned as `Turn.about`, and the model
  is told it beside the next question.
- whether any data has been looked up, and when the conversation began.

Tool results and the model's own blocks are never written, so a follow-up looks figures up again. The model gets the
earlier exchanges as a note before the new question, not as turns of its own: shown its own replies without the
look-ups behind them, Haiku told visitors it had made the figures up.

`memory.saver(path)` saves to a SQLite file; without a path, conversations last as long as the program. A conversation
is deleted 30 days after its first question, even if it is still in use. That happens when the agent starts and then
once a day, on the next question. Deleted rows are overwritten.

## Traces
`tracing.py` sends each turn to a self-hosted [Phoenix](../../deployment/cricstat-agent/docker-compose.yml). Tracing is
off unless `PHOENIX_URL` is set and the agent is given it: `Agent(..., trace=tracing.from_env(settings))`.

One question is one trace: the question, the reply, "Interpreted as", cost, time and any note from the check, with each
model call (tokens, cost, what it asked for) and tool call (arguments, result) under it. The instructions and the rest of
what the model is sent are left out. A conversation is a Phoenix session. A trace is sent after the reply, on a thread of
its own, so a slow or stopped Phoenix never holds up or breaks an answer; that trace is lost, and a warning says so
without repeating the question.

Live traces go to the project `cricstat-agent`, which needs a retention policy of 30 days, set in Phoenix. It counts
from each question, so a trace can stay a little longer than the conversation's memory, which counts from the first one.

## Tests
Needs Python 3.12.
```
python -m pip install -r requirements-dev.txt
ruff check . && python -m pytest -q
```
The loop, providers and spending cap are tested with the runner, in `../cricstat-evals/tests/test_run.py`.
