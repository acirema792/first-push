"""Streaming chat client for any OpenAI-compatible endpoint. Default: a free open-weight model on OpenRouter."""
import json, os, httpx

URL = os.environ.get("FP_URL", "https://openrouter.ai/api/v1/chat/completions")
MODEL = os.environ.get("FP_MODEL", "nvidia/nemotron-3.5-lightning:free")

def stream_chat(messages, tools, on_text, model=MODEL, **extra):
    """Calls on_text(chunk) as words arrive. Returns {text, tool_calls, usage, model, id, finish}."""
    out = {"text": "", "tool_calls": [], "usage": {}, "model": model, "id": None, "finish": None}
    calls = {}
    body = {"model": model, "messages": messages, "stream": True, "stream_options": {"include_usage": True}, **extra}
    if tools:
        body["tools"] = tools
    with httpx.stream("POST", URL, json=body, timeout=60,
                      headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"}) as r:
        if r.status_code != 200:
            raise RuntimeError(f"model HTTP {r.status_code}: {r.read()[:200].decode(errors='replace')}")
        for line in r.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            d = json.loads(line[6:])
            if d.get("error"):
                raise RuntimeError(f"model error: {str(d['error'])[:200]}")
            out["model"], out["id"] = d.get("model") or out["model"], d.get("id") or out["id"]
            out["usage"] = d.get("usage") or out["usage"]
            for c in d.get("choices") or []:
                out["finish"] = c.get("finish_reason") or out["finish"]
                delta = c.get("delta") or {}
                if delta.get("content"):
                    out["text"] += delta["content"]; on_text(delta["content"])
                for t in delta.get("tool_calls") or []:
                    s = calls.setdefault(t.get("index", 0), {"id": "", "name": "", "arguments": ""})
                    f = t.get("function") or {}
                    s["id"] = t.get("id") or s["id"]; s["name"] = f.get("name") or s["name"]
                    s["arguments"] += f.get("arguments") or ""
    out["tool_calls"] = [calls[i] for i in sorted(calls)]
    return out
