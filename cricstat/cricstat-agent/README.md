# cricstat-agent

Ask the Analyst (PHL-4): the model, the [typed tools](../cricstat-tools/README.md) and the checks on a reply, run as a
LangGraph graph. No service yet: that comes with PHL-48. The [evals](../cricstat-evals/README.md) score it.

```
load memory -> answer -> check -> save
```

- **load** and **save** keep each conversation in the running program. PHL-46 makes it last.
- **answer** is the tool loop (`loop.py`): the model calls tools until it submits an answer. It is one step of the graph,
  so the model and tool calls are recorded in the turn, not as graph steps.
- **check** (`checks.py`) looks at where the figures came from:
  - Figures are stated but no tool has given data in this conversation: the visitor is asked to try again instead.
    Figures that are in the instructions, such as the data's end date, are allowed.
  - A number in no tool result is only noted, because some answers are calculated.

The loop, the providers, the spending cap, the instructions and the tools live here, and the evals import them, so
that what is scored is what visitors will get. The model is chosen by settings, as
[described for the evals](../cricstat-evals/README.md#running-a-model). Claude is called through `providers.py`, with
prompt caching; `langchain-anthropic` isn't used. LangSmith is turned off, whatever the environment says.

## Tests
Needs Python 3.12.
```
python -m pip install -r requirements-dev.txt
ruff check . && python -m pytest -q
```
The loop, providers and spending cap are tested with the runner, in `../cricstat-evals/tests/test_run.py`.
