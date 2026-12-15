"""Tool definitions and the one way to call them."""
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Type

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from typing_extensions import Annotated

from cricstat_tools.client import ApiClient
from cricstat_tools.result import MAX_DATA_BYTES, ToolError, ToolResult, size

TeamSlug = Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=80)]
TEAM = "Team slug from resolve_team, e.g. 'india-men'."


class Args(BaseModel):
    """Base for tool inputs: an argument the tool doesn't have is an error, never dropped."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Tool(NamedTuple):
    name: str
    description: str                 # written for the model that chooses the tool
    args: Type[Args]
    run: Callable[[ApiClient, Any], ToolResult]


class Registry:
    def __init__(self, tools: Iterable[Tool]):
        self._tools: Dict[str, Tool] = {}
        for t in tools:
            if t.name in self._tools:
                raise ValueError("two tools named %r" % t.name)
            self._tools[t.name] = t

    def plus(self, *tools: Tool) -> "Registry":
        """A new registry with these tools as well; this one is unchanged."""
        return Registry([*self._tools.values(), *tools])

    def schemas(self) -> List[dict]:
        """Name, description and JSON Schema per tool, ready for an LLM API or MCP."""
        return [{"name": t.name, "description": t.description,
                 "input_schema": t.args.model_json_schema()} for t in self._tools.values()]

    def call(self, client: ApiClient, name: str, args: dict) -> ToolResult:
        """Check the arguments, run the tool. Anything the caller or the API got wrong comes back
        as a status; only a bug in a tool raises."""
        tool = self._tools.get(name)
        if tool is None:
            return ToolError("unsupported", "There is no tool named %r." % name).result()
        try:
            parsed = tool.args.model_validate(args)
        except ValidationError as e:
            return ToolError("unsupported", "; ".join(
                _explain(tool, err) for err in e.errors())).result()
        try:
            result = tool.run(client, parsed)
        except ToolError as e:
            return e.result()
        if size(result.data) > MAX_DATA_BYTES:
            raise RuntimeError("%s returned more than %d bytes" % (name, MAX_DATA_BYTES))
        return result


def _explain(tool: Tool, err: dict) -> str:
    """A reason the agent can pass on: an unknown argument usually means a question the tool can't
    answer, such as a date range for a player."""
    where = ".".join(str(x) for x in err["loc"]) or "arguments"
    if err["type"] == "extra_forbidden":
        return "%s can't filter by %r; it takes %s" % (
            tool.name, where, ", ".join(tool.args.model_fields) or "no arguments")
    return "%s: %s" % (where, err["msg"])
