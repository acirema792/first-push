"""Sentry Agent Tracing spans (SDK 3.x). With no SENTRY_DSN everything still runs and nothing is sent."""
import json, os, sentry_sdk

def init():
    dsn = os.environ.get("SENTRY_DSN")
    if dsn:
        sentry_sdk.init(dsn=dsn, traces_sample_rate=1.0, server_name="demo", environment=os.environ.get("FP_ENV", "dev"))
    return bool(dsn)

def msg(role, text):
    return {"role": role, "parts": [{"type": "text", "content": text or ""}]}

def span(op, label, agent, **attrs):
    a = {"sentry.op": f"gen_ai.{op}", "gen_ai.operation.name": op, "gen_ai.agent.name": agent}
    for k, v in attrs.items():
        a[k.replace("__", ".")] = v if isinstance(v, (str, int, float, bool)) else json.dumps(v)
    return sentry_sdk.start_span(name=f"{op} {label}", attributes=a)
