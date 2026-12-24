# First Push

![The same call answered by two versions of the agent, at real speed](img/0-two-calls.gif)

An AI agent that coaches a bystander through CPR, measured by the chest compressions missed before it says "push". Built for the DEV Sentry Agent Tracing Challenge.

**[Try the demo](https://acirema792.github.io/first-push/)** (recorded runs, nothing to install) · **[Read the post](https://dev.to/oscar_ariza_7f9e69098e388/my-ai-agent-did-its-paperwork-while-someones-heart-had-stopped-sentrys-traces-showed-me-3k40)**

> A test agent, not a medical product. The callers are invented. In a real emergency, call your local number.

## Check the numbers yourself

No keys and no network needed once the packages are installed:

```bash
cd code
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q          # the agent, the check, and what is really sent to Sentry
.venv/bin/python build_demo.py         # recomputes the results table from the saved runs
.venv/bin/python rescore.py runs/unseen-*.json   # the 12 callers it had never seen
.venv/bin/python rescore.py runs/fresh-*.json    # 16 more, written before version 5
```

Every measured call is in `code/runs/`, including the wrong answers. Each one keeps its Sentry conversation ID.

## Where things are

| File | What it does |
|---|---|
| `code/agent.py` | The five versions, the check, and the block that marks a wrong answer as an error in Sentry |
| `code/tracing.py` | The Sentry spans |
| `code/tools.py` | Ambulance (**simulated**) and defibrillator search (**live OpenStreetMap data**) |
| `code/cases.json`, `code/cases-unseen.json`, `code/cases-fresh.json` | The callers and their right answers |
| `code/tests/` | Offline tests |

## Run it live

Copy `code/.env.example` to `code/.env`, fill in your own Sentry DSN and OpenRouter key, then run `.venv/bin/python run.py v5 1`.

## Known faults

No version is safe. Version 1 told a caller to keep an unconscious drunk friend on his back. Version 4 failed in 5 of 8 tries to recognise one caller's description of gasping. It can say "Start pushing" and then "Keep watching their breathing". It can read a map note in the wrong language. Version 5 corrects most missed gasping calls, but it still missed that caller in 1 of 10 tries. It can still say "Keep watching their breathing" just before a correction, and read aloud the correction would come many seconds later. The map server was down in all its measured calls, so its defibrillator line was only heard in three trial calls. No version gives no rescue breaths after drowning. The check is a fixed text rule for English and Spanish only.

Defibrillator data © OpenStreetMap contributors, under the [ODbL](https://www.openstreetmap.org/copyright).
