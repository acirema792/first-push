"""python run.py v1 [repeats] [case-id ...]   Runs live calls and saves every result, including failures."""
import json, os, sys, time, statistics as st
from pathlib import Path
HERE = Path(__file__).parent
if (HERE / ".env").exists():
    for l in (HERE / ".env").read_text().splitlines():
        if "=" in l and not l.lstrip().startswith("#"):
            k, v = l.split("=", 1); os.environ.setdefault(k.strip(), v.strip().strip('"'))
import sentry_sdk, tracing, agent
from model import stream_chat

def summary(rs):
    p = [r["seconds_to_push"] for r in rs if r["expect"] == "push" and r["seconds_to_push"] is not None]
    n = max(1, len(rs))
    return {"calls": len(rs), "correct": sum(r["correct"] for r in rs), "errors": sum(bool(r["error"]) for r in rs),
            "median_s_to_push": round(st.median(p), 2) if p else None, "min_s": min(p, default=None), "max_s": max(p, default=None),
            "median_missed": st.median([r["compressions_missed"] for r in rs if r["expect"] == "push" and r["seconds_to_push"] is not None]) if p else None,
            "input_tokens_per_call": round(sum(r["input_tokens"] for r in rs) / n), "output_tokens_per_call": round(sum(r["output_tokens"] for r in rs) / n)}

if __name__ == "__main__":
    version, repeats, only = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 1, sys.argv[3:]
    print("sentry on:", tracing.init())
    cases = [c for c in json.loads((HERE / os.environ.get("FP_CASES", "cases.json")).read_text()) if not only or c["id"] in only]
    out = []
    for i in range(repeats):
        for c in cases:
            t = time.time(); r = agent.run_call(c, stream_chat, version); out.append(r)
            time.sleep(max(0, float(os.environ.get("FP_PACE", 0)) - (time.time() - t)))  # the free tier allows 20 model calls a minute
            print(f"{r['case']:18} ok={r['correct']} push={r['seconds_to_push']} missed={r['compressions_missed']} total={r['total_seconds']}s "
                  f"calls={r['model_calls']}/{r['tool_calls']} tok={r['input_tokens']}/{r['output_tokens']} {r['error'] or ''}"[:260], flush=True)
    f = HERE / "runs" / f"{os.environ.get('FP_PREFIX', '')}{version}-{time.strftime('%Y%m%dT%H%M%S')}.json"
    f.write_text(json.dumps({"version": version, "summary": summary(out), "runs": out}, indent=1, ensure_ascii=False))
    print(json.dumps(summary(out))); print("saved", f.name); sentry_sdk.flush(10)
