"""Models, chosen by settings only (ADR-023). Each provider turns the same conversation into its own
API's form and gives back one Reply.

A conversation is a list of items, only ever added to:
  ("user", text) · ("assistant", what the provider sent, unchanged) · ("tools", [Result, ...])

A conversation taken up again from memory also has:
  ("context", text): what goes before the next question"""
import ipaddress
import json
import os
from collections.abc import Mapping
from typing import Any, NamedTuple
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict

NAMES = ("lmstudio", "anthropic", "huggingface", "fake")
KEYS = {"anthropic": "ANTHROPIC_API_KEY", "huggingface": "HF_TOKEN"}
URLS = {"lmstudio": "http://localhost:1234/v1", "anthropic": "https://api.anthropic.com",
        "huggingface": "https://router.huggingface.co/v1", "fake": ""}
# Extra request settings that can't change the price or get round a limit.
OPTIONS = {"temperature", "top_p", "seed", "reasoning_effort", "thinking", "output_config"}


class SettingsError(ValueError):
    pass


class Prices(BaseModel):
    """US dollars per million tokens."""
    input: float
    output: float
    cache_read: float
    cache_write: float


class Settings(BaseModel):
    """Everything about the model that can change a result. Holds no key, so it can be saved."""
    model_config = ConfigDict(extra="forbid", protected_namespaces=())
    provider: str
    model: str
    base_url: str
    max_tokens: int = 8000
    turn_seconds: int = 300
    options: dict[str, Any] = {}
    prices: Prices | None = None

    @property
    def paid(self) -> bool:
        return self.provider in KEYS or self.prices is not None


def _at_home(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return host == "localhost"


def settings(env: Mapping[str, str] = os.environ) -> Settings:
    provider, model = env.get("LLM_PROVIDER", ""), env.get("LLM_MODEL", "")
    if provider not in NAMES:
        raise SettingsError("LLM_PROVIDER must be one of: %s" % ", ".join(NAMES))
    if not model and provider != "fake":
        raise SettingsError("LLM_MODEL is not set")
    url = (env.get("LLM_BASE_URL") or URLS[provider]).rstrip("/")
    if provider == "lmstudio" and not _at_home(url):
        raise SettingsError("lmstudio is for a model on the home network; %s isn't" %
                            urlsplit(url).hostname)
    if provider in KEYS and not url.startswith("https://"):
        raise SettingsError("LLM_BASE_URL must be https: the key is sent to it")
    # "model:provider". Without one, Hugging Face picks, and two runs may not be comparable.
    if provider == "huggingface" and model.partition(":")[2] in (
            "", "fastest", "cheapest", "preferred"):
        raise SettingsError("name one fixed provider: LLM_MODEL=<model>:<provider>")
    try:
        options = json.loads(env.get("LLM_OPTIONS") or "{}")
        price = {k: float(env["LLM_PRICE_" + k.upper()]) for k in Prices.model_fields
                 if env.get("LLM_PRICE_" + k.upper())}
        numbers = {k: int(env["LLM_" + k.upper()]) for k in ("max_tokens", "turn_seconds")
                   if env.get("LLM_" + k.upper())}
    except ValueError as e:
        raise SettingsError("LLM_OPTIONS must be JSON, prices and limits numbers: %s" % e) from None
    if not isinstance(options, dict) or set(options) - OPTIONS:
        raise SettingsError("LLM_OPTIONS takes only: %s" % ", ".join(sorted(OPTIONS)))
    if any(not 0 < v < 1e6 for v in [*price.values(), *numbers.values()]):
        raise SettingsError("prices and limits must be above 0")
    prices = None
    if price or provider in KEYS:
        if not {"input", "output"} <= set(price):
            raise SettingsError("a paid model needs LLM_PRICE_INPUT and LLM_PRICE_OUTPUT "
                                "(dollars per million tokens)")
        # Without a price of their own, cached tokens are never counted below the normal one.
        prices = Prices(**{"cache_read": price["input"], "cache_write": price["input"] * 1.25,
                           **price})
    return Settings(provider=provider, model=model or "fake", base_url=url, options=options,
                    prices=prices, **numbers)


class Usage(BaseModel):
    """Tokens. `input` leaves out the cached ones."""
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def cost(self, p: Prices | None) -> float:
        return 0.0 if p is None else (
            self.input * p.input + self.output * p.output + self.cache_read * p.cache_read
            + self.cache_write * p.cache_write) / 1e6

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(**{k: v + getattr(other, k) for k, v in self.model_dump().items()})


class ToolCall(NamedTuple):
    id: str
    name: str
    args: dict | None                # None: what the model wrote isn't a JSON object


class Result(NamedTuple):
    id: str
    content: str
    error: bool = False


class Reply(NamedTuple):
    raw: Any                         # goes back unchanged in the next request
    text: str
    calls: list[ToolCall]
    stop: str                        # 'end', 'length' or 'declined'
    usage: Usage | None              # None: not reported
    model: str = ""


class ModelError(Exception):
    """The request failed. `billed`: it may have been charged for all the same. `garbled`: the
    model wrote something the server couldn't read, so it is the model's own fault."""

    def __init__(self, detail: str, *, retry: bool = False, wait: float = 0, billed: bool = False,
                 timeout: bool = False, fatal: bool = False, too_long: bool = False,
                 garbled: bool = False):
        super().__init__(detail)
        self.retry, self.wait, self.billed = retry, wait, billed
        self.timeout, self.fatal, self.too_long = timeout, fatal, too_long
        self.garbled = garbled


def _refused(status: int, body: str, headers: Mapping[str, str]) -> ModelError:
    """An HTTP error. The body is the provider's; keys are never in it, requests aren't logged."""
    try:
        wait = float(headers.get("retry-after", 0))
    except ValueError:
        wait = 0
    low = body.lower()
    # LM Studio's engine sometimes drops one request (HTTP 400 "fetch failed" / "Channel Error")
    # and works again a moment later, so that one is tried again after a pause.
    dropped = status == 400 and ("fetch failed" in low or "channel error" in low)
    if dropped:
        wait = max(wait, 10.0)
    return ModelError(
        "HTTP %d: %s" % (status, body[:300]), wait=wait, billed=status in (408, 504),
        retry=dropped or status in (408, 409, 429) or status >= 500,
        fatal=status in (401, 402, 403, 404),
        # LM Studio, when gpt-oss breaks its own format for calls and answers.
        garbled=status == 400 and "model produced output that does not match" in low,
        too_long=status in (400, 413) and "context" in low and any(
            w in low for w in ("length", "exceed", "overflow", "n_ctx", "too long", "window")))


class OpenAIStyle:
    """LM Studio and Hugging Face: POST /chat/completions."""

    def __init__(self, s: Settings, key: str = "", transport: httpx.BaseTransport | None = None):
        self.s = s
        self._http = httpx.Client(headers={"Authorization": "Bearer " + key} if key else {},
                                  transport=transport, trust_env=False)

    def request(self, system: str, tools: list[dict], items: list[tuple]) -> dict:
        messages = [{"role": "system", "content": system}]
        before = ""
        for kind, x in items:
            if kind == "tools":
                messages += [{"role": "tool", "tool_call_id": r.id, "content": r.content}
                             for r in x]
            elif kind == "context":
                before = x + "\n\n"
            elif kind == "user":
                messages.append({"role": "user", "content": before + x})
                before = ""
            else:
                messages.append(x)
        return {"model": self.s.model, "messages": messages, "max_tokens": self.s.max_tokens,
                "tools": [{"type": "function", "function": {
                    "name": t["name"], "description": t["description"],
                    "parameters": t["input_schema"]}} for t in tools], **self.s.options}

    def send(self, request: dict, seconds: float) -> Reply:
        try:
            r = self._http.post(self.s.base_url + "/chat/completions", json=request,
                                timeout=httpx.Timeout(seconds, connect=min(seconds, 15)))
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise ModelError("no connection: %s" % e, retry=True) from e
        except httpx.TimeoutException as e:
            raise ModelError("no answer in time", billed=True, timeout=True) from e
        except httpx.TransportError as e:
            raise ModelError("connection lost: %s" % e, retry=True, billed=True) from e
        if r.status_code != 200:
            raise _refused(r.status_code, r.text, r.headers)
        try:
            body = r.json()
            choice = body["choices"][0]
            said = choice["message"]
            calls = [_call(c) for c in said.get("tool_calls") or []]
        except (ValueError, LookupError, TypeError, AttributeError) as e:
            raise ModelError("not a chat completion: %s" % r.text[:300], billed=True) from e
        raw = {"role": "assistant", "content": said.get("content") or ""}
        if calls:                    # broken arguments sent back make some servers fail
            raw["tool_calls"] = [{"id": c.id, "type": "function", "function": {
                "name": c.name, "arguments": json.dumps(c.args or {})}} for c in calls]
        stop = {"length": "length", "content_filter": "declined"}.get(
            choice.get("finish_reason"), "end")
        return Reply(raw, raw["content"], calls, stop, _usage(body.get("usage")),
                     body.get("model") or "")


def _call(c: dict) -> ToolCall:
    f = c["function"]
    try:
        args = json.loads(f.get("arguments") or "{}")
    except (ValueError, TypeError):
        args = None
    return ToolCall(c["id"], f["name"], args if isinstance(args, dict) else None)


def _usage(u: dict | None) -> Usage | None:
    if not u or u.get("prompt_tokens") is None or u.get("completion_tokens") is None:
        return None
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return Usage(input=u["prompt_tokens"] - cached, output=u["completion_tokens"],
                 cache_read=cached)


class Claude:
    """The Claude API, through Anthropic's own package. Its retries are off: the runner retries, so
    that the spending cap sees every request."""

    def __init__(self, s: Settings, key: str, http_client: Any = None):
        import anthropic
        self.s, self._sdk = s, anthropic
        self._client = anthropic.Anthropic(api_key=key, base_url=s.base_url, max_retries=0,
                                           http_client=http_client)

    def check(self) -> None:
        """That the key is accepted and the model exists. Looking a model up costs nothing."""
        try:
            self._client.models.retrieve(self.s.model, timeout=20)
        except self._sdk.APIStatusError as e:
            raise _refused(e.status_code, e.message, e.response.headers) from e
        except self._sdk.APIConnectionError as e:
            raise ModelError("no connection: %s" % e, retry=True) from e

    def request(self, system: str, tools: list[dict], items: list[tuple]) -> dict:
        messages = []
        for kind, x in items:
            if kind == "assistant":
                messages.append({"role": "assistant", "content": x})
                continue
            blocks = [{"type": "text", "text": x}] if kind in ("user", "context") else [
                {"type": "tool_result", "tool_use_id": r.id, "content": r.content,
                 "is_error": r.error} for r in x]
            if messages and messages[-1]["role"] == "user":
                messages[-1]["content"] += blocks
            else:
                messages.append({"role": "user", "content": blocks})
        cache = {"type": "ephemeral"}
        # One cache point after the tools and instructions, which every question shares, and one
        # that moves along with the conversation.
        return {"model": self.s.model, "max_tokens": self.s.max_tokens, "tools": tools,
                "system": [{"type": "text", "text": system, "cache_control": cache}],
                "messages": messages, "cache_control": cache, **self.s.options}

    def send(self, request: dict, seconds: float) -> Reply:
        a = self._sdk
        try:
            m = self._client.with_options(timeout=seconds).messages.create(**request)
        except a.APITimeoutError as e:
            raise ModelError("no answer in time", billed=True, timeout=True) from e
        except a.APIStatusError as e:
            raise _refused(e.status_code, e.message, e.response.headers) from e
        except a.APIConnectionError as e:
            raise ModelError("connection lost: %s" % e, retry=True, billed=True) from e
        u = m.usage
        return Reply(
            raw=[b.model_dump(mode="json", exclude_none=True) for b in m.content],
            text="".join(b.text for b in m.content if b.type == "text"),
            calls=[ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else None)
                   for b in m.content if b.type == "tool_use"],
            stop={"max_tokens": "length", "model_context_window_exceeded": "length",
                  "refusal": "declined"}.get(m.stop_reason, "end"),
            usage=Usage(input=u.input_tokens, output=u.output_tokens,
                        cache_read=u.cache_read_input_tokens or 0,
                        cache_write=u.cache_creation_input_tokens or 0), model=m.model)


def connect(s: Settings, env: Mapping[str, str] = os.environ):
    if s.provider == "lmstudio":
        return OpenAIStyle(s)
    key = env.get(KEYS[s.provider], "")
    if not key:
        raise SettingsError("%s is not set" % KEYS[s.provider])
    return (Claude if s.provider == "anthropic" else OpenAIStyle)(s, key)
