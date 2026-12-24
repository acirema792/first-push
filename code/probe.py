"""Development probe: the second look alone, on the 18 OLD callers, with three reasoning settings. No map calls. Saves every answer."""
import json, re, time, os
from concurrent.futures import ThreadPoolExecutor
import run, agent
from model import stream_chat
cases = [c for f in ("cases.json", "cases-unseen.json") for c in json.load(open(f))]
MODES = {"off": {"enabled": False}, "low": {"effort": "low"}, "on": {"enabled": True}}
def one(a):
    mode, c, k = a; t = time.perf_counter()
    try:
        r = stream_chat([{"role": "system", "content": agent.SECOND_LOOK}, {"role": "user", "content": c["message"]}], [], lambda x: None, reasoning=MODES[mode])
        w = re.findall(r"\b(PUSH|WATCH)\b", r["text"]); return {"mode": mode, "case": c["id"], "expect": c["expect"], "word": w[-1] if w else None, "s": round(time.perf_counter() - t, 2), "out": r["usage"].get("completion_tokens"), "text": r["text"][:200]}
    except Exception as e: return {"mode": mode, "case": c["id"], "expect": c["expect"], "word": None, "s": round(time.perf_counter() - t, 2), "error": str(e)[:120]}
import sys
jobs = [(m, c, 0) for c in cases for m in sys.argv[1:]]
with ThreadPoolExecutor(6) as p: out = list(p.map(one, jobs))
json.dump(out, open(f"runs/probe-{time.strftime('%Y%m%dT%H%M%S')}.json", "w"), indent=1, ensure_ascii=False)
for m in sys.argv[1:]:
    rs = [r for r in out if r["mode"] == m]; ok = [r for r in rs if r["word"] == ("PUSH" if r["expect"] == "push" else "WATCH")]; s = sorted(r["s"] for r in rs)
    print(m, f"right {len(ok)}/{len(rs)}", "median s", s[len(s)//2], "max", s[-1], "| wrong:", [(r["case"], r["word"], r.get("error", "")[:60]) for r in rs if r not in ok])
