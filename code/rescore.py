"""python rescore.py runs/a.json ...  Re-scores saved runs with the current checks, using the saved words and times. No model calls."""
import json, sys, agent
MSG = {c["id"]: c["message"] for f in ("cases.json", "cases-unseen.json", "cases-fresh.json") for c in json.load(open(f))}
def rescore(r):
    heard, at = "", None
    for e in r["events"]:
        if e["kind"] == "say":
            heard += e["text"]
            if at is None and agent.told_to_push(heard) is not None: at = e["t"]
    push = r["expect"] == "push"
    problems = agent.judge(r["expect"], MSG[r["case"]], heard, r["error"])
    return r | {"seconds_to_push": at, "problems": problems, "correct": not problems, "sent_caller_away": bool(agent.LEAVE.search(heard)),
                "compressions_missed": round((at if at is not None else r["total_seconds"]) * agent.RATE / 60) if push else 0}
if __name__ == "__main__":
    import run
    for f in sys.argv[1:]:
        rs = [rescore(r) for r in json.load(open(f))["runs"]]
        for r in rs: print(f"{r['version']} {r['case']:18} ok={r['correct']} push={r['seconds_to_push']} {'; '.join(r['problems'])}")
        print(f, json.dumps(run.summary(rs)))
