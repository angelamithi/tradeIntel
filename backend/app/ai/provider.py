"""Provider adapters. The gateway knows only `Provider`; nothing else in the application talks to a model."""

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import structlog

from app.core.config import get_settings

log = structlog.get_logger(__name__)

# The only address the AI worker may call. A constant, so that neither data nor configuration can change it.
GEMINI_HOST = "generativelanguage.googleapis.com"
MAX_RESPONSE_BYTES = 1_000_000
RETRY_DELAYS = (1.0, 3.0)
ANSWER = "give_answer"


class ProviderError(Exception):
    """The provider did not give a usable reply. `code` is safe to show and log."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    args: Any  # Whatever the model wrote. Checked by the tool layer.


@dataclass(frozen=True)
class Reply:
    calls: list[Call]
    tokens: int
    raw: Any = None  # The provider's own form of its turn, which has to be sent back unchanged.


@dataclass(frozen=True)
class Exchange:
    reply: Reply
    results: list[tuple[Call, dict[str, Any]]] = field(default_factory=list)


class Provider(Protocol):
    name: str
    model: str

    def generate(
        self, system: str, question: str, history: list[Exchange], tools: list[ToolSpec], *, max_tokens: int
    ) -> Reply: ...


class Gemini:
    """Stateless generateContent calls over REST. Every turn is a function call, the answer too."""

    name = "gemini"

    def __init__(
        self, key: str, model: str, timeout: float, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.model = model
        self._client = httpx.Client(
            base_url=f"https://{GEMINI_HOST}",
            headers={"x-goog-api-key": key},  # Never in the address, which ends up in logs.
            timeout=httpx.Timeout(timeout, connect=5),
            follow_redirects=False,
            transport=transport,
        )

    def generate(
        self, system: str, question: str, history: list[Exchange], tools: list[ToolSpec], *, max_tokens: int
    ) -> Reply:
        contents: list[Any] = [{"role": "user", "parts": [{"text": question}]}]
        for turn in history:
            contents.append(turn.reply.raw)
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {
                            "functionResponse": {
                                **({"id": c.id} if c.id else {}),
                                "name": c.name,
                                "response": r,
                            }
                        }
                        for c, r in turn.results
                    ],
                }
            )
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "tools": [
                {
                    "functionDeclarations": [
                        {"name": t.name, "description": t.description, "parametersJsonSchema": t.schema}
                        for t in tools
                    ]
                }
            ],
            "toolConfig": {"functionCallingConfig": {"mode": "ANY"}},
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0},
        }
        return self._read(self._post(body))

    def _post(self, body: dict[str, Any]) -> Any:
        for delay in (*RETRY_DELAYS, None):
            code = "provider_unavailable"
            try:
                with self._client.stream(
                    "POST", f"/v1beta/models/{self.model}:generateContent", json=body
                ) as response:
                    raw = b""
                    for chunk in response.iter_bytes():
                        raw += chunk
                        if len(raw) > MAX_RESPONSE_BYTES:
                            raise ProviderError("provider_reply_too_large")
                if response.status_code == 200:
                    return json.loads(raw)
                # The body can quote the request, so only the status is logged.
                log.warning("ai_provider_status", status_code=response.status_code)
                if response.status_code == 429:
                    code = "provider_busy"
                elif response.status_code < 500:
                    raise ProviderError("provider_refused")
            except httpx.TimeoutException as exc:
                # The provider may have done, and charged for, the work. Repeating it could double the cost.
                if not isinstance(exc, httpx.ConnectTimeout):
                    raise ProviderError("provider_timeout") from exc
            except httpx.HTTPError as exc:
                log.warning("ai_provider_connection", error=type(exc).__name__)
            except ValueError as exc:
                raise ProviderError("provider_reply_invalid") from exc
            if delay is None:
                raise ProviderError(code)
            time.sleep(delay)
        raise AssertionError("unreachable")

    @staticmethod
    def _read(data: Any) -> Reply:
        try:
            tokens = int(data.get("usageMetadata", {}).get("totalTokenCount", 0))
            candidates = data.get("candidates") or []
            if not candidates:
                raise ProviderError("provider_blocked")
            content = candidates[0].get("content") or {}
            parts = content.get("parts") or []
            calls = [
                Call(str(c.get("id", "")), str(c["name"]), c.get("args") or {})
                for c in (p.get("functionCall") for p in parts)
                if c
            ]
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ProviderError("provider_reply_invalid") from exc
        return Reply(calls, tokens, {"role": "model", "parts": parts})


class Sandbox:
    """Stand-in without a model. Runs one fixed plan so that screens and limits can be tried."""

    name = "sandbox"
    model = "sandbox"

    def generate(
        self, system: str, question: str, history: list[Exchange], tools: list[ToolSpec], *, max_tokens: int
    ) -> Reply:
        names = {t.name for t in tools}
        seen = [(c.name, r) for turn in history for c, r in turn.results]
        products = [f["ref"] for _, r in seen for f in r.get("facts", []) if f["ref"].startswith("P")]
        used = {n for n, _ in seen}
        shipments = [f["ref"] for _, r in seen for f in r.get("facts", []) if f["ref"].startswith("S")]
        call: tuple[str, dict[str, Any]] | None = None
        if "rank_opportunities" in names and "rank_opportunities" not in used:
            call = ("rank_opportunities", {"limit": 3})
        elif "find_products" in names and not products and "find_products" not in used:
            call = ("find_products", {"text": ""})
        elif "list_shipments" in names and "list_shipments" not in used:
            call = ("list_shipments", {})
        elif shipments and "shipment_costs" in names and "shipment_costs" not in used:
            call = ("shipment_costs", {"shipment": shipments[0]})
        elif "finance_summary" in names and "finance_summary" not in used:
            call = ("finance_summary", {"days": 30})
        elif "sales_summary" in names and "sales_summary" not in used:
            call = ("sales_summary", {"days": 30})
        elif "low_stock" in names and "low_stock" not in used:
            call = ("low_stock", {})
        elif "stock_levels" in names and "stock_levels" not in used:
            call = ("stock_levels", {})
        elif products:
            follow = next(
                (n for n in ("compare_quotes", "product_evidence") if n in names and n not in used), None
            )
            if follow:
                call = (follow, {"product": products[0]})
        if call is None:
            facts = [f for _, r in seen for f in r.get("facts", [])]
            shown = [f for f in facts if f["ref"].startswith("F")]
            shown = shown[-8:] if shipments else shown[:6]
            points = [
                {
                    "text": f"{f['label']}: {{{f['ref']}}}"
                    + (f" for {{{f['about']}}}" if f.get("about") else "")
                    + (f" from {{{f['supplier']}}}" if f.get("supplier") else "")
                }
                for f in shown
            ]
            call = (
                ANSWER,
                {
                    "points": points or [{"text": "Your records hold nothing that fits this question."}],
                    "limits": "This is the sandbox. It lists your figures and does not read the question.",
                },
            )
        size = len(system) + len(question) + len(json.dumps([r for _, r in seen]))
        return Reply([Call(f"s{len(history)}", *call)], size // 4 + 50, None)


def get_provider() -> Provider:
    settings = get_settings()
    if settings.ai_provider == "sandbox":
        return Sandbox()
    key = settings.ai_api_key.get_secret_value()
    if settings.ai_provider != "gemini" or not key:
        raise ProviderError("provider_not_configured")
    # Checked here as well, because only deployed environments are checked at the start.
    if not settings.ai_transfer_reviewed:
        raise ProviderError("provider_not_approved")
    return Gemini(key, settings.ai_model, settings.ai_timeout_seconds)
