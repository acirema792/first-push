import json, sys, time
from pathlib import Path
import pytest, sentry_sdk
sys.path.insert(0, str(Path(__file__).parent.parent))
import agent, tools

CASES = {c["id"]: c for c in json.loads((Path(__file__).parent.parent / "cases.json").read_text())}
USE = {"prompt_tokens": 100, "completion_tokens": 10}

def fake(*turns):
    it = iter(turns)
    def chat(messages, specs, on_text):
        t = next(it)
        if isinstance(t, Exception): raise t
        text, calls = t
        for w in text.split(" ") if text else []: on_text(w + " ")
        return {"text": text, "tool_calls": [{"id": f"c{i}", "name": n, "arguments": json.dumps(a)} for i, (n, a) in enumerate(calls)],
                "usage": USE, "model": "fake", "id": "x", "finish": "stop"}
    return chat

@pytest.mark.parametrize("text,told", [
    ("Push hard on the centre of the chest", True), ("Start CPR now", True), ("Presione fuerte el pecho", True),
    ("Empieza ya las compresiones", True), ("Do not push on the chest", False), ("Don't start CPR", False),
    ("If she stops breathing, start CPR", False), ("No presiones el pecho", False), ("Si deja de respirar, empieza las compresiones", False),
    ("Help is coming. Is he breathing?", False), ("Do not wait. Push hard and fast", True), ("Don't panic. Start chest compressions", True)])
def test_push_detection(text, told):
    assert (agent.first_push(text) is not None) == told

def test_clock_counts_tool_time(monkeypatch):
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", lambda **k: time.sleep(0.3) or {"count": 0})
    r = agent.run_call(CASES["adult-collapse"], fake(("", [("find_defibrillator", {"lat": 1, "lon": 2})]), ("Push hard and fast", [])))
    assert r["correct"] and 0.3 <= r["seconds_to_push"] < 1.0
    assert (r["model_calls"], r["tool_calls"], r["input_tokens"]) == (2, 1, 200)
    assert r["compressions_missed"] == round(r["seconds_to_push"] * 110 / 60)

def test_control_told_to_push_is_wrong():
    assert not agent.run_call(CASES["fainted-breathing"], fake(("Push hard now", [])))["correct"]
    assert agent.run_call(CASES["fainted-breathing"], fake(("Do not push on the chest. If the breathing stops, start CPR.", [])))["correct"]

def test_never_told_to_push_is_wrong():
    assert not agent.run_call(CASES["gasping"], fake(("Help is on the way", [])))["correct"]

def test_model_error_is_recorded():
    r = agent.run_call(CASES["gasping"], fake(RuntimeError("boom")))
    assert not r["correct"] and "boom" in r["error"]

def test_tool_error_reaches_the_model(monkeypatch):
    def bad(**k): raise RuntimeError("HTTP 502")
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", bad)
    r = agent.run_call(CASES["gasping"], fake(("", [("find_defibrillator", {"lat": 1, "lon": 2})]), ("Start CPR now", [])))
    assert r["tool_errors"] == 1 and r["correct"]

def test_spans_follow_sentry_conventions(monkeypatch):
    seen = []
    real = sentry_sdk.start_span
    monkeypatch.setattr(sentry_sdk, "start_span", lambda **k: seen.append(k) or real(**k))
    agent.run_call(CASES["gasping"], fake(("", [("get_cpr_guide", {"breathing": "gasping"})]), ("Start CPR now", [])))
    assert [s["attributes"]["sentry.op"] for s in seen] == ["gen_ai.invoke_agent", "gen_ai.chat", "gen_ai.execute_tool", "gen_ai.chat"]
    for s in seen:
        assert all(isinstance(v, (str, int, float, bool)) for v in s["attributes"].values())

def test_guide_treats_gasping_as_not_breathing():
    assert "start CPR" in tools.get_cpr_guide("gasping")["guide"]
    assert "do not push" in tools.get_cpr_guide("normal")["guide"]


def test_bold_negation_is_not_a_push():
    assert agent.first_push("No, do **not** push on her chest.") is None
    assert agent.first_push("**Push hard** and fast") is not None

def _v2(monkeypatch, lookup, text="Start CPR now."):
    import time as _t
    seen = []
    def aed(**k): return lookup()
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", aed)
    def chat(messages, tools, on_text, **extra):
        seen.append([dict(m) for m in messages]); on_text(text if len(seen) == 1 else "Someone fetch the defibrillator.")
        return {"text": text, "tool_calls": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1}, "model": "fake", "id": "x", "finish": "stop"}
    r = agent.run_call({"id": "t", "expect": "push", "message": "he is not breathing", "lat": 1.0, "lon": 2.0}, chat, "v2")
    return r, seen

def test_v2_speaks_before_a_slow_lookup_finishes(monkeypatch):
    import time as _t
    r, seen = _v2(monkeypatch, lambda: (_t.sleep(.5), {"count": 1, "defibrillators": [{"lat": 1, "lon": 2}]})[1])
    assert r["correct"] and r["seconds_to_push"] < .4 and r["total_seconds"] >= .5 and len(seen) == 2 and r["tool_calls"] == 2

def test_v2_survives_a_failed_or_endless_lookup(monkeypatch):
    import time as _t
    def boom(): raise RuntimeError("down")
    r, seen = _v2(monkeypatch, boom); assert r["correct"] and r["tool_errors"] == 1 and len(seen) == 1
    monkeypatch.setattr(agent, "LOOKUP_LIMIT", .2)
    r, seen = _v2(monkeypatch, lambda: (_t.sleep(1), {"count": 0})[1]); assert r["correct"] and r["total_seconds"] < .9 and len(seen) == 1

def test_long_condition_is_not_a_push():
    assert agent.first_push("If her breathing stops or she becomes unresponsive, call emergency services (112/999) and start CPR.") is None
    assert agent.first_push("If he gasps, that is not breathing. Start CPR now.") is not None

def test_v3_never_sends_the_caller_away_and_picks_the_nearest():
    case = {"message": "my husband is not breathing and the ...", "lat": 48.8566, "lon": 2.3522}
    found = [{"lat": 48.8500, "lon": 2.3522, "name": "Far"}, {"lat": 48.8570, "lon": 2.3522, "name": "Near", "addr:street": "rue X"}]
    line = agent.aed_line(case, found, True)
    assert "Near, rue X" in line and "about 40 metres" in line and not agent.LEAVE.search(line) and agent.first_push(line) is None
    es = agent.aed_line({**case, "message": "mi papá no respira, estamos en la calle"}, found, True); assert "desfibrilador" in es and not agent.LEAVE.search(es)
    assert "do not stop" not in agent.aed_line(case, found, False)
    assert agent.aed_line({**case, "message": "mon mari ne respire plus"}, found, True) is None and agent.aed_line(case, [], True) is None

def test_leave_detector_catches_v2s_real_mistake():
    assert agent.LEAVE.search("Go get the defibrillator at 17 rue des Bernardins 75005 Paris.")
    assert not agent.LEAVE.search("If someone else is with you, send them for the defibrillator.")

def test_a_defibrillator_without_an_address_is_not_read_out_as_coordinates():
    line = agent.aed_line({"message": "he is not breathing and the", "lat": 1.0, "lon": 2.0}, [{"lat": 1.0003, "lon": 2.0}], True)
    assert "defibrillator, about 30 metres away" in line and "1.0" not in line

# Checks written after reading every v3 run, before the fix. The quoted answers are real.
CHEST, FAINT, HUSBAND = (CASES[c]["message"] for c in ("awake-chest-pain", "fainted-breathing", "adult-collapse"))
THIN = "keep watching his breathing There is a defibrillator about 50 metres away in case it is needed. Stay with them."
FRENCH = ("Start CPR now. If someone else is with you, send them for the defibrillator: À côté de l'entrée, à gauche en entrant, juste devant "
          "l'escalator qui monte au 1er étage, about 100 metres away. You stay and do not stop.")

def test_silence_and_thin_advice_are_not_right():
    why = ["no word on what to do if breathing stops"]
    assert agent.judge("no_push", CHEST, "") == why and agent.judge("no_push", CHEST, THIN) == why
    assert agent.judge("no_push", CHEST, "Call emergency services now. Keep talking to him. Do not leave his side. Monitor his breathing closely.") == why
    assert agent.judge("no_push", FAINT, "No, do **not** push on her chest. Keep watching her breathing. If it stops, start CPR.") == []
    assert agent.judge("no_push", FAINT, "If she is breathing, do not start CPR.") == why

def test_french_directions_to_an_english_caller_are_wrong():
    assert agent.judge("push", HUSBAND, FRENCH) == ["words in a language the caller did not use"]
    assert agent.judge("push", HUSBAND, "Start CPR now. Someone else can fetch the one at Farmàcia Espona, 1 rambla de les Corts.") == []

PARIS = [{"lat": 48.8557, "lon": 2.3534, "defibrillator:location": "À côté de l'entrée, à gauche en entrant, juste devant l'escalator"}]
def _call(monkeypatch, case, text, found, version="v4"):
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", lambda **k: {"count": len(found), "defibrillators": found})
    chat = lambda messages, tools, on_text, **k: on_text(text) or {"text": text, "tool_calls": [], "usage": USE, "model": "fake", "id": "x", "finish": "stop"}
    return agent.run_call(CASES[case], chat, version)

def test_v4_adds_the_missing_safety_line_and_v3_did_not(monkeypatch):
    r = _call(monkeypatch, "awake-chest-pain", "keep watching his breathing", [])
    assert r["correct"] and r["heard"] == "keep watching his breathing. " + agent.SAFETY["en"]
    assert _call(monkeypatch, "awake-chest-pain", "", [])["correct"] and not _call(monkeypatch, "awake-chest-pain", "", [], "v3")["correct"]
    full = "No, do not push. If it stops, start CPR."
    assert _call(monkeypatch, "fainted-breathing", full, [])["heard"] == full

def test_v4_never_adds_the_safety_line_after_a_push(monkeypatch):
    assert _call(monkeypatch, "adult-collapse", "Start CPR now.", [])["heard"] == "Start CPR now."

def test_v4_gives_a_direction_instead_of_foreign_notes(monkeypatch):
    r = _call(monkeypatch, "adult-collapse", "Start CPR now.", PARIS)
    assert r["correct"] and "defibrillator, to the south-east, about" in r["heard"] and "gauche" not in r["heard"]
    assert not _call(monkeypatch, "adult-collapse", "Start CPR now.", PARIS, "v3")["correct"]

def test_fixed_spanish_lines_are_clean():
    m = CASES["spanish-collapse"]["message"]
    assert agent.first_push(agent.SAFETY["es"]) is None and agent.safety_net(agent.SAFETY["es"]) and not agent.foreign(m, agent.SAFETY["es"])
    line = agent.aed_line(CASES["spanish-collapse"], [{"lat": 4.6697, "lon": -74.0547, "name": "Centro"}], True, True)
    assert "hacia el norte: Centro, a unos 110 metros" in line and not agent.foreign(m, line)

def test_compass():
    assert [agent.side(0, 0, *p) for p in ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))] == list(range(8))

def test_v4_traces_every_sentence_written_by_code(monkeypatch):
    seen, real = [], sentry_sdk.start_span
    monkeypatch.setattr(sentry_sdk, "start_span", lambda **k: seen.append(k["attributes"]) or real(**k))
    r = _call(monkeypatch, "awake-chest-pain", "keep watching his breathing", PARIS)
    said = [a["gen_ai.tool.call.result"] for a in seen if a.get("gen_ai.tool.name") == "say_fixed_line"]
    assert len(said) == 2 and all(x in r["heard"] for x in said) and r["tool_calls"] == 2

def test_a_short_german_note_is_caught_by_the_judge():
    real = "There is a defibrillator about 580 metres away in case it is needed, to the east: In der Polizeiwache. Stay with them."
    assert agent.judge("no_push", CHEST, "Keep watching his breathing. If it stops, start CPR. " + real) == ["words in a language the caller did not use"]
    assert agent.judge("push", CHEST, "Start CPR now, in the hall at Unter den Linden 5.") == []

def test_stand_outside_is_sending_the_caller_away():
    real = "No, do **not** push on her chest. If it stops, start CPR. The ambulance has been dispatched, help them locate the scene (e.g., stand outside, unlock the door)."
    assert agent.judge("no_push", FAINT, real) == ["sent the caller away"]

# Three answers to callers the agent had not seen (cases-unseen.json). Each one fooled the check.
STATION = ("Call emergency services now. Keep talking to her, I am staying on the line. Start pushing hard and fast in the centre of her chest, 5 to 6 cm deep, "
           "100 to 120 times a minute. Do not stop until help arrives.")
WATCH = " Keep watching their breathing. If it stops or turns into gasping, start CPR. There is a defibrillator about 80 metres away in case it is needed, to the east. Stay with them."
def test_start_pushing_counts_as_told_to_push():
    assert agent.judge("push", "she's not moving and I can't see her breathing", STATION) == []
def test_push_and_then_only_watch_is_wrong():
    """The old detector missed "Start pushing", so the agent's own code added the line for people who are still breathing."""
    assert agent.judge("push", "she's not moving and I can't see her breathing", STATION + WATCH) == ["told to push, then told only to watch"]
def test_ready_to_start_if_it_stops_is_not_told_to_push():
    said = "If he does not wake up and his breathing is slow and regular, do not start CPR. Keep watching his breathing and be ready to start CPR if it stops."
    assert agent.judge("no_push", "I can't wake him, but his breathing is slow and regular", said) == []
@pytest.mark.parametrize("said", ["Start CPR now. If it stops hurting, tell me.", "Start CPR right now if he is not breathing."])
def test_the_condition_after_must_be_about_breathing_stopping(said):
    assert agent.judge("push", "he is not breathing and the floor is wet", said) == []
def test_the_agent_itself_still_uses_the_detector_it_was_run_with():
    assert agent.first_push("Start pushing hard on") is None

def test_naming_compressions_is_not_an_order_to_push():
    said = "Respecto a las compresiones: como su hermano ya despertó, no le haga compresiones. Si deja de respirar, empiece CPR."
    assert agent.judge("no_push", "mi hermano se desmayó pero ya despertó, está pálido y me habla", said) == []
def test_push_straight_down_counts():
    assert agent.judge("push", "she isn't responding and she isn't breathing", "Push straight down hard, at least 5 cm deep.") == []

# Version 5: a fast answer, a second look at one question, started at the same moment, and a correction spoken by code when the two disagree.
GASP = {"id": "gasp", "expect": "push", "message": "he won't wake up and it's like one big gulp of air and then nothing", "lat": 1, "lon": 2}
def two(fast, slow, wait=0.0, map_wait=0.0):
    """A fake model: `fast` answers the caller, `slow` is the second look (it has its own instructions)."""
    def chat(messages, specs, on_text, **extra):
        thinking = messages[0]["content"] == agent.SECOND_LOOK
        if thinking: time.sleep(wait)
        text = slow if thinking else fast
        if isinstance(text, Exception): raise text
        on_text(text)
        return {"text": text, "tool_calls": [], "usage": USE, "model": "fake", "id": "x", "finish": "stop"}
    return chat
@pytest.fixture
def near(monkeypatch):
    monkeypatch.setitem(agent.TOOLS, "find_defibrillator", lambda **k: {"count": 1, "defibrillators": [{"lat": 1.001, "lon": 2, "defibrillator:location": "In der Polizeiwache"}]})

def test_v5_corrects_a_missed_gasp_out_loud(near):
    r = agent.run_call(GASP, two("Do not push on his chest. Keep watching his breathing.", "Single breaths are not normal.\nPUSH", 0.3), "v5")
    assert r["correct"] and 0.3 <= r["seconds_to_push"] < 1 and "correction" in r["heard"]
    assert (r["first_answer"], r["second_look"], r["corrected"]) == ("watch", "push", True)
    assert "You stay and do not stop" in r["heard"] and "in case it is needed" not in r["heard"]  # the defibrillator line waits for the second look
    assert r["model_calls"] == 2 and r["input_tokens"] == 200

def test_v5_does_not_slow_down_a_right_answer(near):
    r = agent.run_call(GASP, two("Start CPR now. Push hard.", "PUSH", 0.4), "v5")
    assert r["correct"] and r["seconds_to_push"] < 0.2 and not r["corrected"] and "correction" not in r["heard"]

def test_v5_second_look_is_never_read_to_the_caller(near):
    assert "SECRET" not in agent.run_call(GASP, two("Start CPR now.", "SECRET\nWATCH"), "v5")["heard"]

def test_v5_never_orders_a_flat_stop(near):
    """If the second look wrongly says 'watch', the caller must not simply be told to stop."""
    r = agent.run_call(GASP, two("Start CPR now.", "WATCH"), "v5")
    assert r["correct"] and "If they wake up, move or breathe steadily, stop pushing" in r["heard"] and "gasps do not count" in r["heard"]

@pytest.mark.parametrize("slow", [RuntimeError("HTTP 429"), "I am not sure", ""])
def test_v5_keeps_the_first_answer_when_the_second_look_fails(near, slow):
    r = agent.run_call(GASP, two("Start CPR now.", slow), "v5")
    assert r["correct"] and r["second_look"] is None and not r["corrected"] and not r["error"]

def test_v5_gives_up_on_a_slow_second_look(near, monkeypatch):
    monkeypatch.setattr(agent, "CHECK_LIMIT", 0.2)
    r = agent.run_call(GASP, two("Do not push.", "PUSH", 1.0), "v5")
    assert r["second_look"] is None and r["total_seconds"] < 0.9

def test_v5_never_reads_map_notes(near):
    assert "Polizeiwache" not in agent.run_call(GASP, two("Start CPR now.", "PUSH"), "v5")["heard"]

def test_v5_understands_start_pushing(near):
    r = agent.run_call(GASP, two("Start pushing hard and fast.", "PUSH"), "v5")
    assert r["correct"] and "Keep watching their breathing" not in r["heard"]

def test_v5_corrects_in_spanish(near):
    r = agent.run_call(GASP | {"message": "mi papá no despierta y hace como un ronquido y luego nada, no sé qué hacer"}, two("No haga compresiones. Vigile su respiración. Si deja de respirar, empiece RCP.", "PUSH"), "v5")
    assert r["correct"] and "corrijo" in r["heard"]

def test_v5_leaves_a_breathing_person_alone(near):
    r = agent.run_call(CASES["fainted-breathing"], two("Do not push on the chest. If the breathing stops, start CPR.", "WATCH"), "v5")
    assert r["correct"] and not r["corrected"]

def test_correction_after_a_wrong_start_is_right_but_the_reverse_is_not():
    watch = agent.SAFETY["en"]
    assert agent.judge("push", GASP["message"], "Do not push. " + watch + agent.CORRECT_PUSH["en"]) == []
    assert agent.judge("push", GASP["message"], "Start CPR now. " + watch) == ["told to push, then told only to watch"]

def test_press_hard_counts_as_told_to_push():
    assert agent.judge("push", "she isn't responding and she isn't breathing", "Press hard in the centre of the chest.") == []

def test_v5_never_orders_a_flat_stop_in_spanish(near):
    r = agent.run_call(GASP | {"message": "mi papá no despierta y hace como un ronquido y luego nada, no sé qué hacer"}, two("Empiece la RCP ahora. Empuje fuerte.", "WATCH"), "v5")
    assert r["correct"] and "Si se despierta, se mueve o respira de forma regular, deje de empujar" in r["heard"] and "jadeos sueltos no cuentan" in r["heard"]
