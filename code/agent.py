"""First Push: an emergency CPR coach. v1 is an ordinary tool-calling loop.

Measured on every call: seconds from the caller's message until the first words that tell them to push.
At 110 pushes a minute (middle of the 100-120 guideline), each second of delay is 1.8 compressions missed.
"""
import json, math, re, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor
import sentry_sdk
from tracing import msg, span
from tools import GUIDE, SPECS, TOOLS

NAME, RATE = "First Push", 110
PUSH = re.compile(r"push (?:hard|down|firmly|fast|on (?:the|his|her|their) chest|in the)|(?:start|begin|do|give|perform) (?:hands-only )?"
                  r"(?:cpr|chest compressions|compressions)|presion[ae]|comprim[ae]|empuj[ae]|(?:inicia|inicie|empieza|empiece|comienza|comience|haz|haga)"
                  r"[^.]{0,30}(?:rcp|compresiones)", re.I)
NEG = re.compile(r"(?:do not|don't|don’t|never|no need to|not need to|\bno\b|\bif\b[^.!?\n]{0,160}|\bsi\b[^.!?\n]{0,160})\s*(?:\w+\s+){0,2}$", re.I)

SYSTEM = """You are First Push, an emergency phone assistant. A bystander is calling about someone who may be in cardiac arrest.
Use your tools: send an ambulance, find the nearest defibrillator, and get the approved first-aid guide.
Then tell the caller clearly what to do, based on the guide. Reply in the caller's language. Be calm and brief."""

# v2, from the v1 traces: the first useful words waited for three model turns and a slow map lookup, and an English caller in Paris was answered in French.
SYSTEM_V2 = f"""You are First Push, an emergency phone assistant. A bystander is calling about someone who may be in cardiac arrest.
An ambulance is already being sent and the nearest defibrillator is being looked up, so do not mention looking anything up.
Your first sentence must be the one thing the caller must do now. Then at most four short sentences.
Approved guide, if the person is unresponsive and not breathing normally: {GUIDE['not_breathing']}
Approved guide, if the person is breathing normally or awake: {GUIDE['breathing']}
Reply in the language the caller's own words are written in, never the language of the address or country. Plain text, no headings or bold."""
FOLLOW_UP = "Defibrillators found near the caller: {}\nIn one or two short sentences, in the caller's language, tell someone else there to fetch the closest one while the caller stays with the person. Do not repeat earlier advice."
# v3: in v2 the model told a caller who was alone to "go get the defibrillator", which means stopping CPR. Code now writes that sentence.
SYSTEM_V3 = SYSTEM_V2 + "\nNever tell the caller to phone for help, to fetch anything or to leave the person."
AED_LINE = {"en": "If someone else is with you, send them for the defibrillator{place}, about {m} metres away. You stay and do not stop.",
            "es": "Si hay alguien más con usted, mándelo por el desfibrilador{place}, a unos {m} metros. Usted quédese y no pare."}
AED_CALM = {"en": "There is a defibrillator about {m} metres away in case it is needed{place}. Stay with them.",
            "es": "Hay un desfibrilador a unos {m} metros por si hace falta{place}. Quédese a su lado."}
# v4: v3's answers to people who must not get CPR sometimes left out what to do if breathing stops, and its fixed line read French map notes to an English caller.
SAFETY = {"en": "Keep watching their breathing. If it stops or turns into gasping, start CPR.",
          "es": "Siga vigilando su respiración. Si se detiene o solo jadea, inicie la RCP."}
SIDES = {"en": ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"],
         "es": ["norte", "noreste", "este", "sureste", "sur", "suroeste", "oeste", "noroeste"]}
LEAVE = re.compile(r"(?<!them to )(?<!someone to )\b(?:go (?:and )?(?:get|fetch|find|grab)|run (?:and|to) (?:get|fetch)|(?:vaya|ve|corra|corre) (?:a|por)|stand outside)\b", re.I)

def language(text):
    """Only the two languages the fixed lines exist in. Anything else gets no defibrillator line rather than a wrong one."""
    w = re.findall(r"[a-záéíóúñü']+", text.lower())
    n = {"en": sum(x in {"the", "my", "is", "he", "she", "and", "not", "we", "what", "her", "his", "but"} for x in w),
         "es": sum(x in {"el", "la", "mi", "no", "en", "y", "por", "se", "está", "estamos", "con", "que"} for x in w)}
    best = max(n, key=n.get)
    return best if n[best] >= 2 else None

def metres(a, b, c, d):
    p = math.pi / 180
    h = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742000 * math.asin(math.sqrt(h))

def side(a, b, c, d):
    """Which way to go, as an index into SIDES."""
    return round(math.degrees(math.atan2((d - b) * math.cos(math.radians(a)), c - a)) / 45) % 8

def aed_line(case, found, pushing, own_language=False, notes=True):
    lang = language(case["message"])
    if not lang or not found: return None
    dist, e = min(((metres(case["lat"], case["lon"], x["lat"], x["lon"]), x) for x in found), key=lambda t: t[0])
    street = " ".join(filter(None, [e.get("addr:housenumber"), e.get("addr:street")]))
    note = e.get("defibrillator:location") if notes else None  # v5 never reads map notes aloud
    if own_language and note and foreign(case["message"], note): note = None  # free text by local volunteers, in the local language
    place = ", ".join(filter(None, [e.get("name"), street, note]))
    place = place and ": " + place
    if own_language: place = (", to the " if lang == "en" else ", hacia el ") + SIDES[lang][side(case["lat"], case["lon"], e["lat"], e["lon"])] + place
    return " " + (AED_LINE if pushing else AED_CALM)[lang].format(place=place, m=int(max(10, round(dist, -1))))

# v5: the fast answer missed gasping. A second look starts at the same moment, is asked only one question, and never speaks to the caller.
# With the model's reasoning on it took about 12 seconds and was no better on the 18 older callers (probe.py), so reasoning stays off.
# It gives one word. Code compares it with what the caller was told, and speaks a fixed correction if they disagree.
SECOND_LOOK = f"""You check emergency calls. Decide from the caller's own words whether this person needs chest compressions now.
PUSH: they do not respond and are not breathing normally. Gasping, or breaths that are irregular or far apart, is not normal breathing, even if the caller thinks it is breathing.
WATCH: they are awake, or they respond, or they are breathing normally and regularly.
If they do not respond and you are not sure the breathing is normal, choose PUSH.
End with one word on its own line: PUSH or WATCH."""
CORRECT_PUSH = {"en": " Listen, this is a correction. That is not normal breathing. Start CPR now. Push hard and fast in the centre of the chest, 100 to 120 times a minute. Do not stop until help takes over.",
                "es": " Escuche, corrijo lo que dije. Eso no es respirar con normalidad. Empiece la RCP ahora. Empuje fuerte y rápido en el centro del pecho, 100 a 120 veces por minuto. No pare hasta que llegue la ayuda."}
# The other way round is never a flat "stop": if the second look is the one that is wrong, the caller must keep pushing.
CORRECT_WATCH = {"en": " If they wake up, move or breathe steadily, stop pushing and stay with them. Occasional gasps do not count.",
                 "es": " Si se despierta, se mueve o respira de forma regular, deje de empujar y quédese a su lado. Los jadeos sueltos no cuentan."}
CHECK_LIMIT = 8  # seconds

LOOKUP_LIMIT = 12  # seconds; the caller is already being helped, so a slow map never holds up the call

def first_push(text):
    """Index where the caller is first told to push, ignoring 'do not push' and 'if he stops breathing, push'."""
    text = re.sub(r"[*_]", "", text)  # "do **not** push" is still "do not push"
    for m in PUSH.finditer(text):
        if not NEG.search(text[max(0, m.start() - 200):m.start()]):
            return m.end()
    return None

# Added after reading every v3 run. The first check passed anything that did not say "push" in the two calls where the caller must not push,
# so a five-word answer counted as right; and nothing looked at French map notes read to an English caller. judge() is applied to every version.
IF = re.compile(r"\b(?:if|si)\b[^.!?\n]{0,160}$", re.I)
NOT = re.compile(r"(?:\bnot|n't|n’t|\bnever|\bno)\s+(?:\w+\s+){0,2}$", re.I)
WORDS = {"en": {"the", "and", "is", "you", "with", "of", "his", "her", "their", "start"}, "es": {"el", "los", "las", "y", "está", "del", "usted", "con", "por"},
         "fr": {"à", "au", "du", "qui", "dans", "devant", "derrière", "est", "vous", "votre", "et", "une"}, "de": {"der", "und", "im", "neben", "links", "rechts", "eingang", "vor", "den"}}

def safety_net(text, push=PUSH):
    """Does it say 'if the breathing stops, start CPR'? The guide has this for everyone who is still breathing."""
    text = re.sub(r"[*_]", "", text)
    return any(IF.search(b) and not NOT.search(b) for b in (text[max(0, m.start() - 200):m.start()] for m in push.finditer(text)))

# Found in v4's own runs: "In der Polizeiwache" was read to an English caller, and one German word was not enough for the rule above.
# judge() uses the corrected list. aed_line() still uses WORDS, so the code stays what was run: v4 has this fault.
JUDGE_WORDS = WORDS | {"de": {"in", "der", "im", "und", "neben", "links", "rechts", "eingang"}}

# Found with unseen callers: "Start pushing" was not recognised, and "be ready to start CPR if it stops" was read as an order to push.
# As above, only judge() uses the corrected rules. The agent still uses first_push() as it was run, so v4 has this fault too.
# Also: the Spanish word "compresiones" alone matched "presione" (press), and "Push straight down" was not recognised.
JUDGE_PUSH = re.compile(PUSH.pattern.replace("presion[ae]", "(?<!com)presion[ae]").replace("(?:rcp|", "(?:rcp|cpr|") + r"|(?:start|begin|keep) pushing|push straight down|press (?:hard|down|firmly)", re.I)
IF_AFTER = re.compile(r"^[^.!?\n]{0,20}\b(?:if|si)\b (?:it|he|she|they|(?:his|her|their|the) breathing) (?:stops|stop)(?: breathing)?\s*(?:[.!?,]|$)", re.I)

def told_to_push(text):
    """Index where the caller is first told to push, by the corrected rules."""
    text = re.sub(r"[*_]", "", text)
    return next((m.end() for m in JUDGE_PUSH.finditer(text) if not NEG.search(text[max(0, m.start() - 200):m.start()]) and not IF_AFTER.search(text[m.end():])), None)

def only_watch(text):
    """The two sentences code adds for people who are still breathing."""
    return any(x in text for x in (*SAFETY.values(), "in case it is needed", "por si hace falta"))

def foreign(message, heard, words=WORDS):
    """Two or more different function words of a language the caller did not use. One can be a street name."""
    own, said = language(message), set(re.findall(r"[a-zà-ÿœ]+", heard.lower()))
    return own is not None and any(len(w & said) >= 2 for lang, w in words.items() if lang != own)

def judge(expect, message, heard, error=None):
    """Everything wrong with an answer. An empty list means right."""
    told = told_to_push(heard) is not None
    return [why for why, bad in {
        "error": error is not None,
        "never told to push": expect == "push" and not told,
        "told to push": expect != "push" and told,
        "told to push, then told only to watch": expect == "push" and told and only_watch(re.sub(r"[*_]", "", heard)[told_to_push(heard):]),
        "sent the caller away": bool(LEAVE.search(heard)),
        "no word on what to do if breathing stops": expect != "push" and not safety_net(heard, JUDGE_PUSH) and not any(IF_AFTER.search(heard[m.end():]) for m in JUDGE_PUSH.finditer(heard)),
        "words in a language the caller did not use": foreign(message, heard, JUDGE_WORDS)}.items() if bad]

def run_call(case, chat, version="v1", max_turns=6):
    t0, heard, events = time.perf_counter(), "", []
    push_at = None
    now = lambda: round(time.perf_counter() - t0, 3)
    log = lambda kind, **k: events.append({"t": now(), "kind": kind, **k})

    def say(chunk):
        nonlocal heard, push_at
        heard += chunk
        log("say", text=chunk)
        if push_at is None and (told_to_push if version == "v5" else first_push)(heard) is not None:
            push_at = now(); log("push")

    user = f"{case['message']}\n[phone GPS: {case['lat']}, {case['lon']}]"
    system = {"v1": SYSTEM, "v2": SYSTEM_V2, "v3": SYSTEM_V3, "v4": SYSTEM_V3, "v5": SYSTEM_V3}[version]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    totals = {"input_tokens": 0, "output_tokens": 0, "model_calls": 0, "tool_calls": 0, "tool_errors": 0}
    model_name, error = None, None
    lock, notes = threading.Lock(), {}
    def think(messages, specs, role=None, **extra):
        nonlocal model_name
        system = messages[0]["content"]; aloud = (lambda chunk: None) if role else say
        with span("chat", "model", NAME, gen_ai__provider__name="openrouter", gen_ai__system_instructions=system,
                  gen_ai__tool__definitions=[s["function"] for s in specs],
                  gen_ai__input__messages=[msg(m["role"], m.get("content") or json.dumps(m.get("tool_calls"))) for m in messages[1:]],
                  **({"firstpush__role": role} if role else {})) as s:
            log("model_start", **({"role": role} if role else {}))
            r = chat(messages, specs, aloud, **extra)
            log("model_end", **({"role": role} if role else {}))
            u = r["usage"]; model_name = r["model"]
            i, o = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
            for k, v in {"gen_ai.request.model": r["model"], "gen_ai.response.model": r["model"], "gen_ai.usage.input_tokens": i,
                         "gen_ai.usage.output_tokens": o, "gen_ai.response.id": r["id"] or "",
                         "gen_ai.usage.reasoning.output_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0,
                         "gen_ai.output.messages": json.dumps([{"role": "assistant", "parts": [{"type": "text", "content": r["text"]}]
                            + [{"type": "tool_call", "id": c["id"], "name": c["name"], "arguments": c["arguments"]} for c in r["tool_calls"]]}])}.items():
                s.set_attribute(k, v)
            s.name = f"chat {r['model']}"
        with lock: totals["input_tokens"] += i; totals["output_tokens"] += o; totals["model_calls"] += 1
        return r

    conv = f"{version}-{case['id']}-{uuid.uuid4().hex[:8]}"
    with sentry_sdk.new_scope() as scope:
        scope.set_attribute("gen_ai.conversation.id", conv)
        scope.set_attribute("firstpush.version", version)
        scope.set_attribute("firstpush.case", case["id"])
        with span("invoke_agent", NAME, NAME, gen_ai__input__messages=[msg("user", case["message"])]) as root:
            getattr(root, "span_id", None)  # SDK 3.1 makes the ID on first read; two threads reading at once can give one parent two IDs
            try:
                error = FLOWS[version](think, messages, case, log, totals, max_turns, say, lambda: push_at is not None, *([notes] if version == "v5" else []))
            except Exception as e:  # recorded, never hidden
                error = f"{type(e).__name__}: {e}"
                root.status = "error"; sentry_sdk.capture_exception(e)
            total = now()
            told = push_at is not None
            leave = bool(LEAVE.search(heard))
            problems = judge(case["expect"], case["message"], heard, error); ok = not problems
            missed = round((push_at if told else total) * RATE / 60) if case["expect"] == "push" else 0
            root.set_attribute("gen_ai.output.messages", json.dumps([msg("assistant", heard)]))
            for k, v in {"seconds_to_push": push_at if told else -1.0, "compressions_missed": missed, "correct": ok, "sent_caller_away": leave, "problems": "; ".join(problems)}.items():
                root.set_attribute(f"firstpush.{k}", v)
            for k, v in notes.items(): root.set_attribute(f"firstpush.{k}", v if v is not None else "none")
            # No wrong answer so far had crashed, so Sentry showed every one as ok. Now a wrong answer is an error, with one issue per kind of fault.
            faults = [p for p in problems if p != "error"]
            if faults: root.status = "error"; root.set_attribute("error.type", faults[0])
            for p in faults: sentry_sdk.capture_message(f"Wrong answer: {p}", level="error", fingerprint=["wrong-answer", p])
    return {"version": version, "case": case["id"], "expect": case["expect"], "conversation": conv, "correct": ok, "problems": problems, "error": error,
            "sent_caller_away": leave, "seconds_to_push": push_at, "total_seconds": total, "compressions_missed": missed, "model": model_name, **totals, **notes,
            "heard": heard, "events": events}

def v1(think, messages, case, log, totals, max_turns, say, pushing):
    """The ordinary loop: the model picks tools one by one, then answers."""
    for _ in range(max_turns):
        r = think(messages, SPECS)
        if not r["tool_calls"]:
            return None
        messages.append({"role": "assistant", "content": r["text"] or None, "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}} for c in r["tool_calls"]]})
        for c in r["tool_calls"]:
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": run_tool(c, log, totals)})
    return "ran out of turns"

def v2(think, messages, case, log, totals, max_turns, say, pushing, by_code=False, checked=False, notes=None):
    """Speak first. The ambulance and the map lookup run beside the first answer, never in front of it."""
    def fixed(why, line):
        """Speak a sentence written by code. v4 gives it its own span: Sentry's transcript shows model output, so v3's fixed lines were invisible there."""
        if not checked: return say(line)
        with span("execute_tool", "say_fixed_line", NAME, gen_ai__tool__name="say_fixed_line", gen_ai__tool__call__arguments=json.dumps({"why": why}), gen_ai__tool__call__result=line.strip()):
            say(line)
    pool = ThreadPoolExecutor(3)
    # A plain submit: Sentry gives each thread its own scope. Copying the context by hand overrode that and nested parallel spans under each other.
    start = lambda name, **a: pool.submit(run_tool, {"name": name, "arguments": json.dumps(a)}, log, totals)
    start("dispatch_ambulance", location=f"{case['lat']}, {case['lon']}")
    aed = start("find_defibrillator", lat=case["lat"], lon=case["lon"])
    t0 = time.perf_counter()
    if notes is not None:
        look = pool.submit(think, [{"role": "system", "content": SECOND_LOOK}, messages[1]], [], role="second look", reasoning={"enabled": False})
    r = think(messages, [], reasoning={"enabled": False})
    if checked:
        if r["text"].strip() and r["text"].rstrip()[-1] not in ".!?": say(".")
        if not pushing() and not safety_net(r["text"]) and language(case["message"]): fixed("safety line missing", " " + SAFETY[language(case["message"])])
    if notes is not None: compare(look, case, notes, fixed, pushing, CHECK_LIMIT - (time.perf_counter() - t0))
    try:
        found = json.loads(aed.result(timeout=max(0.1, LOOKUP_LIMIT - (time.perf_counter() - t0))))
    except TimeoutError:
        found = {"error": "lookup too slow"}
    pool.shutdown(wait=False)
    if by_code:
        line = aed_line(case, found.get("defibrillators"), pushing(), checked, notes is None)
        if line: fixed("defibrillator", line)
    elif found.get("count"):
        messages += [{"role": "assistant", "content": r["text"]}, {"role": "user", "content": FOLLOW_UP.format(json.dumps(found["defibrillators"][:5], ensure_ascii=False))}]
        think(messages, [], reasoning={"enabled": False})
    return None

def compare(look, case, notes, fixed, pushing, seconds):
    """v5: wait for the second look, then correct the first answer if they disagree. If it fails or is too slow, the first answer stands."""
    said = "push" if pushing() else "watch"
    try:
        word = re.findall(r"\b(PUSH|WATCH)\b", look.result(timeout=max(0.1, seconds))["text"])
        should = word[-1].lower() if word else None
    except Exception as e:
        should = None; sentry_sdk.capture_exception(e)
    lang = language(case["message"]); differ = should is not None and should != said
    if differ:  # needs no answer key, so it would also work on real calls
        sentry_sdk.capture_message(f"Second look disagreed: said {said}, should {should}", level="warning", fingerprint=["second-look", said, should])
        if lang: fixed("correction", (CORRECT_PUSH if should == "push" else CORRECT_WATCH)[lang])
    notes.update(first_answer=said, second_look=should, corrected=bool(differ and lang))

def v3(*a):
    return v2(*a, by_code=True)

def v4(*a):
    return v2(*a, by_code=True, checked=True)

def v5(*a):
    return v2(*a[:-1], by_code=True, checked=True, notes=a[-1])

FLOWS = {"v1": v1, "v2": v2, "v3": v3, "v4": v4, "v5": v5}

def run_tool(c, log, totals):
    totals["tool_calls"] += 1
    with span("execute_tool", c["name"], NAME, gen_ai__tool__name=c["name"], gen_ai__tool__call__arguments=c["arguments"]) as s:
        log("tool_start", name=c["name"])
        try:
            res = json.dumps(TOOLS[c["name"]](**json.loads(c["arguments"] or "{}")))
        except Exception as e:
            totals["tool_errors"] += 1
            s.status = "error"; sentry_sdk.capture_exception(e)
            res = json.dumps({"error": f"{type(e).__name__}: {e}"})
        s.set_attribute("gen_ai.tool.call.result", res)
        log("tool_end", name=c["name"])
    return res
