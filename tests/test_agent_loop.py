"""Loop mechanics, verified with a scripted fake client (zero cost).

These are the three scenarios of the original test_loop.py, now with real
assertions (the original printed "expected ..." and could never fail),
plus the brakes added since: per-request cost cap and output guard.
"""

from noortrade_agent.agent import detect_lang, run_agent
from noortrade_agent.config import get_settings
from noortrade_agent.pricing import cost_usd

from .conftest import FakeClient, city_revenue, resp, text, tool

GOOD_SQL = (
    "SELECT City, ROUND(SUM(Total_SAR),2) rev FROM v_sales "
    "GROUP BY City ORDER BY rev DESC LIMIT 3"
)


def test_self_correction_after_sql_error(built_db):
    client = FakeClient(
        [
            resp(
                "tool_use",
                text("Checking revenue by city."),
                tool("SELECT Citty FROM v_sales", id="tu_1"),
            ),
            resp("tool_use", tool(GOOD_SQL, id="tu_2")),
            resp(
                "end_turn",
                text(
                    f"Riyadh leads with SAR {city_revenue(built_db, 'Riyadh'):,.0f}.\n\n## Recommendation\nX"
                ),
            ),
        ]
    )
    r = run_agent("Top cities by revenue?", "en", client=client)

    assert r.stop_reason == "final"
    assert client.calls == 3
    assert [q.status for q in r.queries] == ["ERROR", "OK"]
    assert "no such column" in r.queries[0].result_preview
    # message structure of the last request
    msgs = client.requests[-1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant", "user"]
    first_result = msgs[2]["content"][0]
    assert first_result["type"] == "tool_result"
    assert first_result["tool_use_id"] == "tu_1"
    assert "SQL ERROR" in first_result["content"]
    # the answer's number is traceable to the query result
    assert r.grounding == {"numbers_checked": 1, "ungrounded": []}


def test_max_turns_guard_stops_an_infinite_tool_loop():
    s = get_settings()
    looping = [resp("tool_use", tool("SELECT 1", id=f"tu_{i}")) for i in range(50)]
    client = FakeClient(looping)
    r = run_agent("loop forever", "ar", client=client)
    assert client.calls == s.max_turns == 8
    assert r.stop_reason == "max_turns"
    assert "لم أصل" in r.answer


def test_unknown_tool_returns_error_text_not_exception():
    client = FakeClient(
        [
            resp("tool_use", tool("x", name="delete_everything", id="tu_x")),
            resp("end_turn", text("done")),
        ]
    )
    r = run_agent("delete everything", "en", client=client)
    sent = client.requests[-1]["messages"][2]["content"][0]["content"]
    assert "no tool named 'delete_everything'" in sent
    assert r.queries[0].status == "ERROR"


def test_tool_results_are_wrapped_as_data():
    client = FakeClient([resp("tool_use", tool(GOOD_SQL)), resp("end_turn", text("ok"))])
    run_agent("q", "en", client=client)
    content = client.requests[-1]["messages"][2]["content"][0]["content"]
    assert content.startswith("<tool_output>") and content.endswith("</tool_output>")
    system = client.requests[0]["system"]
    assert "never" in system and "<tool_output>" in system


def test_usage_and_cost_are_accumulated():
    client = FakeClient(
        [
            resp("tool_use", tool(GOOD_SQL), inp=1000, out=200),
            resp("end_turn", text("ok"), inp=1500, out=300),
        ]
    )
    r = run_agent("q", "en", client=client)
    assert (r.input_tokens, r.output_tokens) == (2500, 500)
    assert r.cost_usd == round(cost_usd("claude-haiku-5-5", 2500, 500), 6)


def test_per_request_cost_brake(monkeypatch):
    monkeypatch.setenv("MAX_REQUEST_USD", "0.0001")
    # 2,000 output tokens on Haiku 5.5 = $0.001 > cap after the first call
    client = FakeClient([resp("tool_use", tool(GOOD_SQL), inp=100, out=2000)] * 3)
    r = run_agent("q", "en", client=client)
    assert r.stop_reason == "request_budget"
    assert client.calls == 1
    assert r.queries == []  # stopped before running more tools


def test_thinking_blocks_are_ignored_in_the_answer():
    from .conftest import Blk

    client = FakeClient([resp("end_turn", Blk(type="thinking", thinking="..."), text("Answer"))])
    assert run_agent("q", "en", client=client).answer == "Answer"


def test_language_detection():
    assert detect_lang("ما أعلى المدن ربحاً في 2024؟") == "ar"
    assert detect_lang("Top cities by profit in 2024?") == "en"
