"""Typed tools over cricstat-api (F5 §6). Plain Python: no agent framework here, so the LangGraph
agent, the MCP server and the eval harness can all wrap the same tools."""
from cricstat_tools.client import ApiClient
from cricstat_tools.predictor import FIXTURES, FORECAST_TOOL, PREDICTOR_INFO, TEAM_RATING
from cricstat_tools.registry import Registry, Tool
from cricstat_tools.resolvers import RESOLVE_PLAYER, RESOLVE_TEAM
from cricstat_tools.result import ToolResult

TOOLS = Registry([RESOLVE_PLAYER, RESOLVE_TEAM, FORECAST_TOOL, TEAM_RATING, PREDICTOR_INFO,
                  FIXTURES])

__all__ = ["TOOLS", "ApiClient", "Registry", "Tool", "ToolResult"]
