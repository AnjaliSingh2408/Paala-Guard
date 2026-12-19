import pytest
from fastapi.testclient import TestClient

from paalaguard import strings

KEY = "test-internal-key"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("INTERNAL_KEY", KEY)
    from paalaguard import auth
    auth.internal_key.cache_clear()
    from paalaguard.api import app
    yield TestClient(app)
    auth.internal_key.cache_clear()


H = {"X-Internal-Key": KEY}
NIGHT = "2026-01-12"


def test_health_needs_no_key(client):
    assert client.get("/health").json() == {"ok": True}


@pytest.mark.parametrize("path", ["/agent/onboard", "/agent/evening", "/agent/morning", "/agent/resume"])
@pytest.mark.parametrize("headers", [{}, {"X-Internal-Key": "wrong"}])
def test_agent_routes_need_the_key(client, path, headers):
    r = client.post(path, json={}, headers=headers)
    assert r.status_code == 401
    assert r.json() == {"error": "missing or wrong X-Internal-Key", "fallback": False}


def test_evening_runs_the_graph(client, store, forecast, llm):
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": NIGHT}, headers=H).json()
    assert r["risk"] == "WARN" and r["send"] is True
    assert r["message"]["button_keys"] == ["btn_ack", "btn_more"]
    assert r["message"]["buttons"] == [{"key": "btn_ack", "text_hi": strings.get("btn_ack"), "action": "ack"},
                                       {"key": "btn_more", "text_hi": strings.get("btn_more"), "action": "more"}]
    assert r["message"]["text_hi"].startswith(strings.get("forecast_prefix"))
    assert r["advice_ids"] and store.get_run("F-AGR-001", NIGHT)["message_hi"] == r["message"]["text_hi"]
    assert set(r) == {"farm_id", "night_date", "risk", "rule_score", "rule_reasons", "llm_reasoning",
                      "advice_ids", "send", "message"}
    assert "chat_id" not in r


def test_evening_none_sends_nothing(client, store, forecast, llm):
    from conftest import WARM
    forecast(WARM)
    llm.script["claude-primary"] = '{"risk": "NONE", "reasoning": "warm"}'
    r = client.post("/agent/evening", json={"farm_id": "F-BAT-003", "night_date": NIGHT}, headers=H).json()
    assert r["risk"] == "NONE" and r["send"] is False and r["message"] is None


def test_evening_weather_fallback_message_has_no_buttons(client, store, forecast, llm):
    forecast(None)
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": NIGHT}, headers=H).json()
    assert r["message"] == {"text_hi": strings.get("fallback_weather"), "button_keys": [], "buttons": []}


def test_unknown_farm_is_404_and_bad_date_is_400(client, store, forecast, llm):
    r = client.post("/agent/evening", json={"farm_id": "F-XXX-999", "night_date": NIGHT}, headers=H)
    assert r.status_code == 404 and r.json()["fallback"] is False
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": "12-01-2026"}, headers=H)
    assert r.status_code == 400 and "night_date" in r.json()["error"]
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": "2026-13-45"}, headers=H)
    assert r.status_code == 400


def test_demo_date_needs_demo_json(client, store, forecast, llm, monkeypatch, tmp_path):
    from paalaguard import api
    monkeypatch.setattr(api, "DEMO_FILES", [tmp_path / "demo.json"])
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": "DEMO_DATE"}, headers=H)
    assert r.status_code == 400 and "DEMO_DATE" in r.json()["error"]
    (tmp_path / "demo.json").write_text('{"demo_date": "2026-01-12", "why": "test"}')
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": "DEMO_DATE"}, headers=H)
    assert r.status_code == 200 and r.json()["night_date"] == "2026-01-12"


def test_morning_asks_about_frost(client, store):
    r = client.post("/agent/morning", json={"farm_id": "F-HIS-002", "night_date": NIGHT}, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("q_frost", name="Sunita")
    assert r["message"]["button_keys"] == ["btn_yes", "btn_no"]
    assert [b["action"] for b in r["message"]["buttons"]] == ["frost_yes", "frost_no"]


def test_morning_missed_frost_says_sorry_then_asks_action(client, store):
    body = {"farm_id": "F-BAT-003", "night_date": NIGHT, "flow": "morning", "reply": f"frost_yes|F-BAT-003|{NIGHT}"}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["done"] is False
    assert r["message"]["text_hi"].startswith(strings.get("learn_earlier"))
    assert strings.get("q_acted") in r["message"]["text_hi"]
    assert [b["action"] for b in r["message"]["buttons"]] == ["acted_yes", "acted_no"]


def test_morning_acted_says_thanks(client, store):
    client.post("/agent/morning", json={"farm_id": "F-AGR-001", "night_date": NIGHT}, headers=H)
    base = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "morning"}
    client.post("/agent/resume", json={**base, "reply": f"frost_no|F-AGR-001|{NIGHT}"}, headers=H)
    r = client.post("/agent/resume", json={**base, "reply": f"acted_yes|F-AGR-001|{NIGHT}"}, headers=H).json()
    assert r["done"] is True and r["message"]["text_hi"] == strings.get("thanks")


@pytest.mark.parametrize("reply", ["कौन सी दवा डालूँ?", "spray kitna ml?", "Thiourea dose"])
def test_chemical_questions_get_ask_kvk(client, store, reply):
    body = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "evening", "reply": reply}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("ask_kvk")


def test_ordinary_words_are_not_chemicals(client, store):
    body = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "evening", "reply": "html aur khet theek hai"}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("thanks")


def test_stop_start_and_delete_commands(client, store):
    base = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "evening"}
    r = client.post("/agent/resume", json={**base, "reply": "बंद करो"}, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("paused") and store.get_farm("F-AGR-001")["paused"] is True
    r = client.post("/agent/resume", json={**base, "reply": "START"}, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("resumed") and store.get_farm("F-AGR-001")["paused"] is False
    store.put_run({"farm_id": "F-AGR-001", "night_date": NIGHT, "risk": "WARN"})
    store.put_feedback({"farm_id": "F-AGR-001", "night_date": NIGHT, "frost_observed": True})
    r = client.post("/agent/resume", json={**base, "reply": "mera data hatao"}, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("deleted")
    assert store.get_farm("F-AGR-001") is None and store.get_run("F-AGR-001", NIGHT) is None
    assert store.get_feedback("F-AGR-001", NIGHT) is None


def test_onboard_spray_question_gets_ask_kvk(client):
    r = client.post("/agent/onboard", json={"chat_id": 123, "reply": "कौन सा कीटनाशक डालूँ?"}, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("ask_kvk")


def test_onboard_new_chat_starts_signup(client, store):
    r = client.post("/agent/onboard", json={"chat_id": 123, "reply": "hello"}, headers=H).json()
    assert r["done"] is False and r["farm_id"].startswith("F-TG-")
    assert r["message"]["text_hi"] == strings.get("onb_welcome") + "\n" + strings.get("onb_ask_location")


def test_empty_reply_asks_to_tap_a_button(client, store):
    body = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "morning", "reply": ""}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["done"] is False and r["message"]["text_hi"] == strings.get("voice_retry")


def _demo_file(monkeypatch, tmp_path, present=True):
    from paalaguard import api
    monkeypatch.setattr(api, "DEMO_FILES", [tmp_path / "demo.json"])
    if present:
        (tmp_path / "demo.json").write_text('{"demo_date": "2026-01-11", "why": "test"}')


def test_morning_resolves_demo_date(client, store, monkeypatch, tmp_path):
    _demo_file(monkeypatch, tmp_path)
    r = client.post("/agent/morning", json={"farm_id": "F-HIS-002", "night_date": "DEMO_DATE"}, headers=H)
    assert r.status_code == 200 and r.json()["night_date"] == "2026-01-11"


def test_morning_demo_date_needs_demo_json(client, store, monkeypatch, tmp_path):
    _demo_file(monkeypatch, tmp_path, present=False)
    r = client.post("/agent/morning", json={"farm_id": "F-HIS-002", "night_date": "DEMO_DATE"}, headers=H)
    assert r.status_code == 400 and "DEMO_DATE" in r.json()["error"]


def test_morning_real_date_is_unchanged(client, store):
    r = client.post("/agent/morning", json={"farm_id": "F-HIS-002", "night_date": NIGHT}, headers=H)
    assert r.status_code == 200 and r.json()["night_date"] == NIGHT


def test_resume_resolves_demo_date(client, store, monkeypatch, tmp_path):
    _demo_file(monkeypatch, tmp_path)
    body = {"farm_id": "F-HIS-002", "night_date": "DEMO_DATE", "flow": "morning", "reply": "frost_yes|F-HIS-002|DEMO_DATE"}
    r = client.post("/agent/resume", json=body, headers=H)
    assert r.status_code == 200 and r.json()["night_date"] == "2026-01-11"


def test_resume_demo_date_needs_demo_json(client, store, monkeypatch, tmp_path):
    _demo_file(monkeypatch, tmp_path, present=False)
    body = {"farm_id": "F-HIS-002", "night_date": "DEMO_DATE", "flow": "morning", "reply": "frost_yes|F-HIS-002|DEMO_DATE"}
    r = client.post("/agent/resume", json=body, headers=H)
    assert r.status_code == 400 and "DEMO_DATE" in r.json()["error"]


def test_resume_looks_up_the_run_on_the_resolved_demo_date(client, store, monkeypatch, tmp_path):
    _demo_file(monkeypatch, tmp_path)
    # Hisar was WARN on the demo night, so "frost_yes" is not a missed warning: no "learn earlier" text.
    store.put_run({"farm_id": "F-HIS-002", "night_date": "2026-01-11", "risk": "WARN"})
    body = {"farm_id": "F-HIS-002", "night_date": "DEMO_DATE", "flow": "morning", "reply": "frost_yes|F-HIS-002|DEMO_DATE"}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["night_date"] == "2026-01-11"
    assert not r["message"]["text_hi"].startswith(strings.get("learn_earlier"))
    assert strings.get("q_acted") in r["message"]["text_hi"]


def test_evening_warning_is_held_in_quiet_hours_and_sent_later(client, store, forecast, llm,
                                                               fresh_threads_and_daytime):
    from conftest import DAYTIME
    fresh_threads_and_daytime["now"] = DAYTIME.replace(hour=22)
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": NIGHT}, headers=H).json()
    assert r["risk"] == "WARN" and r["send"] is False and r["held"] == "quiet_hours"
    assert store.get_run("F-AGR-001", NIGHT)["sent"] is False          # logged, not marked sent
    fresh_threads_and_daytime["now"] = DAYTIME.replace(hour=16, minute=30)
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": NIGHT}, headers=H).json()
    assert r["send"] is True and "held" not in r


def test_quiet_hours_boundaries():
    from datetime import datetime
    from paalaguard.quiet import IST, in_quiet_hours
    at = lambda h, m=0: datetime(2026, 12, 19, h, m, tzinfo=IST)
    assert [in_quiet_hours(at(h, m)) for h, m in [(20, 59), (21, 0), (2, 0), (6, 59), (7, 0), (16, 30)]] == \
        [False, True, True, True, False, False]
