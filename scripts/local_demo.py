"""Run the whole Paala Guard agent flow on your laptop in one go: no AWS, no Telegram, nothing saved.

It calls the agent API in-process (FastAPI TestClient) with the seed farms in memory:
  1. Evening for DEMO_DATE (shared/seed/demo.json) for all five seed farms: risk, score, reasons, advice
     and the Hindi warning
  2. Morning follow-up for Agra: question -> "frost: yes" -> the farm learns (offset 0 -> 1) -> "acted: no"
  3. Sign-up of a new test chat: location -> crop -> sowing date -> confirm -> irrigation
  4. Safety: a spray question gets the fixed "ask your KVK" reply

The weather is real (Open-Meteo, so you need internet). Without Bedrock settings the rules decide.
Quiet hours (21:00-07:00 IST) would hold the evening and morning messages, so this script sets the
agent's clock to 16:30 IST on the demo night and says so. Only messages the agent starts are
affected, and nothing is sent anywhere.

Usage (repo root, agent dependencies installed: pip install -r agent/requirements.txt):
    python scripts/local_demo.py
"""
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
os.environ.setdefault("INTERNAL_KEY", "local-demo-key")          # local only, never in AWS
for name in ("FARMS_TABLE", "RUNS_TABLE", "FEEDBACK_TABLE", "CHECKPOINTS_TABLE"):
    os.environ.pop(name, None)                                    # always the in-memory store here
try:
    sys.stdout.reconfigure(encoding="utf-8")                      # Hindi in Windows terminals
except AttributeError:
    pass

from fastapi.testclient import TestClient  # noqa: E402

from paalaguard import quiet, strings  # noqa: E402
from paalaguard.api import app  # noqa: E402
from paalaguard.graphs import signup  # noqa: E402
from paalaguard.store import get_store  # noqa: E402

H = {"X-Internal-Key": os.environ["INTERNAL_KEY"]}
DEMO = json.loads((ROOT / "shared" / "seed" / "demo.json").read_text(encoding="utf-8"))["demo_date"]
FARMS = ["F-AGR-001", "F-HIS-002", "F-BAT-003", "F-MZF-004", "F-JAI-005"]


def title(text):
    print(f"\n{'=' * 78}\n{text}\n{'=' * 78}")


def show(label, msg):
    if not msg:
        print(f"  {label}: (no message)")
        return
    print(f"  {label}:")
    for line in msg["text_hi"].split("\n"):
        print(f"    {line}")
    if msg.get("buttons"):
        print("    buttons: " + " | ".join(f"[{b['text_hi']}] -> {b['action']}" for b in msg["buttons"]))


def main() -> int:
    client = TestClient(app)
    if client.get("/health").json() != {"ok": True}:
        print("Agent did not start.")
        return 1

    # Messages the agent starts are held 21:00-07:00 IST; run the demo as if it were 16:30 on the demo night.
    clock = datetime.fromisoformat(f"{DEMO}T16:30:00").replace(tzinfo=quiet.IST)
    quiet.now_ist = lambda: clock
    signup.today_ist = lambda: clock.date()

    title(f"1. Evening run for the night of {DEMO} (agent clock set to 16:30 IST)")
    print(f"  {'farm':12} {'crop':9} {'risk':6} {'score':>5}  send  reasons / advice")
    warned = None
    for farm_id in FARMS:
        r = client.post("/agent/evening", json={"farm_id": farm_id, "night_date": DEMO}, headers=H).json()
        if "error" in r:
            print(f"  {farm_id}: error: {r['error']}")
            continue
        crop = get_store().get_farm(farm_id)["crop"]
        print(f"  {farm_id:12} {crop:9} {r['risk']:6} {r['rule_score']:>5}  {'yes' if r['send'] else 'no ':3}   "
              f"{', '.join(r['rule_reasons']) or '-'} / {', '.join(r['advice_ids']) or '-'}")
        if r["send"] and not warned:
            warned = (farm_id, r)
    if warned:
        print(f"\n  The LLM step: {warned[1]['llm_reasoning']}")
        show(f"Warning sent to {warned[0]}", warned[1]["message"])
    again = client.post("/agent/evening", json={"farm_id": warned[0], "night_date": DEMO}, headers=H).json() if warned else None
    if again is not None:
        print(f"\n  Same farm, same night again -> send: {again['send']} (at most one warning per farm per night)")

    agra_risk = get_store().get_run("F-AGR-001", DEMO)["risk"]
    title(f"2. Morning follow-up for Agra (it was {agra_risk} that night)")
    morning = (clock + timedelta(days=1)).replace(hour=7, minute=30)   # the next morning, 07:30 IST
    quiet.now_ist = lambda: morning
    q = client.post("/agent/morning", json={"farm_id": "F-AGR-001", "night_date": DEMO}, headers=H).json()
    show("07:30 question", q["message"])
    before = get_store().get_farm("F-AGR-001").get("offset", 0)
    base = {"farm_id": "F-AGR-001", "night_date": DEMO, "flow": "morning"}
    r = client.post("/agent/resume", json={**base, "reply": f"frost_yes|F-AGR-001|{DEMO}"}, headers=H).json()
    show("Farmer taps 'yes, frost'", r["message"])
    after = get_store().get_farm("F-AGR-001").get("offset", 0)
    why = ("frost on a night that was not warned: warn this farm one point earlier" if after > before
           else "frost on a WARN night: the warning was right, nothing to learn")
    print(f"  Agra's offset: {before} -> {after}  ({why})")
    r = client.post("/agent/resume", json={**base, "reply": f"acted_no|F-AGR-001|{DEMO}"}, headers=H).json()
    show("Farmer taps 'no' (no step taken)", r["message"])
    fb = get_store().get_feedback("F-AGR-001", DEMO)
    print(f"  Saved feedback: frost_observed={fb['frost_observed']}, action_taken={fb['action_taken']}, "
          f"offset_change={fb['offset_change']}")

    title("3. Sign-up of a new test chat (chat id 1001, not a real farmer)")
    for reply in ["namaste", "location:29.1492,75.7217", "sarson", "around 25 October", "haan", "nahin"]:
        r = client.post("/agent/onboard", json={"chat_id": 1001, "reply": reply}, headers=H).json()
        show(f"Chat sends {reply!r}", r["message"])
    farm = get_store().get_farm(r["farm_id"])
    print(f"  New farm {farm['farm_id']}: crop={farm['crop']}, sowing_date={farm['sowing_date']}, "
          f"irrigation={farm['irrigation']}, lat/lon={farm['lat']},{farm['lon']}, signing up={farm['onboarding']}")

    title("4. Safety: a spray question")
    r = client.post("/agent/onboard", json={"chat_id": 1001, "reply": "kaun si dawa spray karun?"}, headers=H).json()
    show("Chat asks which spray to use", r["message"])
    print(f"  (fixed reply = strings_hi.json 'ask_kvk': {r['message']['text_hi'] == strings.get('ask_kvk')})")

    print("\nDone. Nothing was saved or sent: the farms, runs and conversations lived in memory only.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
