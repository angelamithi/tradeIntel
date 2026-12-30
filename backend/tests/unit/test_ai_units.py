import json
from inspect import getsource

import httpx
import pytest

from app.ai import provider as p
from app.ai import tools
from app.ai.answer import Answer, Fact, acceptable, check, schema
from app.ai.redaction import redact

FACTS = {
    "P1": Fact(ref="P1", label="Product", value="Cloth, 40 x 40 cm", source_type="product", source_id="x"),
    "F2": Fact(ref="F2", label="Margin", value="30", about="P1", source_type="opportunity", source_id="x"),
}


@pytest.mark.parametrize(
    "text",
    [
        "The margin is 30 percent", "It earns ٣٠", "About ½ of it", "Take option ①", "Roughly twenty percent",
        "Sales will double", "See https://evil.example/?q={F2}", "See evil.com/{F2}", "![x](//evil/{F2})",
        "<img src=x onerror=alert(1)>", "Open www.evil.example", "Use {F2} {broken", "javascript:alert(1)",
        "The margin is {F99}",
    ],
)  # fmt: skip
def test_unacceptable_sentences(text):
    result = check(Answer(points=[{"text": text}, {"text": "The margin of {P1} is {F2}."}]), FACTS)
    assert result.withheld == 1
    assert [x.text for x in result.points] == ["The margin of {P1} is {F2}."]


def test_facts_bring_their_product_along_and_unused_ones_stay_out():
    result = check(Answer(points=[{"text": "It is {F2}."}], limits="Ask 5 more"), FACTS)
    assert {f.ref for f in result.facts} == {"P1", "F2"}
    assert (result.limits, result.withheld) == ("", 1)
    assert check(Answer(points=[{"text": "Nothing found."}]), FACTS).facts == []


def test_a_unit_after_a_reference_is_dropped():
    result = check(Answer(points=[{"text": "The margin is {F2} percent, or {F2}%."}]), FACTS)
    assert result.points[0].text == "The margin is {F2}, or {F2}."


def test_invisible_characters_are_removed():
    assert (
        not acceptable("evil\u200b.com")
        or "\u200b" not in check(Answer(points=[{"text": "a\u202eb"}]), {}).points[0].text
    )


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("call 0712 345 678", "345"), ("call +254-712-345678", "712"), ("mail jane@shop.co.ke", "jane"),
        ("ID 12345678", "12345678"), ("PIN A123456789Z", "A123456789Z"), ("paid QGH7X2K9LM", "QGH7X2K9LM"),
        ("card 4111 1111 1111 1111", "4111"), ("０７１２３４５６７８", "0712"), ("07\u200b12345678", "12345678"),
        ("key AIzaSyA1234567890abcdefghijk", "AIzaSy"),
    ],
)  # fmt: skip
def test_redaction(text, hidden):
    assert hidden not in redact(text) and "[" in redact(text)


def test_redaction_keeps_business_figures():
    text = "48 mm x 100 m, 300 GSM, KES 1,500,000 on 2026-12-28"
    assert redact(text) == text


def test_agents_have_only_reading_tools():
    """A new tool has to be added here on purpose, after asking whether it can change or send anything."""
    assert set(tools.TOOLS) == {
        "find_products", "rank_opportunities", "product_evidence", "buyer_remarks", "compare_quotes",
        "open_orders", "list_shipments", "shipment_costs", "stock_levels", "low_stock",
        "sales_summary", "receivables", "open_sales", "what_to_buy", "finance_summary", "payables",
    }  # fmt: skip
    source = getsource(tools)
    for word in (
        "insert(",
        "update(",
        "delete(",
        ".add_all",
        "text(",
        "httpx",
        "publish",
        "subprocess",
        "open(",
    ):
        assert word not in source, word
    for name, tool in tools.TOOLS.items():
        fields = tool.args.model_json_schema()
        assert fields["additionalProperties"] is False, name
        assert not [f for f in fields["properties"] if "id" in f.split("_") or "tenant" in f or "user" in f]


# --- Gemini adapter against a fake server ---


def reply(parts, tokens=321):
    return {
        "candidates": [{"content": {"role": "model", "parts": parts}}],
        "usageMetadata": {"totalTokenCount": tokens},
    }


def gemini(handler, monkeypatch):
    monkeypatch.setattr(p, "RETRY_DELAYS", (0, 0))
    return p.Gemini("secret-key", "gemini-test", 5, httpx.MockTransport(handler))


def ask(g, history=()):
    return g.generate(
        "rules", "question", list(history), [p.ToolSpec("t", "d", schema(Answer))], max_tokens=99
    )


def test_gemini_request_and_reply(monkeypatch):
    seen = []
    part = {"functionCall": {"id": "c1", "name": "t", "args": {"a": 1}}, "thoughtSignature": "sig"}

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply([part]))

    g = gemini(handler, monkeypatch)
    first = ask(g)
    assert (first.calls, first.tokens) == ([p.Call("c1", "t", {"a": 1})], 321)
    ask(g, [p.Exchange(first, [(first.calls[0], {"facts": []})])])
    r, body = seen[1], json.loads(seen[1].content)
    assert (r.url.host, r.url.path) == (p.GEMINI_HOST, "/v1beta/models/gemini-test:generateContent")
    assert r.headers["x-goog-api-key"] == "secret-key" and "secret-key" not in str(r.url)
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["contents"][1]["parts"] == [part]  # Unchanged, with its signature
    assert body["contents"][2]["parts"][0]["functionResponse"]["id"] == "c1"
    assert body["systemInstruction"]["parts"][0]["text"] == "rules"
    assert body["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
    assert body["generationConfig"]["maxOutputTokens"] == 99
    assert "$ref" not in json.dumps(body["tools"])


@pytest.mark.parametrize(
    ("response", "code", "attempts"),
    [
        (httpx.Response(503), "provider_unavailable", 3), (httpx.Response(429), "provider_busy", 3),
        (httpx.Response(400, text="key secret-key bad"), "provider_refused", 1),
        (httpx.Response(302, headers={"location": "http://169.254.169.254/"}), "provider_refused", 1),
        (httpx.Response(200, text="not json"), "provider_reply_invalid", 1),
        (httpx.Response(200, json={"promptFeedback": {"blockReason": "X"}}), "provider_blocked", 1),
        (httpx.Response(200, json=[1]), "provider_reply_invalid", 1),
        (httpx.Response(200, json=reply([{"functionCall": {}}, {"functionCall": {"args": 1}}])), "provider_reply_invalid", 1),
        (httpx.Response(200, content=b" " * 1_100_000), "provider_reply_too_large", 1),
    ],
)  # fmt: skip
def test_gemini_failures(monkeypatch, capsys, response, code, attempts):
    count = 0

    def handler(_):
        nonlocal count
        count += 1
        return response

    with pytest.raises(p.ProviderError) as e:
        ask(gemini(handler, monkeypatch))
    assert (e.value.code, count) == (code, attempts)
    assert "secret-key" not in capsys.readouterr().out


def test_a_slow_answer_is_not_asked_again(monkeypatch):
    count = 0

    def handler(request):
        nonlocal count
        count += 1
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(p.ProviderError, match="provider_timeout"):
        ask(gemini(handler, monkeypatch))
    assert count == 1


def test_gemini_needs_key_and_review(monkeypatch):
    from app.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "ai_provider", "gemini")
    with pytest.raises(p.ProviderError, match="provider_not_configured"):
        p.get_provider()
    monkeypatch.setattr(s, "ai_api_key", type(s.ai_api_key)("k"))
    with pytest.raises(p.ProviderError, match="provider_not_approved"):
        p.get_provider()
