"""Sign-up graph through /agent/onboard and /agent/resume: steps, interrupts, commands."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import client_error
from paalaguard import strings
from paalaguard.graphs import signup

KEY = "test-internal-key"
H = {"X-Internal-Key": KEY}
CHAT = 987654321
TODAY = "2026-12-19"            # the fixed test clock (conftest)


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("INTERNAL_KEY", KEY)
    from paalaguard import auth
    auth.internal_key.cache_clear()
    from paalaguard.api import app
    yield TestClient(app)
    auth.internal_key.cache_clear()


def say(client, text):
    return client.post("/agent/onboard", json={"chat_id": CHAT, "reply": text}, headers=H).json()


def tap(client, r, action):
    """A button tap: WF1 sends callback_data to /agent/resume (its flow guess may be wrong)."""
    body = {"farm_id": r["farm_id"], "night_date": r["night_date"], "flow": "morning",
            "reply": f"{action}|{r['farm_id']}|{r['night_date']}"}
    return client.post("/agent/resume", json=body, headers=H).json()


def actions(r):
    return [b["action"] for b in r["message"]["buttons"]]


def test_full_signup_with_buttons_and_bedrock_date(client, store, llm):
    llm.tasks["sowing_date"] = '{"date": "2026-10-27"}'
    r = say(client, "namaste")
    farm_id = r["farm_id"]
    assert r["done"] is False and r["night_date"] == TODAY and str(CHAT) not in farm_id
    assert store.get_farm(farm_id)["onboarding"] is True
    assert r["message"]["text_hi"].endswith(strings.get("onb_ask_location"))

    r = say(client, "location:29.1492,75.7217")
    assert r["message"]["text_hi"] == strings.get("onb_ask_crop")
    assert actions(r) == ["crop_potato", "crop_mustard", "crop_chickpea", "crop_wheat", "crop_tomato",
                          "crop_peas", "crop_vegetables"]
    assert all(len(f"{a}|{farm_id}|{TODAY}".encode()) <= 64 for a in actions(r))

    r = tap(client, r, "crop_mustard")
    assert r["flow"] == "onboard" and r["message"]["text_hi"] == strings.get("onb_ask_sowing")

    r = say(client, "diwali ke do din baad")                   # no clear date: Bedrock reads it
    assert r["message"]["text_hi"] == strings.get("onb_confirm_sowing", day=27, month=strings.get_list("months")[9],
                                                  year=2026)
    assert actions(r) == ["sow_yes", "sow_no"]
    assert llm.task_calls("sowing_date") == ["claude-primary"]

    r = tap(client, r, "sow_yes")
    assert r["message"]["text_hi"] == strings.get("onb_ask_irrigation") and actions(r) == ["irr_yes", "irr_no"]
    r = tap(client, r, "irr_no")
    assert r["done"] is True and r["message"]["text_hi"] == strings.get("onb_done")

    farm = store.get_farm(farm_id)
    assert farm["onboarding"] is False and farm["chat_id"] == CHAT and farm["crop"] == "mustard"
    assert (farm["lat"], farm["lon"]) == (29.1492, 75.7217) and farm["sowing_date"] == "2026-10-27"
    assert farm["irrigation"] is False and farm["offset"] == 0 and farm["paused"] is False


def test_typed_answers_and_rule_parsed_date_need_no_bedrock(client, store, llm):
    say(client, "location:27.17,78.01")
    r = say(client, "aalu")
    assert r["message"]["text_hi"] == strings.get("onb_ask_sowing")
    r = say(client, "around 25 October")
    assert "25" in r["message"]["text_hi"] and strings.get_list("months")[9] in r["message"]["text_hi"]
    r = say(client, "हाँ")
    r = say(client, "haan")
    assert r["done"] is True
    farm = store.get_farm(r["farm_id"])
    assert farm["crop"] == "potato" and farm["sowing_date"] == "2026-10-25" and farm["irrigation"] is True
    assert llm.task_calls("sowing_date") == []


def test_first_message_can_be_the_location(client, store):
    r = say(client, "location:30.21,74.95")
    assert r["message"]["text_hi"] == strings.get("onb_ask_crop")


def test_bad_answers_repeat_the_question(client, store, llm):
    llm.tasks["sowing_date"] = '{"date": null}'
    say(client, "hi")
    r = say(client, "mera khet Hisar mein hai")
    assert r["message"]["text_hi"] == strings.get("onb_bad_location") + "\n" + strings.get("onb_ask_location")
    r = say(client, "location:51.5,-0.12")                            # outside India
    assert r["message"]["text_hi"].startswith(strings.get("onb_bad_location"))
    say(client, "location:29.2,75.6")
    r = say(client, "rice")
    assert r["message"]["text_hi"] == strings.get("use_buttons") + "\n" + strings.get("onb_ask_crop")
    say(client, "gehun")
    r = say(client, "pata nahin")
    assert r["message"]["text_hi"] == strings.get("onb_bad_sowing") + "\n" + strings.get("onb_ask_sowing")
    r = say(client, "25 March")                                       # more than 8 months ago, and Bedrock says null
    assert r["message"]["text_hi"].startswith(strings.get("onb_bad_sowing"))


def test_bedrock_failure_on_date_falls_back_to_asking_again(client, store, llm):
    llm.tasks["sowing_date"] = client_error("AccessDeniedException")
    say(client, "location:29.2,75.6")
    say(client, "chana")
    r = say(client, "jab pehli thand padi")
    assert r["message"]["text_hi"].startswith(strings.get("onb_bad_sowing"))


def test_bedrock_date_in_the_future_is_rejected(client, store, llm):
    llm.tasks["sowing_date"] = '{"date": "2027-01-05"}'
    say(client, "location:29.2,75.6")
    say(client, "chana")
    assert say(client, "agle mahine")["message"]["text_hi"].startswith(strings.get("onb_bad_sowing"))


def test_no_on_confirm_asks_the_date_again_and_a_typed_date_replaces_it(client, store):
    say(client, "location:29.2,75.6")
    say(client, "sarson")
    r = say(client, "25 October")
    r = tap(client, r, "sow_no")
    assert r["message"]["text_hi"] == strings.get("onb_ask_sowing")
    r = say(client, "20 October")
    r = say(client, "18 October")                                     # typed instead of tapping yes/no
    assert "18" in r["message"]["text_hi"] and actions(r) == ["sow_yes", "sow_no"]
    tap(client, r, "sow_yes")
    r = tap(client, r, "irr_yes")
    assert store.get_farm(r["farm_id"])["sowing_date"] == "2026-10-18"


def test_stop_during_signup_pauses_and_signup_continues(client, store):
    r = say(client, "location:29.2,75.6")
    r = say(client, "band karo")
    assert r["message"]["text_hi"] == strings.get("paused") and store.get_farm(r["farm_id"])["paused"] is True
    r = say(client, "gehun")                                           # sign-up carries on where it was
    assert r["message"]["text_hi"] == strings.get("onb_ask_sowing")


def test_delete_during_signup_removes_the_farm_and_thread(client, store):
    r = say(client, "location:29.2,75.6")
    farm_id = r["farm_id"]
    r = say(client, "mera data hatao")
    assert r["message"]["text_hi"] == strings.get("deleted")
    assert store.get_farm(farm_id) is None
    assert signup.GRAPH.get_state(signup._config(farm_id, TODAY)).values == {}
    r = say(client, "namaste")                                         # a new sign-up starts
    assert r["farm_id"] != farm_id and r["message"]["text_hi"].endswith(strings.get("onb_ask_location"))


def test_spray_question_during_signup_gets_ask_kvk_and_keeps_the_step(client, store):
    say(client, "location:29.2,75.6")
    assert say(client, "kaun si dawa daalun?")["message"]["text_hi"] == strings.get("ask_kvk")
    assert say(client, "aalu")["message"]["text_hi"] == strings.get("onb_ask_sowing")


def test_onboarding_farm_gets_no_agent_started_messages(client, store):
    r = say(client, "hi")
    m = client.post("/agent/morning", json={"farm_id": r["farm_id"], "night_date": "2026-12-18"}, headers=H).json()
    assert m["send"] is False


def test_signup_resume_after_interrupt_on_a_new_graph_instance(store):
    from langgraph.checkpoint.memory import InMemorySaver
    saver = InMemorySaver()
    signup.set_checkpointer(saver)
    farm_id, onboard_date, _ = signup.start(CHAT)
    signup.resume(farm_id, onboard_date, "location:29.2,75.6")
    signup.set_checkpointer(saver)                                     # "cold start"
    out, done = signup.resume(farm_id, onboard_date, f"crop_wheat|{farm_id}|{onboard_date}")
    assert done is False and out["text_hi"] == strings.get("onb_ask_sowing")


@pytest.mark.parametrize("text, expected", [
    ("25 अक्टूबर", date(2026, 10, 25)), ("२५ अक्तूबर", date(2026, 10, 25)), ("around 25 Oct", date(2026, 10, 25)),
    ("25/10", date(2026, 10, 25)), ("2026-11-05", date(2026, 11, 5)), ("5 दिसंबर", date(2026, 12, 5)),
    ("25 December", None), ("25 March", None), ("kal", None), ("31 November", None)])
def test_rule_date_parser(text, expected):
    assert signup.parse_date_rules(text, date(2026, 12, 19)) == expected


def test_signup_replies_are_answered_in_quiet_hours(client, store, fresh_threads_and_daytime):
    from conftest import DAYTIME
    fresh_threads_and_daytime["now"] = DAYTIME.replace(hour=23, minute=30)   # quiet hours
    r = say(client, "namaste")
    assert r["message"]["text_hi"].endswith(strings.get("onb_ask_location"))
    assert "held" not in r
