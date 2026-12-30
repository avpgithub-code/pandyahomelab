# cricstat-agent

Ask the Analyst (PHL-4): the model, the [typed tools](../cricstat-tools/README.md) and the checks on a reply, run as a
LangGraph graph, behind a [private service](#service). The [evals](../cricstat-evals/README.md) score it.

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
is deleted 30 days after its first question, even if it is still in use. The service checks when it starts and then every
hour, whether or not anyone is asking; earlier days' visitor counts go at the same time. Deleted rows are overwritten.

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

## Service
`cricstat_agent/service.py` puts the agent behind HTTP, for the home server only: it has no login, and
[compose](../../deployment/cricstat-agent/docker-compose.yml) publishes it on `127.0.0.1:8041`.

| Request | Gives |
|---|---|
| `POST /v1/ask` `{"question": "...", "conversation_id": "..."}` | `conversation_id`, `outcome`, `text`, `values`, `interpreted_as`, `forecast` (the figures are the predictor's), `remaining_today`. Leave the ID out to start a conversation. |
| `POST /v1/ask/stream`, the same body | Server-Sent Events: `progress` steps in fixed words, then `answer` (as above) or `error` ([F5 §5.1](../docs/F5-api-contract.md)) |
| `GET /v1/quota` | `remaining_today`, `limit_today`, `resets_at` |
| `GET /v1/health` | 200 when the settings, the statistics API and the database are there. `off` says whether the service is switched off. The model isn't called. |

- Only `application/json` is taken, and only under the names `127.0.0.1`, `localhost` and `cricstat-agent`, so that a
  web page opened elsewhere can't use it through a forwarded port.
- A question is at most 500 characters. A conversation takes one at a time (409), the service two at a time (503).
- Spending is capped for each calendar month (UTC), $5 unless `AGENT_MONTHLY_CAP_USD` says otherwise, on top of the
  Console workspace's own limit. The records and the conversations are in the `/data` volume.
- Questions are not logged.
- Anything on the home server, including other containers on the cricstat network, can ask questions. A public address
  is PHL-54.

### Limits for a public page
- **A day:** $0.25 of spending for everyone together (`AGENT_DAILY_CAP_USD`), beside the monthly cap. Over it, 429.
- **A visitor:** 20 questions a day (`AGENT_VISITOR_DAILY`), then 429. A question counts when a reply comes back,
  a refusal included, not when the service fails. Only requests from the web server (`AGENT_PROXY`) are counted,
  by the address Cloudflare gives (`CF-Connecting-IP`; for IPv6 its /64). No address is stored: a hash under a
  key made for the day, both deleted when the day is over, at the next question or start.
- **Days** end at midnight UTC.
- **Switching it off** takes effect at the next question, with no restart. Every question then gets 503:
  ```
  sudo docker exec cricstat-agent touch /data/off      # off
  sudo docker exec cricstat-agent rm /data/off         # on again
  ```

`python -m cricstat_agent.service selftest` checks the data, a typed tool, a SQL query, the conversation file and that
the key can use the model. It asks no question, so it costs nothing. It can't tell whether the account has credit.

## Deploying
CI publishes the image after approval ([workflow](../../.github/workflows/cricstat-agent-publish.yml)). On the NAS,
[cd-pull.sh](../../deployment/cricstat-agent/cd-pull.sh) pulls it, runs `selftest` on it, starts it and puts the
previous image back if it isn't healthy. It is run by hand; there is no scheduled task yet.

The key goes in `/volume1/llm/agent/agent.env` (mode 600). Another model can be set there with `LLM_MODEL`, together
with its four `LLM_PRICE_*` values ([settings](../cricstat-evals/README.md#running-a-model)).

To see the rollback work, deploy an image that passes `selftest` but stops as soon as it starts:
```
printf 'FROM cricstat-agent:latest\nCMD ["selftest"]\n' | sudo docker build -t cricstat-agent:broken -
sudo env AGENT_IMAGE=cricstat-agent:broken sh cd-pull.sh
```
It should say `rolled back: restored ...` and leave the service healthy.

## Tests
Needs Python 3.12.
```
python -m pip install -r requirements-dev.txt
ruff check . && python -m pytest -q
```
The loop, providers and spending cap are tested with the runner, in `../cricstat-evals/tests/test_run.py`.
