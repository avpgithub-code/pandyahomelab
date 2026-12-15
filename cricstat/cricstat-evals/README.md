# cricstat-evals

The exam for Ask the Analyst (PHL-3): fixed questions, frozen data and marking in code, so that models can be compared
fairly. It tests the same tools and API that visitors use. Running models comes with PHL-30; nothing here calls one.

```
python -m cricstat_evals snapshot <folder with the databases> <folder for snapshots>
python -m cricstat_evals verify <snapshot>       # every file still matches its checksum
python -m cricstat_evals check <snapshot>        # load the questions, show their expected answers
```
Needs Python 3.12. Set `PYTHONPATH=.:../cricstat-tools`, and install `requirements-dev.txt`.

## Frozen data
The live databases change every day. A snapshot is a copy of `cricstat.sqlite` and `forecast.sqlite` from the same day,
with checksums, about 1.2 GB. It is never committed. Results are only comparable on the same snapshot.

## Questions
They are in `cases/*.toml` and checked when loaded.

| Field | Meaning |
|---|---|
| `id`, `topic`, `difficulty` | For finding and grouping |
| `core` | Part of the subset that the slow local models run |
| `ask`, `expect` | One question. A conversation has `[[case.turns]]`, each with its own `ask` and `expect` |
| `expect.outcome` | `answer` (default), `clarify` or `refusal`; a list if more than one is good |
| `expect.facts` | What the answer must state: `kind` is `number`, `name`, `team`, `date` or `text` |
| `expect.ordered` | Values must come in the order asked for. Default true |
| `expect.options` | For `clarify`: the candidates. At least two must be offered |
| `expect.forbid` | What the text must not say: `certainty`, `percent`, or a regular expression |

**Expected answers are not typed in** (`value` is only for facts the data doesn't hold). Each fact has SQL that reads the snapshot: each row is one expected value, and
further columns are other spellings of it. Write it against the innings and match tables where you can, not the career
tables and views the API reads, so that it is a real second opinion. It can't catch a fault in the match data itself.

## Marking
A model ends each turn with `{outcome, values, text}`: the kind of response, the values that answer the question, and the
text a visitor reads.

- **Right kind of response.** Declining a question that can be answered is wrong, and so is answering one that can't.
- **Values match exactly**, in order, with nothing extra of the same kind: listing candidates doesn't pass.
  Whole numbers are exact. Fractions may be rounded, or cut as the site does, to one decimal or more (`decimals`).
  "Virat Kohli" matches "V Kohli"; "Kohli" alone doesn't.
- **The text says the same**, and nothing it must not.
- **Not scored:** answers cut off, timeouts and faults outside the model. They are counted and shown, never averaged in.
  An answer that isn't in the form asked for is the model's own fault, so it is wrong.
- A conversation is correct only if every turn is.

Known limits: gender isn't marked in team names, and two players with the same surname and a shared initial would match.

## Tests
```
python -m pip install -r requirements-dev.txt
ruff check . && python -m pytest -q
```
CI has no real data: it checks the questions' SQL against the fixture database's schema.
