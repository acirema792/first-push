"""Runs the real Sentry SDK against a local capture transport and reads what would be sent."""
import json, sys
from pathlib import Path
import pytest, sentry_sdk
from sentry_sdk.transport import Transport
sys.path.insert(0, str(Path(__file__).parent))
from test_agent import CASES, agent, fake

class Capture(Transport):
    items = []
    def capture_envelope(self, envelope):
        for i in envelope.items: Capture.items.append((i.type, i.payload.get_bytes()))
    def flush(self, *a, **k): pass
    def kill(self): pass

def val(a): return a["value"] if isinstance(a, dict) else a

@pytest.fixture
def spans(monkeypatch):
    Capture.items = []
    sentry_sdk.init(dsn="https://k@o1.ingest.sentry.io/1", traces_sample_rate=1.0, transport=Capture)
    def bad(**k): raise RuntimeError("HTTP 502")
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", bad)
    r = agent.run_call(CASES["gasping"], fake(("", [("find_defibrillator", {"lat": 1, "lon": 2})]), ("Start CPR now", [])))
    sentry_sdk.flush(5)
    out = [s for t, b in Capture.items if t == "span" for s in json.loads(b)["items"]]
    sentry_sdk.get_client().close(); sentry_sdk.init()
    return r, out

def test_wire(spans):
    r, out = spans
    by = {}
    for s in out: by.setdefault(val(s["attributes"]["sentry.op"]), []).append(s)
    assert {k: len(v) for k, v in by.items()} == {"gen_ai.invoke_agent": 1, "gen_ai.chat": 2, "gen_ai.execute_tool": 1}
    root = by["gen_ai.invoke_agent"][0]
    for s in out:
        assert val(s["attributes"]["gen_ai.conversation.id"]) == r["conversation"]
        assert s["trace_id"] == root["trace_id"]
        if s is not root: assert s["parent_span_id"] == root["span_id"]
    chat = by["gen_ai.chat"][0]
    assert chat["name"] == "chat fake" and val(chat["attributes"]["gen_ai.usage.input_tokens"]) == 100
    assert by["gen_ai.execute_tool"][0]["status"] == "error"
    assert val(root["attributes"]["firstpush.seconds_to_push"]) == r["seconds_to_push"]

@pytest.mark.parametrize("version", ["v2", "v3", "v4"])
def test_parallel_spans_all_hang_from_the_agent_span(monkeypatch, version):
    """The model call and the lookups run side by side. Threads sharing one Sentry scope used to nest them under each other."""
    import time
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", lambda **k: time.sleep(.05) or {"count": 1, "defibrillators": [{"lat": 51.5140, "lon": -0.1365}]})
    def chat(messages, tools, on_text, **k):
        time.sleep(.02); on_text("Start CPR now.")
        return {"text": "Start CPR now.", "tool_calls": [], "usage": {}, "model": "fake", "id": "x", "finish": "stop"}
    for _ in range(4):
        Capture.items = []
        sentry_sdk.init(dsn="https://k@o1.ingest.sentry.io/1", traces_sample_rate=1.0, transport=Capture)
        r = agent.run_call(CASES["gasping"], chat, version)
        sentry_sdk.flush(5)
        out = [s for t, b in Capture.items if t == "span" for s in json.loads(b)["items"]]
        sentry_sdk.get_client().close(); sentry_sdk.init()
        root = next(s for s in out if s["name"].startswith("invoke_agent"))
        assert len(out) >= 4 and all(s["parent_span_id"] == root["span_id"] for s in out if s is not root)
        assert all(val(s["attributes"]["gen_ai.conversation.id"]) == r["conversation"] for s in out)

def graded(monkeypatch, text, case="awake-chest-pain"):
    Capture.items = []
    sentry_sdk.init(dsn="https://k@o1.ingest.sentry.io/1", traces_sample_rate=1.0, transport=Capture)
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", lambda **k: {"count": 0, "defibrillators": []})
    def chat(messages, tools, on_text, **k):
        on_text(text)
        return {"text": text, "tool_calls": [], "usage": {}, "model": "fake", "id": "x", "finish": "stop"}
    agent.run_call(CASES[case], chat, "v3"); sentry_sdk.flush(5)
    spans = [s for t, b in Capture.items if t == "span" for s in json.loads(b)["items"]]
    events = [json.loads(b) for t, b in Capture.items if t == "event"]
    sentry_sdk.get_client().close(); sentry_sdk.init()
    return next(s for s in spans if s["name"].startswith("invoke_agent")), events

def test_a_wrong_answer_is_an_error_in_sentry(monkeypatch):
    """Nothing crashed in any wrong answer so far, so every one of them had status ok in Sentry."""
    root, events = graded(monkeypatch, "Keep watching his breathing.")
    assert root["status"] == "error"
    assert val(root["attributes"]["error.type"]) == "no word on what to do if breathing stops"
    assert [(e["message"], e["level"], e["fingerprint"]) for e in events] == [
        ("Wrong answer: no word on what to do if breathing stops", "error", ["wrong-answer", "no word on what to do if breathing stops"])]
    assert events[0]["contexts"]["trace"]["trace_id"] == root["trace_id"]

def test_a_right_answer_stays_ok_in_sentry(monkeypatch):
    root, events = graded(monkeypatch, "Do not push on his chest. If the breathing stops, start CPR.")
    assert root["status"] == "ok" and events == [] and "error.type" not in root["attributes"]

def test_v5_disagreement_is_visible_in_sentry(monkeypatch):
    """No answer key is needed for this one: the two answers disagree, so it also works on real calls."""
    from test_agent import GASP, two
    Capture.items = []
    sentry_sdk.init(dsn="https://k@o1.ingest.sentry.io/1", traces_sample_rate=1.0, transport=Capture)
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", lambda **k: {"count": 0, "defibrillators": []})
    agent.run_call(GASP, two("Do not push on his chest.", "PUSH", 0.2), "v5"); sentry_sdk.flush(5)
    out = [s for t, b in Capture.items if t == "span" for s in json.loads(b)["items"]]
    events = [json.loads(b) for t, b in Capture.items if t == "event"]
    sentry_sdk.get_client().close(); sentry_sdk.init()
    root = next(s for s in out if val(s["attributes"]["gen_ai.operation.name"]) == "invoke_agent")
    looks = [s for s in out if val(s["attributes"].get("firstpush.role", "")) == "second look"]
    said = [s for s in out if "correction" in str(val(s["attributes"].get("gen_ai.tool.call.arguments", "")))]
    assert val(root["attributes"]["firstpush.corrected"]) is True and root["status"] == "ok"
    assert len(looks) == len(said) == 1 and looks[0]["parent_span_id"] == said[0]["parent_span_id"] == root["span_id"]
    assert [(e["level"], e["message"] if "message" in e else e["logentry"]["message"]) for e in events] == [("warning", "Second look disagreed: said watch, should push")]
