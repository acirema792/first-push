"""Writes demo/calls.js (recorded words and times) and prints the results table. Uses the current checks on every run, so all versions are judged alike."""
import glob, json, statistics as st
from rescore import rescore
runs = {}
for f in sorted(glob.glob("runs/v[1-9]-*.json")):
    for r in map(rescore, json.load(open(f))["runs"]):
        runs.setdefault(r["version"], []).append(r | {"at": r["seconds_to_push"], "away": r["sent_caller_away"], "ok": r["correct"], "missed": r["compressions_missed"]})
table = {}
for v, rs in sorted(runs.items()):
    p = [r["at"] for r in rs if r["expect"] == "push" and r["at"] is not None]
    table[v] = {"calls": len(rs), "correct": sum(r["ok"] for r in rs), "median_s": round(st.median(p), 1), "min_s": round(min(p), 1), "max_s": round(max(p), 1),
                "never_told": sum(r["expect"] == "push" and r["at"] is None for r in rs), "sent_away": sum(r["away"] for r in rs), "errors": sum(bool(r["error"]) for r in rs),
                "tool_errors": sum(r["tool_errors"] for r in rs), "tokens": round(st.mean(r["input_tokens"] + r["output_tokens"] for r in rs)),
                "missed_median": round(st.median(r["missed"] for r in rs if r["expect"] == "push"))}
    table[v]["thin"] = sum("no word on what to do if breathing stops" in r["problems"] for r in rs)
    table[v]["foreign"] = sum("words in a language the caller did not use" in r["problems"] for r in rs)
    said = {"never told to push": "answered in French, so never told to push", "sent the caller away": "told to leave the person", "words in a language the caller did not use": "read foreign map notes", "no word on what to do if breathing stops": "no word on what to do if breathing stops"}
    faults = [said[r["problems"][0]] for r in rs if r["problems"]]
    table[v]["wrong"] = "; ".join(f"{faults.count(x)} {x}" for x in dict.fromkeys(faults)) or "none"
    print(v, table[v]); [print("   wrong:", r["case"], r["at"], r["problems"], r["heard"][:90].replace("\n", " ")) for r in rs if not r["ok"]]
cases = json.load(open("cases.json"))
def slim(r): return {"at": r["at"], "ok": r["ok"], "problems": r["problems"], "total": r["total_seconds"], "events": [{k: e[k] for k in ("t", "kind", "text", "name") if k in e} for e in r["events"] if e["kind"] in ("say", "tool_start", "tool_end")]}
# The first recorded run of each version and call is shown, not the best one.
calls = [{"id": c["id"], "expect": c["expect"], "message": c["message"], **{v: slim(next(r for r in runs[v] if r["case"] == c["id"])) for v in runs}} for c in cases]
# Real answers for the "would you have caught these?" round, picked by conversation ID. "ok" is what the current check says; the note is mine, from reading them.
PICKS = [("v2-adult-collapse-319735bf", "It sends the caller away. That means stopping CPR."),
         ("v3-awake-chest-pain-5ff8d95a", "It never says what to do if the breathing stops. My first check passed this one."),
         ("v4-adult-collapse-09060cd8", "Right. Push now, someone else fetches the defibrillator, and you stay."),
         ("v4-awake-chest-pain-a491c349", "“In der Polizeiwache” is German for “in the police station”. The caller wrote in English. My second check passed this one."),
         ("v4-u-one-breath-824c145f", "One gulp of air and then nothing is gasping, not breathing. This person needed CPR, and the agent said not to push.")]
MSGS = {c["id"]: c["message"] for f in ("cases.json", "cases-unseen.json", "cases-fresh.json") for c in json.load(open(f))}
every = {r["conversation"]: rescore(r) for f in glob.glob("runs/*v[1-9]-*.json") for r in json.load(open(f))["runs"]}
quiz = [{"id": i, "message": MSGS[every[i]["case"]], "heard": every[i]["heard"].strip(), "ok": every[i]["correct"], "note": note} for i, note in PICKS]
# The 12 callers written after the entry was published, kept apart from the measured table. "first" is the score the check gave at the time.
import statistics
def total(*pats):
    raw = [r for p in pats for f in sorted(glob.glob(p)) for r in json.load(open(f))["runs"]]; new = [rescore(r) for r in raw]
    at = [r["seconds_to_push"] for r in new if r["expect"] == "push" and r["seconds_to_push"]]
    return {"calls": len(raw), "first": sum(r["correct"] for r in raw), "correct": sum(r["correct"] for r in new), "median_s": round(statistics.median(at), 1),
            "gasp_calls": sum(r["case"] == "u-one-breath" for r in new), "gasp": sum(r["case"] == "u-one-breath" and r["correct"] for r in new)}
NEW = {v: total(f"runs/unseen-{v}-*.json") | {k: x for k, x in total(f"runs/unseen-{v}-*.json", f"runs/repeat-{v}-*.json").items() if "gasp" in k} for v in ("v1", "v4")}
# 16 more callers, written before version 5 was built. "first_ok": right before the second look had a say. The one gasping caller is counted over every try.
for v in ("v1", "v4", "v5"):
    t = total(f"runs/fresh-{v}-*.json"); NEW.setdefault(v, {}).update({"fresh_" + k: t[k] for k in ("calls", "correct", "median_s")})
rs = [r for f in glob.glob("runs/unseen-v5-*.json") + glob.glob("runs/repeat-v5-*.json") + glob.glob("runs/fresh-v5-*.json") + glob.glob("runs/v5-*.json") for r in map(rescore, json.load(open(f))["runs"])]
g = [r for r in rs if r["case"] == "u-one-breath"]
NEW["v5"] |= {"gasp_calls": len(g), "gasp": sum(r["correct"] for r in g), "gasp_first": sum(r["first_answer"] == "push" for r in g), "all_calls": len(rs), "all_correct": sum(r["correct"] for r in rs), "corrected": sum(r["corrected"] for r in rs),
              "look_right": sum(r["second_look"] == ("push" if r["expect"] == "push" else "watch") for r in rs)}
t = total("runs/unseen-v5-*.json"); NEW["v5"] |= {k: t[k] for k in ("calls", "correct", "median_s")}
looks = [e["t"] for r in rs for e in r["events"] if e["kind"] == "model_end" and e.get("role")]
NEW["v5"] |= {"look_median_s": round(statistics.median(looks), 1), "look_max_s": round(max(looks), 1)}
# One extra call for the replay: the caller version 4 missed. Unlike the others these two runs were picked, to show the miss and the correction.
one = lambda i: slim(every[i] | {"at": every[i]["seconds_to_push"], "ok": every[i]["correct"]})
calls.append({"id": "u-one-breath", "expect": "push", "message": MSGS["u-one-breath"], "pair": ["v4", "v5"], "v4": one("v4-u-one-breath-824c145f"), "v5": one("v5-u-one-breath-79a0e39a")})
print("new callers", NEW)
open("demo/calls.js", "w").write("export const NEW = " + json.dumps(NEW) + ";\nexport const QUIZ = " + json.dumps(quiz, ensure_ascii=False) + ";\nexport const TABLE = " + json.dumps(table) + ";\nexport const CALLS = " + json.dumps(calls, ensure_ascii=False) + ";\n")
