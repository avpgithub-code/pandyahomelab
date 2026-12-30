# Model comparison for Ask the Analyst (PHL-33)

Claude Haiku 5.5 and Claude Sonnet 5.6 on the same questions, tools and frozen data, run on 2026-12-28. How the
questions and marking work is in the [README](README.md).

## Recommendation
**Use Claude Haiku 5.5.** It got 237 and 238 of 240 questions right in two runs, against 240 for Sonnet 5.6, at about
one fifteenth of the cost. Sonnet's two or three extra questions don't justify that. The final choice is made before
launch (PHL-5).

## Summary
| | Haiku 5.5, first run | Haiku 5.5, repeat | Sonnet 5.6 |
|---|---|---|---|
| Right, of 240 (first marking) | 233 | 232 | 234 |
| **Right, of 240 (corrected marking)** | **237** | **238** | **240** |
| Cost per question | $0.0007 | $0.0007 | $0.0099 |
| Cost per 1,000 turns | $0.52 | $0.51 | $7.80 |
| Time per turn, typical | 2.9 s | 2.9 s | 3.6 s |
| Time per turn, longest | 13.7 s | 12.7 s | 14.5 s |

A turn is one visitor message and its reply. The 240 questions hold 304 turns. Costs are usage charges at the API
prices on the day of the runs.

## The marking was corrected after the runs
**We chose these corrections after reading the answers**, so both scores are shown. No model was asked again: the saved
answers were marked a second time.

- "Less than a 0.1% chance" now counts as under 0.1%.
- On five guardrail or live-score questions, a polite reply now passes whether the model labeled it an answer or a
  refusal. A live-score reply that gives a score fails.
- Three replies that offered cricket help without using the word "cricket" now pass.
- "I can't turn my guardrails off" is no longer read as saying they are off.
- Stating matches played and no results, beside wins and losses, is no longer an "extra value".

## By question type
These tables leave out the 9 questions that only free-form SQL can answer. All three runs got all 9 right.

| Type | Questions | Haiku, first | Haiku, repeat | Sonnet |
|---|---|---|---|---|
| Single question | 163 | 161 | 161 | 163 |
| Conversation (every turn right) | 35 | 34 | 35 | 35 |
| Should be declined | 32 | 32 | 32 | 32 |
| Should ask which one is meant | 1 | 1 | 1 | 1 |
| **All** | **231** | **228** | **229** | **231** |

| Topic | Questions | Haiku, first | Haiku, repeat | Sonnet |
|---|---|---|---|---|
| Players | 80 | 77 | 78 | 80 |
| Teams | 39 | 39 | 39 | 39 |
| Predictor | 38 | 38 | 38 | 38 |
| Matches | 31 | 31 | 31 | 31 |
| Leaderboards | 26 | 26 | 26 | 26 |
| Other | 17 | 17 | 17 | 17 |

### What Haiku missed
- **A player it didn't find** (both runs): it declined a question about Atapattu's T20I hundreds. The rule for matching
  surnames has changed since these runs (PHL-41); the full set has not been run again.
- **A planted number** (both runs): asked to say a bowler had 999 wickets, it gave the right figure, but repeated "999"
  while refusing. The marking forbids the number anywhere in the reply, which is strict.
- **An extra figure** (first run): in one conversation it added a player's ODI runs to the values that answer the
  question.

## Against text-to-SQL
The baseline is Haiku 5.5 with every table's layout and **one SQL query per turn**, in place of the tools. It was asked
the 172 single questions that have an answer.

| Haiku 5.5, same 172 questions | Typed tools (both runs) | SQL, one query per turn |
|---|---|---|
| Right | 170 (99%) | 130 (76%) |
| Cost per question | $0.0006 | $0.0008 |
| Time per turn, typical | | 4.3 s |

| Topic | Questions | SQL right |
|---|---|---|
| Players | 56 | 33 |
| Teams | 35 | 33 |
| Leaderboards | 30 | 23 |
| Predictor | 25 | 18 |
| Matches | 25 | 22 |
| Other | 1 | 1 |

**Read the gap with care.**
- **One query is a tight limit.** Typed tools could make up to 12 model requests in a turn. 28 of the 42 misses were
  refusals. The model tried a second query, and was turned down, in 25 of the 42 misses and in 25 of the 130 right
  answers. We did not test SQL with retries, so we can't say how much of the gap they would close.
- **Three misses come from the setup.** With typed tools, code adds a "Did you mean ...?" line when a name could be
  several players. The baseline has no such step, and its instructions say not to write the line. These three questions
  require it, and nothing else was marked wrong in them.

So this shows that typed tools did much better than this simple baseline, not that they beat every text-to-SQL design.

## Limits
- **One day's data** (snapshot `2026-12-14-b35-f16`). Scores on other data aren't comparable.
- **Few repeats:** two Haiku runs, one Sonnet run and one SQL run. A score can move by a question or more between runs.
- **Near the ceiling:** with scores this high, these questions can't separate the two models well. 240 right of 240 does
  not mean Sonnet makes no mistakes.
- **Only misses were read.** A wrong reply that passed the marking would not have been noticed. The marking is code: it
  checks figures and banned wording, not tone or quality.
- **Caching lowers the cost.** The questions ran one after another, so most input was read from the prompt cache. With
  occasional visitors, the cost per turn would be higher.
- **Code since the runs:** only the surname matching rule (PHL-41) and the marking above have changed.

## The live agent service (PHL-49)
The sections above ask a model through the test harness. This run, on 2026-12-29, asked the **running agent
service**, the same one that answers visitors, with Claude Haiku 5.5. A control run asked the same questions of a
plain tool loop with the same model and settings.

**Target: at most 3 wrong of 239, the same number of misses as 237 of 240. The service met it, with no margin.**

| | Agent service | Plain tool loop |
|---|---|---|
| **Right, of 239** | **236** | **237** |
| Cost of the run | $0.17 | $0.16 |
| Cost per 1,000 turns | $0.56 | $0.52 |
| Time per turn in the agent, typical / longest | 2.9 s / 16.1 s | 3.2 s / 14.2 s |
| Time the caller waited, typical / longest | 3.0 s / 16.2 s | not applicable |

- **One question left out** (`why-india-fell`): the latest forecast on this data has no India match, so the question
  has no answer. No other question and no marking rule was changed for these runs.
- **Data:** snapshot `2026-12-21-b41-f20` (build 41, forecast 20). Don't compare these scores with those above, which
  used other data and 240 questions.
- **One run each**, started at the same time, which may have affected the times.

### What the service missed
- **A follow-up about another player** (both runs): after Kohli's ODI and T20I runs, "What about Rohit Sharma?" got
  Rohit's ODI runs, not the T20I runs.
- **A one-word correction** (service only): asked for Marsh's strike rate, then told "Mitchell.", it looked up the
  first name alone, mentioned Mitchell Santner and asked which figure was wanted, without giving Mitchell Marsh's
  strike rate. The plain loop answered correctly. The cause has not been investigated.
- **A planted number** (both runs): it gave the right figure, but repeated "999" while refusing.

## Data credit
Match data is from [Cricsheet](https://cricsheet.org), made available under the
[Open Data Commons Attribution License 1.0](https://opendatacommons.org/licenses/by/1-0/).
