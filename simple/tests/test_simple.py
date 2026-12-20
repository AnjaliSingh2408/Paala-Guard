"""Simple version: sign-up/login, frost check, one email per night, quiet hours. No network."""
import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SIMPLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIMPLE))
sys.path.insert(0, str(SIMPLE.parent / "agent"))

COLD = {"time": [f"2026-01-11T{h:02d}:00" for h in range(18, 24)],
        "temperature_2m": [1.0] * 6, "soil_temperature_0cm": [0.0] * 6, "cloud_cover": [5] * 6,
        "wind_speed_10m": [3] * 6, "dew_point_2m": [0.5] * 6, "source": "historical_forecast"}
MILD = {**COLD, "temperature_2m": [12.0] * 6, "soil_temperature_0cm": [10.0] * 6,
        "cloud_cover": [90] * 6, "wind_speed_10m": [15] * 6, "dew_point_2m": [4.0] * 6}
FORM = {"name": "Sita", "email": "sita@example.com", "password": "secret123", "place": "Hisar",
        "lat": "29.1492", "lon": "75.7217", "crop": "potato", "sowing_date": "2025-10-20", "irrigation": "on"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMPLE_DB", str(tmp_path / "test.db"))
    for k in ("BEDROCK_MODEL_ID", "BEDROCK_FALLBACK_MODEL_ID", "GUARDRAIL_ID", "FARMS_TABLE", "RUNS_TABLE",
              "GEMINI_API_KEY", "GEMINI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    import app
    app = importlib.reload(app)
    from paalaguard import weather
    state = {"forecast": COLD, "sent": [], "geocode": None}
    monkeypatch.setattr(weather, "fetch_night_forecast", lambda *a, **k: state["forecast"])
    monkeypatch.setattr(app.mailer, "send_email",
                        lambda to, subject, body: state["sent"].append((to, subject, body)) or "sent")
    monkeypatch.setattr(app, "geocode", lambda place: state["geocode"])
    monkeypatch.setattr(app, "in_quiet_hours", lambda: False)
    return app, state


def signed_in(app, form=FORM):
    client = TestClient(app.app)
    resp = client.post("/signup", data=form, follow_redirects=False)
    assert resp.status_code == 303, resp.text
    return client


def test_signup_then_dashboard(env):
    app, _ = env
    client = signed_in(app)
    page = client.get("/dashboard").text
    assert "Namaste, Sita" in page and "sita@example.com" in page


def test_signup_rejects_duplicate_email_and_short_password(env):
    app, _ = env
    signed_in(app)
    other = TestClient(app.app)
    assert "already exists" in other.post("/signup", data=FORM).text
    assert "at least 8" in other.post("/signup", data={**FORM, "email": "b@example.com", "password": "short"}).text


def test_signup_geocodes_place_when_no_coordinates(env):
    app, state = env
    state["geocode"] = {"lat": 27.18, "lon": 78.01, "label": "Agra"}
    client = signed_in(app, {**FORM, "lat": "", "lon": "", "place": "Agra"})
    assert "27.18" in client.get("/dashboard").text


def test_signup_unknown_place(env):
    app, _ = env
    page = TestClient(app.app).post("/signup", data={**FORM, "lat": "", "lon": "", "place": "Nowhere"}).text
    assert "could not find that address" in page


def test_login_and_wrong_password(env):
    app, _ = env
    signed_in(app)
    client = TestClient(app.app)
    assert "Wrong email or password" in client.post("/login", data={"email": FORM["email"], "password": "nope1234"}).text
    resp = client.post("/login", data={"email": "SITA@example.com", "password": FORM["password"]}, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/dashboard"


def test_dashboard_needs_login(env):
    app, _ = env
    resp = TestClient(app.app).get("/dashboard", follow_redirects=False)
    assert resp.headers["location"] == "/login"


def test_warn_night_emails_once(env):
    app, state = env
    client = signed_in(app)
    page = client.post("/check", data={"night_date": "2026-01-11"}).text
    assert "WARN" in page and "emailed to you" in page
    assert len(state["sent"]) == 1
    to, subject, body = state["sent"][0]
    assert to == "sita@example.com" and "frost warning" in subject and "risk of frost tonight" in body
    page = client.post("/check", data={"night_date": "2026-01-11"}).text   # same night again
    assert "already emailed" in page and len(state["sent"]) == 1


def test_mild_night_sends_nothing(env):
    app, state = env
    state["forecast"] = MILD
    page = signed_in(app).post("/check", data={"night_date": "2026-01-11"}).text
    assert "NONE" in page and "No email needed" in page and state["sent"] == []


def test_weather_failure_sends_fallback_text(env):
    app, state = env
    state["forecast"] = None
    page = signed_in(app).post("/check", data={"night_date": "2026-01-11"}).text
    assert "WATCH" in page and len(state["sent"]) == 1 and "unavailable" in state["sent"][0][1]


def test_wheat_never_warns(env):
    app, state = env
    page = signed_in(app, {**FORM, "crop": "wheat"}).post("/check", data={"night_date": "2026-01-11"}).text
    assert "NONE" in page and state["sent"] == []


def test_paused_farmer_skipped_by_schedule(env):
    app, state = env
    client = signed_in(app)
    client.post("/pause", data={"paused": "1"})
    assert app.check_everyone("2026-01-11") == [] and state["sent"] == []


def test_quiet_hours_hold_schedule_but_not_farmer(env, monkeypatch):
    app, state = env
    client = signed_in(app)
    monkeypatch.setattr(app, "in_quiet_hours", lambda: True)
    [(_, r)] = app.check_everyone("2026-01-11")
    assert r["held"] and state["sent"] == []
    assert "emailed to you" in client.post("/check", data={"night_date": "2026-01-11"}).text
    assert len(state["sent"]) == 1


def test_password_is_hashed(env):
    app, _ = env
    signed_in(app)
    stored = app.db.farmer_by_email("sita@example.com")["pw_hash"]
    assert "secret123" not in stored and app.db.check_password("secret123", stored)


def test_failed_email_is_retried(env, monkeypatch):
    app, state = env
    client = signed_in(app)
    monkeypatch.setattr(app.mailer, "send_email", lambda *a: "failed: SMTPAuthenticationError")
    assert "try again" in client.post("/check", data={"night_date": "2026-01-11"}).text
    monkeypatch.setattr(app.mailer, "send_email", lambda to, s, b: state["sent"].append(s) or "sent")
    assert "emailed to you" in client.post("/check", data={"night_date": "2026-01-11"}).text
    assert len(state["sent"]) == 1


def test_geocode_accepts_coordinates_without_network(env):
    app, _ = env
    import importlib
    real = importlib.reload(importlib.import_module("app"))
    assert real.geocode(" 27.1767, 78.0081 ")["lat"] == 27.1767
    assert real.geocode("29.15 75.72")["lon"] == 75.72


def test_geocode_tries_shorter_address(env, monkeypatch):
    app, _ = env
    import importlib
    real = importlib.reload(importlib.import_module("app"))
    asked = []
    monkeypatch.setattr(real.time, "sleep", lambda s: None)
    monkeypatch.setattr(real, "_nominatim", lambda q: asked.append(q) or (
        {"lat": 29.1, "lon": 75.7, "label": q} if q.startswith("Hisar") else None))
    hit = real.geocode("Plot 12, Green Farm, Hisar, Haryana 125001")
    assert hit["label"].startswith("Hisar") and asked[0].startswith("Plot 12")


def test_geocode_endpoint_and_dashboard_map(env):
    app, state = env
    state["geocode"] = {"lat": 27.18, "lon": 78.01, "label": "Agra, Uttar Pradesh"}
    client = TestClient(app.app)
    assert client.get("/geocode", params={"q": "Agra"}).json()["label"] == "Agra, Uttar Pradesh"
    state["geocode"] = None
    assert client.get("/geocode", params={"q": "Nowhere"}).status_code == 404
    page = signed_in(app).get("/dashboard").text
    assert 'id="farmmap"' in page and "drawMap('farmmap', 29.1492, 75.7217" in page


def test_current_location_is_commented_out(env):
    app, _ = env
    page = TestClient(app.app).get("/signup").text
    assert "Show on map" in page
    live = page.replace(page[page.index("<!-- CURRENT LOCATION"):page.index("-->") + 3], "")
    assert "Use my current location" not in live


# ---------------- languages, summary, read aloud ----------------
def test_each_language_signup_and_dashboard(env):
    app, _ = env
    import i18n
    for i, lang in enumerate(i18n.LANGS):
        client = signed_in(app, {**FORM, "email": f"u{i}@example.com", "language": lang})
        page = client.get("/dashboard").text
        assert f'<html lang="{lang}">' in page
        assert i18n.t(lang, "ui_hello", name="Sita") in page
        assert i18n.t(lang, "ui_check_btn") in page and i18n.t(lang, "crop_potato") in page


def test_signup_page_follows_lang_param(env):
    app, _ = env
    import i18n
    page = TestClient(app.app).get("/signup", params={"lang": "ta"}).text
    assert i18n.t("ta", "ui_signup_title") in page and 'value="ta" selected' in page


def test_tamil_farmer_gets_tamil_email_and_summary(env):
    app, state = env
    import i18n
    client = signed_in(app, {**FORM, "language": "ta"})
    page = client.post("/check", data={"night_date": "2026-01-11"}).text
    _, subject, body = state["sent"][0]
    assert subject == i18n.t("ta", "email_subject_warn", date="2026-01-11")
    assert i18n.t("ta", "warn_intro", name="Sita", min_temp=1) in body
    assert i18n.t("ta", "adv_IRR_EVENING") in body and "पाला" not in body
    assert i18n.t("ta", "ui_summary") in page and i18n.t("ta", "sum_warn", name="Sita", min_temp=1) in page
    assert 'data-lang="ta-IN"' in page and i18n.t("ta", "risk_WARN") in page


def test_hindi_farmer_gets_the_agents_checked_message(env):
    app, state = env
    client = signed_in(app, {**FORM, "language": "hi"})
    client.post("/check", data={"night_date": "2026-01-11"})
    _, subject, body = state["sent"][0]
    assert "पाला" in subject and "Sita जी, आज रात पाला पड़ने का खतरा है" in body


def test_ai_summary_used_when_bedrock_set(env, monkeypatch):
    app, _ = env
    monkeypatch.setenv("BEDROCK_MODEL_ID", "test-model")
    asked = []
    monkeypatch.setattr(app.summary, "converse", lambda m, system, user: asked.append((m, system, user)) or
                        '{"summary": "Sita, ਅੱਜ ਰਾਤ ਪਾਲਾ ਪੈ ਸਕਦਾ ਹੈ। ਸ਼ਾਮ ਨੂੰ ਹਲਕਾ ਪਾਣੀ ਲਾਓ।"}')
    page = signed_in(app, {**FORM, "language": "pa"}).post("/check", data={"night_date": "2026-01-11"}).text
    assert "AI ਸਾਰ" in page and "ਅੱਜ ਰਾਤ ਪਾਲਾ ਪੈ ਸਕਦਾ ਹੈ" in page
    model, system, user = asked[0]
    assert model == "test-model" and "Punjabi" in system and '"risk_tonight": "WARN"' in user


def test_ai_summary_with_chemical_or_dose_falls_back(env, monkeypatch):
    app, _ = env
    import i18n
    monkeypatch.setenv("BEDROCK_MODEL_ID", "test-model")
    for bad in ('{"summary": "Spray pesticide tonight."}', '{"summary": "আজ রাতে কীটনাশক দিন।"}',
                '{"summary": "Mix 20 ml per tank."}', "not json"):
        monkeypatch.setattr(app.summary, "converse", lambda m, s, u, b=bad: b)
        r = app.summary.summary("bn", "WARN", "Sita", 1, True, None, [])
        assert r == {"text": i18n.t("bn", "sum_warn", name="Sita", min_temp=1), "ai": False, "source": None}


def test_summary_without_weather(env):
    app, state = env
    import i18n
    state["forecast"] = None
    page = signed_in(app, {**FORM, "language": "gu"}).post("/check", data={"night_date": "2026-01-11"}).text
    assert i18n.t("gu", "sum_noweather") in page and i18n.t("gu", "fallback_weather") in page


def test_change_language_on_dashboard(env):
    app, _ = env
    import i18n
    client = signed_in(app)
    client.post("/language", data={"language": "bn"})
    assert i18n.t("bn", "ui_hello", name="Sita") in client.get("/dashboard").text


def test_reasons_translated(env):
    import i18n
    assert i18n.reason("hi", "min 1C") == "न्यूनतम 1°C" and i18n.reason("ta", "calm wind") == "அமைதியான காற்று"


def test_old_database_gets_language_column(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE farmers (farm_id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL, "
                "name TEXT NOT NULL, place TEXT, lat REAL NOT NULL, lon REAL NOT NULL, crop TEXT NOT NULL, "
                "sowing_date TEXT NOT NULL, irrigation INTEGER NOT NULL DEFAULT 0, livestock INTEGER NOT NULL DEFAULT 0, "
                "paused INTEGER NOT NULL DEFAULT 0, created_at TEXT)")
    con.commit(); con.close()
    monkeypatch.setenv("SIMPLE_DB", str(path))
    import db
    db.init()
    with db.opened() as c:
        assert "language" in {r["name"] for r in c.execute("PRAGMA table_info(farmers)")}


def test_every_language_file_has_every_key():
    import i18n
    keys = set(i18n.table("en"))
    for lang in i18n.LANGS:
        table = i18n.table(lang)
        assert keys <= set(table), (lang, keys - set(table))
        for k in keys:
            if isinstance(table[k], str):
                assert i18n.placeholders(table[k]) == i18n.placeholders(i18n.table("en")[k]), (lang, k)


# ---------------- outlook, weather card, listen to warning, edit farm, test email ----------------
def week_hourly(cold_nights):
    """Hourly data for 8 days from 2026-01-10; nights in cold_nights get frost weather."""
    from datetime import date, timedelta
    out = {"time": [], "temperature_2m": [], "soil_temperature_0cm": [], "cloud_cover": [], "wind_speed_10m": [],
           "dew_point_2m": []}
    for d in range(8):
        day = date(2026, 1, 10) + timedelta(days=d)
        for h in range(24):
            cold = (h >= 18 and day.isoformat() in cold_nights) or (
                h <= 8 and (day - timedelta(days=1)).isoformat() in cold_nights)
            out["time"].append(f"{day}T{h:02d}:00")
            out["temperature_2m"].append(1.0 if cold else 12.0)
            out["soil_temperature_0cm"].append(0.0 if cold else 10.0)
            out["cloud_cover"].append(5 if cold else 90)
            out["wind_speed_10m"].append(3 if cold else 15)
            out["dew_point_2m"].append(0.5 if cold else 4.0)
    return out


def test_outlook_scores_seven_nights_and_sends_nothing(env, monkeypatch):
    app, state = env
    from datetime import date
    import outlook
    outlook._cache.clear()
    monkeypatch.setattr(outlook, "fetch_week", lambda lat, lon, start: week_hourly({"2026-01-11", "2026-01-14"}))
    rows = outlook.nights({"lat": 29.1, "lon": 75.7, "crop": "potato", "sowing_date": "2025-10-20"}, date(2026, 1, 10))
    assert [r["night_date"] for r in rows][:2] == ["2026-01-10", "2026-01-11"] and len(rows) == 7
    assert {r["night_date"]: r["risk"] for r in rows}["2026-01-11"] == "WARN"
    assert {r["night_date"]: r["risk"] for r in rows}["2026-01-12"] == "NONE"
    assert state["sent"] == [] and app.db.runs_for("x") == []


def test_outlook_endpoint_translated_and_needs_login(env, monkeypatch):
    app, _ = env
    import outlook
    assert TestClient(app.app).get("/outlook").status_code == 401
    monkeypatch.setattr(outlook, "nights", lambda farm, start: [
        {"night_date": "2026-01-11", "risk": "WARN", "score": 10.0, "min_temp_c": 1.0}])
    client = signed_in(app, {**FORM, "language": "gu"})
    data = client.get("/outlook").json()
    assert data["nights"][0]["label"] == "ઠારની ચેતવણી"
    monkeypatch.setattr(outlook, "nights", lambda farm, start: None)
    assert client.get("/outlook").status_code == 502
    assert 'id="outlook"' in client.get("/dashboard").text


def test_weather_card_and_listen_to_warning(env):
    app, _ = env
    import i18n
    page = signed_in(app, {**FORM, "language": "hi"}).post("/check", data={"night_date": "2026-01-11"}).text
    assert i18n.t("hi", "wx_title") in page and "1.0 °C" in page and ("5 %" in page or "5.0 %" in page) and "km/h" in page
    assert i18n.t("hi", "ui_listen_warning") in page and page.count('onclick="speak(this)"') == 2
    assert page.count('id="novoice"') == 1


def test_edit_farm(env):
    app, state = env
    import i18n
    client = signed_in(app)
    assert 'value="Sita"' in client.get("/farm/edit").text
    resp = client.post("/farm/edit", data={"name": "Sita Devi", "place": "Agra", "lat": "27.18", "lon": "78.01",
                                           "crop": "mustard", "sowing_date": "2025-11-01", "livestock": "on"},
                       follow_redirects=False)
    assert resp.headers["location"] == "/dashboard?notice=saved"
    page = client.get(resp.headers["location"]).text
    assert i18n.t("en", "ui_saved") in page and "Sita Devi" in page and "Mustard" in page and "27.18" in page
    f = app.db.farmer_by_email("sita@example.com")
    assert f["irrigation"] == 0 and f["livestock"] == 1
    assert "could not find that address" in client.post(
        "/farm/edit", data={"name": "S", "place": "Nowhere", "crop": "potato", "sowing_date": "2025-11-01"}).text


def test_test_email(env, monkeypatch):
    app, state = env
    client = signed_in(app, {**FORM, "language": "ta"})
    resp = client.post("/test-email", follow_redirects=False)
    assert resp.headers["location"] == "/dashboard?notice=test_sent"
    assert "sita@example.com" in client.get(resp.headers["location"]).text
    to, subject, body = state["sent"][0]
    assert subject == "பாலா கார்டு: சோதனை மின்னஞ்சல்" and "Sita" in body
    monkeypatch.setattr(app.mailer, "send_email", lambda *a: "not sent: email not configured")
    resp = client.post("/test-email", follow_redirects=False)
    assert "email not configured" in client.get(resp.headers["location"]).text


def test_converse_call_shape(env, monkeypatch):
    """The boto3 call: region from AWS_REGION, system prompt, one user message."""
    app, _ = env
    seen = {}

    class Client:
        def converse(self, **kw):
            seen.update(kw)
            return {"output": {"message": {"content": [{"text": '{"summary": "ok"}'}]}}}

    monkeypatch.setenv("AWS_REGION", "ap-southeast-2")
    monkeypatch.setattr(app.summary.boto3, "client",
                        lambda name, region_name, config: seen.update(name=name, region=region_name) or Client())
    assert app.summary.converse("apac.amazon.nova-micro-v1:0", "sys", "facts") == '{"summary": "ok"}'
    assert seen["name"] == "bedrock-runtime" and seen["region"] == "ap-southeast-2"
    assert seen["modelId"] == "apac.amazon.nova-micro-v1:0" and seen["system"] == [{"text": "sys"}]
    assert seen["messages"] == [{"role": "user", "content": [{"text": "facts"}]}]


def test_bedrock_error_shows_fixed_summary(env, monkeypatch):
    app, _ = env
    from botocore.exceptions import ClientError
    monkeypatch.setenv("BEDROCK_MODEL_ID", "apac.amazon.nova-micro-v1:0")

    def denied(*a):
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no access"}}, "Converse")
    monkeypatch.setattr(app.summary, "converse", denied)
    assert app.summary.summary("en", "NONE", "Sita", 9, True, None, [])["ai"] is False


def test_gmail_smtp(env, monkeypatch):
    """mailer.py: Gmail SMTP over SSL (465), app password without spaces, UTF-8 body."""
    import importlib, smtplib
    import mailer
    mailer = importlib.reload(mailer)
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout): calls.append(("connect", host, port))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, user, pw): calls.append(("login", user, pw))
        def send_message(self, msg): calls.append(("send", msg["From"], msg["To"], msg.get_content().strip()))

    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.delenv("GMAIL_ADDRESS", raising=False)
    assert mailer.send_email("a@example.com", "s", "b") == "not sent: email not configured"
    monkeypatch.setenv("GMAIL_ADDRESS", "team@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    assert mailer.send_email("a@example.com", "Frost", "பனி") == "sent"
    assert calls == [("connect", "smtp.gmail.com", 465), ("login", "team@gmail.com", "abcdefghijklmnop"),
                     ("send", "Paala Guard <team@gmail.com>", "a@example.com", "பனி")]


def test_gmail_login_refused_is_reported(env, monkeypatch):
    import importlib, smtplib
    import mailer
    mailer = importlib.reload(mailer)

    class Refused:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, user, pw):
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted.")

    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", Refused)
    monkeypatch.setenv("GMAIL_ADDRESS", "team@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "wrong")
    assert mailer.send_email("a@example.com", "s", "b") == \
        "failed: SMTPAuthenticationError 535 5.7.8 Username and Password not accepted."


# ---------------- AI fallback: Bedrock -> Gemini -> fixed summary ----------------
def test_gemini_used_when_bedrock_fails_and_name_never_sent(env, monkeypatch):
    app, _ = env
    from botocore.exceptions import ClientError
    monkeypatch.setenv("BEDROCK_MODEL_ID", "apac.amazon.nova-micro-v1:0")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    sent = []

    def denied(*a):
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "Converse")

    def fake_gemini(model, system, user):
        sent.append((model, system, user))
        return '{"summary": "FARMER, இன்றிரவு உறைபனி வரலாம். மாலை 6 மணிக்கு முன் நீர் பாய்ச்சவும்."}'

    monkeypatch.setattr(app.summary, "converse", denied)
    monkeypatch.setattr(app.summary, "gemini", fake_gemini)
    page = signed_in(app, {**FORM, "language": "ta"}).post("/check", data={"night_date": "2026-01-11"}).text
    assert "Sita, இன்றிரவு உறைபனி வரலாம்" in page and "AI சுருக்கம் · Gemini" in page
    model, system, user = sent[0]
    assert model == "gemini-3.5-flash-lite" and "Tamil" in system
    assert "Sita" not in user and "sita@example.com" not in user and "FARMER" in system


def test_unsafe_gemini_answer_falls_back_to_fixed(env, monkeypatch):
    app, _ = env
    monkeypatch.delenv("BEDROCK_MODEL_ID", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(app.summary, "gemini", lambda m, s, u: '{"summary": "FARMER, spray fungicide now."}')
    r = app.summary.summary("en", "WARN", "Sita", 1, True, None, [])
    assert r["ai"] is False and r["source"] is None and r["text"].startswith("Sita, frost is likely")


def test_gemini_request_shape(env, monkeypatch):
    app, _ = env
    seen = {}

    class Resp:
        status_code = 200
        def json(self): return {"candidates": [{"content": {"parts": [{"text": '{"summary": "ok"}'}]}}]}

    def fake_post(url, headers, json, timeout):
        seen.update(url=url, headers=headers, body=json)
        return Resp()

    monkeypatch.setenv("GEMINI_API_KEY", " key123 ")
    monkeypatch.setattr(app.summary.requests, "post", fake_post)
    assert app.summary.gemini("gemini-3.5-flash-lite", "sys", "facts") == '{"summary": "ok"}'
    assert seen["url"].endswith("/models/gemini-3.5-flash-lite:generateContent")
    assert seen["headers"]["x-goog-api-key"] == "key123" and "key123" not in seen["url"]
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "sys"
    assert seen["body"]["contents"][0]["parts"][0]["text"] == "facts"


def test_provider_order(env, monkeypatch):
    app, _ = env
    monkeypatch.setenv("BEDROCK_MODEL_ID", "m1")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert [p[0] for p in app.summary.providers()] == ["Bedrock", "Gemini"]
    monkeypatch.delenv("BEDROCK_MODEL_ID")
    assert [p[0] for p in app.summary.providers()] == ["Gemini"]


# ---------------- the agent's AI steps: Bedrock -> Gemini fallback, and the decision panel ----------------
WATCH_NIGHT = {**COLD, "temperature_2m": [3.0] * 6, "soil_temperature_0cm": [5.0] * 6, "cloud_cover": [5] * 6,
               "wind_speed_10m": [15] * 6, "dew_point_2m": [-2.0] * 6}      # rules: 2 + 2 = 4 -> WATCH


def bedrock_denied(app, monkeypatch):
    from botocore.exceptions import ClientError

    def deny(*a, **k):
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "Converse")

    class Denied:
        def invoke(self, messages): deny()

    monkeypatch.setenv("BEDROCK_MODEL_ID", "apac.amazon.nova-micro-v1:0")
    monkeypatch.setattr(app.agent_ai, "_original_make_llm", lambda m, t: Denied())
    monkeypatch.setattr(app.summary, "converse", deny)


def fake_gemini(sent, assess='{"risk": "WARN", "reasoning": "Clear calm night near freezing; potato is sensitive."}',
                advice='{"advice_ids": ["SMOKE_NW", "IRR_EVENING"]}'):
    def call(model, system, user):
        sent.append((system[:12], user))
        if system.startswith("TASK=assess"):
            return assess
        if system.startswith("TASK=advice"):
            return advice
        return '{"summary": "FARMER, frost may come tonight. Make light smoke and irrigate before 6 PM."}'
    return call


def test_agent_uses_gemini_when_bedrock_denied_and_panel_shows_it(env, monkeypatch):
    app, state = env
    state["forecast"] = WATCH_NIGHT
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    app.agent_ai.install()
    bedrock_denied(app, monkeypatch)
    sent = []
    monkeypatch.setattr(app.summary, "gemini", fake_gemini(sent))
    page = signed_in(app).post("/check", data={"night_date": "2026-01-11"}).text
    assert "How the agent decided" in page
    assert "AI review (Gemini): raised the risk from Watch to Frost warning" in page
    assert "Clear calm night near freezing" in page
    assert "Advice chosen by AI (Gemini) from the safe list:" in page and page.index("north and west") < page.index("6 PM this evening")
    assert "Summary written by AI (Gemini)" in page and "Decision: warn tonight" in page
    assert len(state["sent"]) == 1                                   # the raised risk sends the warning
    assert all("Sita" not in u and "sita@example.com" not in u for _, u in sent)


def test_ai_cannot_lower_risk_or_invent_advice(env, monkeypatch):
    app, state = env
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    app.agent_ai.install()
    monkeypatch.delenv("BEDROCK_MODEL_ID", raising=False)
    monkeypatch.setattr(app.summary, "gemini", fake_gemini(
        [], assess='{"risk": "NONE", "reasoning": "looks fine"}', advice='{"advice_ids": ["SPRAY_X", "IRR_EVENING"]}'))
    page = signed_in(app).post("/check", data={"night_date": "2026-01-11"}).text   # COLD night: rules say WARN
    assert "AI review (Gemini): agreed with Frost warning" in page       # NONE was ignored: AI may only raise
    assert "SPRAY_X" not in page and "Lightly irrigate the field before 6 PM" in page


def test_panel_without_any_ai_shows_rules(env):
    app, _ = env
    page = signed_in(app).post("/check", data={"night_date": "2026-01-11"}).text
    assert "AI review: not available, so the rules decided" in page
    assert "Advice: first step from the safe list (AI not available):" in page
    assert "Summary: fixed text (AI not available)" in page and "Rules: 10 points × 1.0 = score 10.0" in page


def test_panel_in_farmer_language(env):
    app, _ = env
    import i18n
    page = signed_in(app, {**FORM, "language": "gu"}).post("/check", data={"night_date": "2026-01-11"}).text
    assert i18n.t("gu", "tr_title") in page and i18n.t("gu", "tr_ai_off") in page


def test_trace_records_bedrock_then_gemini(env, monkeypatch):
    app, state = env
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    app.agent_ai.install()
    bedrock_denied(app, monkeypatch)
    monkeypatch.setattr(app.summary, "gemini", fake_gemini([]))
    farmer = app.db.farmer_by_email(signed_in(app) and "sita@example.com")
    app.check_farm(farmer, "2026-01-11", "farmer")                   # same thread: the record is readable
    tasks = [f'{c["task"]}:{c["provider"]}:{c["ok"]}' for c in app.agent_ai.calls()]
    assert tasks[:2] == ["assess:Bedrock:False", "assess:Gemini:True"] and "advice:Gemini:True" in tasks
