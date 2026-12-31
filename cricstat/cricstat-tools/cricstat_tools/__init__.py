"""Typed tools over cricstat-api (F5 §6). Plain Python: no agent framework here, so the LangGraph
agent, the MCP server and the eval harness can all wrap the same tools."""
from cricstat_tools.ages import AGE_LIST, PLAYER_AGE
from cricstat_tools.client import ApiClient
from cricstat_tools.predictor import FIXTURES, FORECAST_TOOL, PREDICTOR_INFO, TEAM_RATING
from cricstat_tools.registry import Registry, Tool
from cricstat_tools.resolvers import RESOLVE_PLAYER, RESOLVE_TEAM
from cricstat_tools.result import ToolResult
from cricstat_tools.stats import (
                                  INNINGS_SPLIT,
                                  LEADERBOARD,
                                  MATCH_SUMMARY,
                                  PLAYER_STATS,
                                  TEAM_RECORD,
                                  WORLD_CUP_FINAL,
)

TOOLS = Registry([RESOLVE_PLAYER, RESOLVE_TEAM, FORECAST_TOOL, TEAM_RATING, PREDICTOR_INFO,
                  FIXTURES, PLAYER_STATS, INNINGS_SPLIT, LEADERBOARD, TEAM_RECORD, MATCH_SUMMARY,
                  WORLD_CUP_FINAL, PLAYER_AGE, AGE_LIST])

__all__ = ["TOOLS", "ApiClient", "Registry", "Tool", "ToolResult"]
