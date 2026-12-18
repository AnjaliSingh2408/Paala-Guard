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


def test_evening_agra_warn(client):
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": NIGHT}, headers=H).json()
    assert r["risk"] == "WARN" and r["send"] is True
    assert r["advice_ids"] == ["IRR_EVENING", "SMOKE_NW"]
    assert r["message"]["button_keys"] == ["btn_ack", "btn_more"]
    text = r["message"]["text_hi"]
    assert text.startswith(strings.get("forecast_prefix"))
    assert strings.get("warn_intro", name="Ramesh", min_temp=2) in text
    assert strings.get("adv_IRR_EVENING") in text and strings.get("adv_SMOKE_NW") in text
    assert "chat_id" not in r


def test_evening_hisar_warn_without_irrigation(client):
    r = client.post("/agent/evening", json={"farm_id": "F-HIS-002", "night_date": NIGHT}, headers=H).json()
    assert r["risk"] == "WARN"
    assert r["advice_ids"] == ["SMOKE_NW", "COVER_YOUNG"]
    assert strings.get("adv_IRR_EVENING") not in r["message"]["text_hi"]


def test_evening_bathinda_none_sends_nothing(client):
    r = client.post("/agent/evening", json={"farm_id": "F-BAT-003", "night_date": NIGHT}, headers=H).json()
    assert r["risk"] == "NONE" and r["send"] is False and r["message"] is None


def test_unknown_farm_is_404_and_bad_date_is_400(client):
    r = client.post("/agent/evening", json={"farm_id": "F-XXX-999", "night_date": NIGHT}, headers=H)
    assert r.status_code == 404 and r.json()["fallback"] is False
    r = client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": "12-01-2026"}, headers=H)
    assert r.status_code == 400 and "night_date" in r.json()["error"]


def test_morning_asks_about_frost(client):
    r = client.post("/agent/morning", json={"farm_id": "F-HIS-002", "night_date": NIGHT}, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("q_frost", name="Sunita")
    assert r["message"]["button_keys"] == ["btn_yes", "btn_no"]


def test_morning_missed_frost_says_sorry_then_asks_action(client):
    body = {"farm_id": "F-BAT-003", "night_date": NIGHT, "flow": "morning", "reply": f"frost_yes|F-BAT-003|{NIGHT}"}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["done"] is False
    assert r["message"]["text_hi"].startswith(strings.get("learn_earlier"))
    assert strings.get("q_acted") in r["message"]["text_hi"]


def test_morning_acted_says_thanks(client):
    body = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "morning", "reply": f"acted_yes|F-AGR-001|{NIGHT}"}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["done"] is True and r["message"]["text_hi"] == strings.get("thanks")


@pytest.mark.parametrize("reply", ["कौन सी दवा डालूँ?", "spray kitna ml?", "Thiourea dose"])
def test_chemical_questions_get_ask_kvk(client, reply):
    body = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "evening", "reply": reply}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("ask_kvk")


def test_ordinary_words_are_not_chemicals(client):
    body = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "evening", "reply": "html aur khet theek hai"}
    r = client.post("/agent/resume", json=body, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("thanks")


def test_stop_and_delete_commands(client):
    base = {"farm_id": "F-AGR-001", "night_date": NIGHT, "flow": "evening"}
    r = client.post("/agent/resume", json={**base, "reply": "बंद करो"}, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("paused")
    r = client.post("/agent/resume", json={**base, "reply": "mera data hatao"}, headers=H).json()
    assert r["message"]["text_hi"] == strings.get("deleted")


def test_onboard_mock(client):
    r = client.post("/agent/onboard", json={"chat_id": 123, "reply": "hello"}, headers=H).json()
    assert r["done"] is False and r["message"]["text_hi"] == strings.get("onboard_soon")
