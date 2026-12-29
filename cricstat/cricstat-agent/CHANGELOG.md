# Changelog: cricstat-agent

## [Unreleased]
### Added
- Traces of each turn sent to Phoenix, if `PHOENIX_URL` is set (PHL-47).
- Conversation memory: recent questions and replies and an "Interpreted as" line, without tool results, saved to SQLite
  if wanted and deleted after 30 days (PHL-46).
- A LangGraph graph around the tool loop: load memory, answer, check, save (PHL-45).
- A reply that states figures no tool gave is withheld.
- The tool loop, providers, spending cap, instructions and typed tools, moved here from cricstat-evals.
