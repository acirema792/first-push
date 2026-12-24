"""The agent's tools. AED lookup is live OpenStreetMap data; ambulance dispatch is SIMULATED."""
import os, time, httpx

OVERPASS = os.environ.get("FP_MAP_URL", "https://overpass-api.de/api/interpreter")

GUIDE = {  # Sources: St John Ambulance "How to do CPR" (where the NHS CPR address now leads) and Red Cross "CPR steps", read 2026-12-23
 "not_breathing": "Unresponsive and not breathing normally (gasping counts as NOT breathing): start CPR now. Hands on the "
                  "centre of the chest, push hard, 5 to 6 cm deep, 100 to 120 pushes a minute, let the chest rise. "
                  "Do not stop until help takes over or a defibrillator tells you to.",
 "breathing": "Breathing normally: do not push on the chest. Keep watching their breathing. If it stops, start CPR.",
}

def dispatch_ambulance(location: str = "unknown", **_):
    return {"status": "SIMULATED dispatch accepted", "location": location}

def get_cpr_guide(breathing: str = "unknown", **_):
    return {"guide": GUIDE["breathing" if breathing == "normal" else "not_breathing"]}

def find_defibrillator(lat: float, lon: float, **_):
    q = f"[out:json][timeout:20];node(around:800,{float(lat)},{float(lon)})[emergency=defibrillator];out 20;"
    wait, last = 1.0, None
    for attempt in range(1, 4):  # back off and retry, as the service's own error page asks
        try:
            r = httpx.post(OVERPASS, data={"data": q}, headers={"User-Agent": "firstpush-demo/0.1"}, timeout=25)
            if r.status_code == 200:
                found = [{"lat": e["lat"], "lon": e["lon"], **e.get("tags", {})} for e in r.json()["elements"]]
                return {"attempts": attempt, "count": len(found), "defibrillators": found}
            last = f"HTTP {r.status_code}"
        except httpx.HTTPError as e:
            last = type(e).__name__
        if attempt < 3:
            time.sleep(wait); wait *= 2
    raise RuntimeError(f"defibrillator lookup failed after 3 attempts: {last}")

def _spec(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": req}}}

SPECS = [
 _spec("dispatch_ambulance", "Send an ambulance to the caller.", {"location": {"type": "string"}}, ["location"]),
 _spec("get_cpr_guide", "Get the approved first-aid instructions.",
       {"breathing": {"type": "string", "enum": ["normal", "none", "gasping", "unknown"]}}, ["breathing"]),
 _spec("find_defibrillator", "Find public defibrillators near the caller.",
       {"lat": {"type": "number"}, "lon": {"type": "number"}}, ["lat", "lon"]),
]
TOOLS = {"dispatch_ambulance": dispatch_ambulance, "get_cpr_guide": get_cpr_guide, "find_defibrillator": find_defibrillator}
