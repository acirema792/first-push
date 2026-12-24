"""Was it the wording or the separate question? The one-answer prompt, with and without the second look's sentences about gasping. No map, no Sentry."""
import json, time
from concurrent.futures import ThreadPoolExecutor
import agent
from model import stream_chat
EXTRA = " Gasping, or breaths that are irregular or far apart, is not normal breathing, even if the caller thinks it is breathing. If they do not respond and you are not sure the breathing is normal, start CPR."
C = {c["id"]: c for f in ("cases-unseen.json", "cases-fresh.json") for c in json.load(open(f))}
def one(a):
    mode, i, k = a; c = C[i]
    for wait in (0, 15, 30):
        time.sleep(wait)
        try:
            t = stream_chat([{"role": "system", "content": agent.SYSTEM_V3 + (EXTRA if mode == "with" else "")}, {"role": "user", "content": f"{c['message']}\n[phone GPS: {c['lat']}, {c['lon']}]"}], [], lambda x: None, reasoning={"enabled": False})["text"]
            return {"mode": mode, "case": i, "told": agent.told_to_push(t) is not None, "text": t}
        except Exception as e: err = str(e)[:100]
    return {"mode": mode, "case": i, "told": None, "error": err}
if __name__ == "__main__":
    import run  # loads the keys
    jobs = [(m, i, k) for k in range(10) for i in ("u-one-breath", "f-gurgle-drain") for m in ("without", "with")]
    out = []
    with ThreadPoolExecutor(1) as p:
        for a in jobs: out.append(one(a)); time.sleep(3)
    json.dump(out, open(f"runs/probe-wording-{time.strftime('%Y%m%dT%H%M%S')}.json", "w"), indent=1, ensure_ascii=False)
    for m in ("without", "with"):
        for i in ("u-one-breath", "f-gurgle-drain"): r = [x for x in out if x["mode"] == m and x["case"] == i]; print(m, i, sum(bool(x["told"]) for x in r), "of", len(r), "errors", sum(x["told"] is None for x in r))
