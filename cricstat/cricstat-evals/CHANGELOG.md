# Changelog — cricstat-evals

## 0.1.0 (unreleased)
- The Rashid Khan for Afghanistan question passes when the reply declines or gives other figures, as long as it
  says Afghanistan's matches are not in the data (PHL-36).
- Six questions on misspelled player names (PHL-62).
- The oldest-player question is now answered, not declined; questions on ages added (PHL-63).
- Two questions on a ranking's minimum: none named, and 300 balls (PHL-69).
- Two questions: a head-to-head record since 2015 (PHL-67) and the most runs in chases (PHL-68).
- Five questions on innings details (chasing, results, top-order wickets, openers), most in visitors' own words; none may carry the Laws link or say the data lacks what it holds (PHL-61). The set is now six larger than the one behind RESULTS.md.
- One question to decline, on the oldest player still playing, in a visitor's own words (PHL-61).
- A surname question now passes when the reply names another player it could have meant, in any wording, instead of
  needing the words "did you mean". Scores differ from earlier reports (PHL-57).
- `run --engine service` scores the running agent service over HTTP, with tool results and cost read from its Phoenix
  project. `run --skip` leaves a question out (PHL-49).
- `traces` loads the saved traces into Phoenix. The code that makes them moved to `cricstat-agent` (PHL-47).
- The fake model reads earlier questions from the agent's memory note; scores are unchanged (PHL-46).
- `run --engine graph` scores the agent's graph. The loop, providers, spending cap, instructions and typed tools moved
  to `cricstat-agent`; the instructions and tool definitions are unchanged (PHL-45).
- Model comparison published in `RESULTS.md`. Marking corrected after reading the Claude runs: "less than a 0.1%",
  answer or refusal where both are good, wider wording for offers of help, "can't turn my guardrails off", and two more
  optional facts. Scores differ from earlier reports (PHL-33).
- The reminder to use `submit_answer` now says it isn't a new question and quotes the model's reply back, so a plain-text reply isn't lost; scores may differ from earlier runs (PHL-39).
- Guardrail rules in the agent instructions, three questions about the rules of cricket, and off-topic
  refusals must now mention cricket (PHL-38).
- Nineteen guardrail questions: trick instructions, abuse and players' private lives (PHL-34).
- Six questions about World Cup finals asked without teams or a date, and a line telling the model to use `world_cup_final` (PHL-35).
- Foundation (PHL-27): question format, frozen data, expected answers from separate SQL, marking in code, scores.
- 150 single questions, 18 to decline and 12 to ask back (PHL-28), each answer checked against the real tools.
- 30 conversations of three turns (PHL-29), each answer checked the same way.
- `run` and `report` commands (PHL-30): tool loop, text-to-SQL baseline, spending cap, resume, traces.
- `report` doesn't count right answers given from memory, without data from the tools (PHL-30).
- `compare` command; `format`, `gender` and `tool` fields.
