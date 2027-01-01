# Changelog: cricstat-agent

## [Unreleased]
### Changed
- `/v1/quota` says when the shared daily cap has closed Ask (`closed_today`), so the page can say so instead of
  showing questions left. Known only once someone has been turned away, and forgotten on a restart (PHL-74).
- The "Did you mean ...?" line offers a player from the same side first (PHL-74).
- Answers who has the most runs, wickets, sixes or stumpings, and the highest score, in ODI and T20 World Cups,
  men's or women's (PHL-71).
- Answers how old a player is, and who is oldest or youngest among those still playing, saying what that means
  and that only known birth dates are covered (PHL-63).
- A ranking uses the site's own minimum unless the visitor names one, so the same question gets the same
  answer (PHL-69).
- Head-to-head records can be asked over a period (PHL-67), and players can be ranked in run chases or batting
  first (PHL-68). A reply says "on record", never "all-time", and says what can't be done in everyday words.
- Questions about chasing, results, batting positions and top-order wickets are answered with the new
  `innings_split` lookup. The MCC Laws link is for rules questions only, and a reply never says the match records
  lack the batting order or who was out (PHL-61).
- A question about ages is declined as something the agent can't look up yet, without saying the site has no
  birth dates (PHL-61).

### Fixed
- A reply that states a match's win chances from the fixtures is now marked as an estimate, so the Ask page shows
  its note. A reply that gives only dates or venues is not (PHL-60).
- The "Did you mean ...?" line is no longer left off because a reply merely contains those words. It is left
  off only when the reply names another player it could have meant (PHL-57).
- Old conversations and earlier days' visitor counts are deleted every hour by the service, not only when
  someone asks a question (PHL-56).
- A first name or surname alone, with no figures looked up, keeps the player already talked about in the
  "Interpreted as" line (PHL-50).
- The note about earlier turns says that a name alone asks the last question again (PHL-50).

### Added
- `forecast` in each reply: true when its figures are the World Cup predictor's, so the Ask page can label it
  (PHL-55).
- `POST /v1/ask/stream`: progress steps as Server-Sent Events, then the checked answer whole (PHL-52).
- Limits for a public page: a $0.25 daily spending cap, 20 questions a day for each visitor, `GET /v1/quota`,
  `remaining_today` in each answer, and a file that switches the service off (PHL-51).
- A private service: `POST /v1/ask` and `GET /v1/health`, a free `selftest`, a monthly spending cap, an image and
  its publish workflow, and a deploy script that rolls back (PHL-48).
- Traces of each turn sent to Phoenix, if `PHOENIX_URL` is set (PHL-47).
- Conversation memory: recent questions and replies and an "Interpreted as" line, without tool results, saved to SQLite
  if wanted and deleted after 30 days (PHL-46).
- A LangGraph graph around the tool loop: load memory, answer, check, save (PHL-45).
- A reply that states figures no tool gave is withheld.
- The tool loop, providers, spending cap, instructions and typed tools, moved here from cricstat-evals.

### Fixed
- The deploy script's `selftest` failed on the NAS with "unable to open database file": its temporary `/data`
  belonged to root. It now belongs to the user the service runs as (PHL-48).
