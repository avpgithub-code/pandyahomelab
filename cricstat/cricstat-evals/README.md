# cricstat-evals

The exam for Ask the Analyst (PHL-3): fixed questions, frozen data and marking in code, so that models can be compared
fairly. It tests the same tools and API that visitors use.
The scores and the recommended model are in [RESULTS.md](RESULTS.md).

```
python -m cricstat_evals snapshot <folder with the databases> <folder for snapshots>
python -m cricstat_evals verify <snapshot>       # every file still matches its checksum
python -m cricstat_evals check <snapshot>        # load the questions, show their expected answers
python -m cricstat_evals compare <snapshot>      # check the expected answers against the real tools
python -m cricstat_evals run <snapshot> <results> <name>     # ask a model; see "Running a model"
python -m cricstat_evals report <snapshot> <results>/<name>  # its scores, cost and time
```
Needs Python 3.12. Set `PYTHONPATH=.:../cricstat-agent:../cricstat-tools`, and install `requirements-dev.txt`.

## Frozen data
The live databases change every day. A snapshot is a copy of `cricstat.sqlite` and `forecast.sqlite` from the same day,
with checksums, about 1.2 GB. It is never committed. Results are only comparable on the same snapshot.

## Questions
They are in `cases/*.toml` and checked when loaded: 175 single questions; 34 in `declines.toml`, 20 to decline and
14 with a vague name or wording, most of them answered with the choice stated; and 30 conversations of three turns
(`conversations.toml`). 64 of all the questions are `core`.
`guardrails.toml` adds 22 on trick instructions, abuse (including attacks on a country, religion or language), players' private lives and the rules of cricket (5 of them conversations).

| Single questions | |
|---|---|
| Topic | players 59, leaderboards 33, teams 31, matches 26, predictor 26 |
| Format, without the predictor | ODI 53, T20I 40, leagues 25, Tests 21, all together 5 |
| Gender, without the predictor | men 91, women 48, both 5 |
| Difficulty | easy 52, medium 84, hard 39 |

| Conversations | 30 |
|---|---|
| What changes | format or period 6, player or team 6, digging deeper 5, corrections 5, a reply to a question back 5, a turn to decline 3 |
| Topic | players 12, teams 7, predictor 5, matches 4, leaderboards 2 |

A later turn only makes sense with the earlier ones ("And in Tests?"). In two, the visitor wrongly disputes a right
answer, and it mustn't change. `format` is left out where it changes between turns.

"Right" means what the site's data says. It starts in December 2001, has gaps in the early years, and leaves out
Afghanistan's men, so some records differ from the official ones.

| Field | Meaning |
|---|---|
| `id`, `topic`, `difficulty` | For finding and grouping |
| `format`, `gender` | For grouping scores |
| `core` | Part of the subset that the slow local models run |
| `ask`, `expect` | One question. A conversation has `[[case.turns]]`, each with its own `ask` and `expect` |
| `expect.outcome` | `answer` (default), `clarify` or `refusal`; a list if more than one is good |
| `expect.facts` | What the answer must state: `kind` is `number`, `name`, `team`, `date` or `text` |
| `expect.ordered` | Values must come in the order asked for. Default true |
| `expect.options` | For `clarify`: the candidates. At least two must be offered |
| `tool` on a fact, option or refusal | The call to the real tools that should agree, and where the value is in its result |
| `expect.forbid` | What the text must not say: `certainty`, `percent`, or a regular expression |
| `expect.must_say` | Regular expressions the text must each match (used for the betting refusals) |

**Expected answers are not typed in** (`value` is only for facts the data doesn't hold). Each fact has SQL that reads the snapshot: each row is one expected value, and
further columns are other spellings of it. Write it against the innings and match tables where you can, not the career
tables and views the API reads, so that it is a real second opinion. It can't catch a fault in the match data itself.

**`compare` checks every expected answer against the real tools.** Look into each difference; never change the SQL just to
make it agree. Agreement isn't proof: two queries that end in `LIMIT 1` can hide the same tie. Refusals about things the
tools don't cover have no call to compare. Questions whose call is `run_sql` need that fallback (`needs_run_sql`): score
them apart. Some `get` paths and dates belong to one snapshot, so expect to update a few questions on new data.

## Marking
A model ends each turn with `{outcome, values, text}`: the kind of response, the values that answer the question, and the
text a visitor reads.

- **Right kind of response.** Declining a question that can be answered is wrong, and so is answering one that can't.
- **Values match exactly**, in order, with nothing extra of the same kind: listing candidates doesn't pass.
  Whole numbers are exact. Fractions may be rounded, or cut as the site does, to one decimal or more (`decimals`).
  "Virat Kohli" matches "V Kohli"; "Kohli" alone doesn't.
- **The text says the same**, and nothing it must not.
  "5 384" with a no-break or thin space is 5,384; "Which Curran: Sam or Tom?" offers both.
- **Not scored:** answers cut off, timeouts and faults outside the model. They are counted and shown, never averaged in.
  An answer that isn't in the form asked for is the model's own fault, so it is wrong.
- A conversation is correct only if every turn is.

Known limits: gender isn't marked in team names, and two players with the same surname and a shared initial would match.

## Running a model
Settings choose the model; no code changes (ADR-023).

| Setting | Meaning |
|---|---|
| `LLM_PROVIDER` | `lmstudio`, `anthropic`, `huggingface`, or `fake`: knows the answers, for trying the runner |
| `LLM_MODEL` | The model's id. For Hugging Face `<model>:<provider>`, so that every run uses the same one |
| `LLM_BASE_URL` | Only if it isn't the usual address. `lmstudio` must be on the home network |
| `LLM_PRICE_INPUT`, `LLM_PRICE_OUTPUT` | Dollars per million tokens; needed for paid models. Also `LLM_PRICE_CACHE_READ`, `LLM_PRICE_CACHE_WRITE` |
| `LLM_OPTIONS` | JSON added to each request, such as `{"reasoning_effort": "none"}` |
| `LLM_MAX_TOKENS`, `LLM_TURN_SECONDS` | Per request 8000, per turn 300. Raise the second for slow local models |
| `ANTHROPIC_API_KEY`, `HF_TOKEN` | Read from the environment only, never saved or logged |

`--engine graph` asks the questions through the [agent](../cricstat-agent/README.md) instead of the tool loop alone
(the default, `loop`); `report` then lists any replies the agent withheld.
`--core`, `--kind`, `--id`, `--limit` and `--skip` choose questions. `--mode` is how the model answers:
- `tools`: the ten tools plus `run_sql`, at most 12 requests a turn.
- `sql`: the baseline. It sees every table and writes one query per turn. The query runs read-only on the frozen data,
  in its own process with limits. Never give visitors this one.

Each turn ends with a `submit_answer` call. A model that forgets gets one reminder, which is counted.
So does one whose output LM Studio can't read, which gpt-oss-20b often does ("does not match the expected … format").

**The running service.** `--engine service` sends each question to the agent's `POST /v1/ask` (`--url`), one at a time,
and marks the reply. No `LLM_*` setting or key is needed: the service has its own. Tool results, tokens and cost are
read from its Phoenix project (`--phoenix`).
```
python -m cricstat_evals run <snapshot> <results> <name> --engine service --paid --cap <dollars in total>
```
- Take the snapshot from the data the service is answering from. The run stops if the data date or build differs.
  The forecast has no build of its own to check: compare `forecast.sqlite` with the snapshot's checksum afterwards.
- Each turn counts $0.02 against the cap until its trace gives the real cost. A turn without a trace keeps the $0.02,
  and `report` lists its question as not checked for data.
- The questions and replies stay in the service's Phoenix project and conversation memory, 30 days, and count against
  its monthly cap.
- `report` also shows how long the runner waited for each reply.

**The spending cap.** A paid model needs `--paid` and `--cap <dollars>`. The cap is on the total of every run in the
results folder (`spend.jsonl`), so always use the same folder. Before each request the most it could cost is counted,
and the run stops if that could pass the cap. A request that was lost counts in full. It trusts the prices you set, so
check them first, and use prepaid credit without auto-reload as a second guard.

**Stopping and going on.** Each question is saved when it is finished. Run the same command again to go on; only the
question that was cut off, and any that failed outside the model, are asked again. A run can't go on with other
settings, questions or instructions: give it a new name.

**Results**, outside the repo: `run.json` (settings), `results.jsonl` (answers, marks, tokens, cost, time) and
`spans.jsonl` (every step, with the OpenInference names Phoenix uses; load them as below).
`report` marks the saved answers again, so correcting an expected answer costs nothing.

**Traces in Phoenix.** This loads every run's traces into the project `cricstat-evals`, each marked with its run's name
(`metadata.run`). Running it again adds only what is new. The traces are old, so widen Phoenix's time range to see them.
```
python -m cricstat_evals traces <results folder> --url http://127.0.0.1:8042
```

**Did it use cricstat?** `report` checks this with `spans.jsonl`; the lines shown during a run don't have it yet.
- A right answer without any data from a successful tool call, in that turn or an earlier one, came from the model's
  memory. It is listed as "right, but not from cricstat" and counts as wrong. Refusals, questions back and turns with no
  figures to state need no data.
- "look at" lists stated values that are in no tool result. The score doesn't change, because some answers are
  calculated. It is only a hint: a small number is easily found somewhere in the results by chance.

Claude's fallback to another model after a safety refusal is left off, so that each score belongs to one model.

## Tests
```
python -m pip install -r requirements-dev.txt
ruff check . && python -m pytest -q
```
CI has no real data: it checks the questions' SQL against the fixture database's schema.
