"""Morning graph: interrupt/resume, reply parsing, Feedback, offset learning, second ask, no_reply."""
import pytest
from fastapi.testclient import TestClient

from conftest import client_error
from paalaguard import strings
from paalaguard.graphs import morning

KEY = "test-internal-key"
H = {"X-Internal-Key": KEY}
NIGHT = "2026-01-12"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("INTERNAL_KEY", KEY)
    from paalaguard import auth
    auth.internal_key.cache_clear()
    from paalaguard.api import app
    yield TestClient(app)
    auth.internal_key.cache_clear()


def ask(client, farm="F-HIS-002", night=NIGHT):
    return client.post("/agent/morning", json={"farm_id": farm, "night_date": night}, headers=H).json()


def reply(client, text, farm="F-HIS-002", night=NIGHT):
    body = {"farm_id": farm, "night_date": night, "flow": "morning", "reply": text}
    return client.post("/agent/resume", json=body, headers=H).json()


def tap(client, action, farm="F-HIS-002", night=NIGHT):
    return reply(client, f"{action}|{farm}|{night}", farm, night)


# ---------- buttons ----------
def test_full_button_flow_saves_feedback(client, store):
    store.put_run({"farm_id": "F-HIS-002", "night_date": NIGHT, "risk": "WARN", "sensitivity": 1.0})
    r = ask(client)
    assert r["send"] is True and r["asked_count"] == 1
    assert r["message"]["text_hi"] == strings.get("q_frost", name="Sunita")
    r = tap(client, "frost_yes")
    assert r["done"] is False and r["message"]["text_hi"] == strings.get("q_acted")   # WARN night: no "sorry"
    assert [b["action"] for b in r["message"]["buttons"]] == ["acted_yes", "acted_no"]
    r = tap(client, "acted_yes")
    assert r["done"] is True and r["message"]["text_hi"] == strings.get("thanks")
    fb = store.get_feedback("F-HIS-002", NIGHT)
    assert fb["frost_observed"] is True and fb["action_taken"] is True and fb["asked_count"] == 1
    assert fb["raw_reply"] == f"acted_yes|F-HIS-002|{NIGHT}" and fb["offset_change"] == 0
    assert store.get_farm("F-HIS-002")["offset"] == 0


def test_frost_on_watch_night_raises_offset_and_says_sorry_once(client, store):
    store.put_run({"farm_id": "F-AGR-001", "night_date": NIGHT, "risk": "WATCH", "sensitivity": 1.0})
    ask(client, "F-AGR-001")
    r = tap(client, "frost_yes", "F-AGR-001")
    assert r["message"]["text_hi"] == strings.get("learn_earlier") + "\n" + strings.get("q_acted")
    assert store.get_farm("F-AGR-001")["offset"] == 1
    r = tap(client, "acted_no", "F-AGR-001")
    assert r["message"]["text_hi"] == strings.get("thanks")       # the sorry is not repeated
    assert store.get_feedback("F-AGR-001", NIGHT)["offset_change"] == 1


def test_finished_thread_does_not_learn_twice(client, store):
    store.put_run({"farm_id": "F-AGR-001", "night_date": NIGHT, "risk": "NONE"})
    ask(client, "F-AGR-001")
    tap(client, "frost_yes", "F-AGR-001")
    tap(client, "acted_no", "F-AGR-001")
    r = tap(client, "frost_yes", "F-AGR-001")                        # an old button tapped again
    assert r["done"] is True and r["message"]["text_hi"] == strings.get("thanks")
    assert store.get_farm("F-AGR-001")["offset"] == 1


def test_three_warn_nights_without_frost_lower_the_offset(client, store):
    store.update_farm("F-BAT-003", {"offset": 0})                       # wheat, sensitivity 0.3
    for night in ("2026-01-10", "2026-01-11", "2026-01-12"):
        store.put_run({"farm_id": "F-BAT-003", "night_date": night, "risk": "WARN", "sensitivity": 0.3})
        ask(client, "F-BAT-003", night)
        tap(client, "frost_no", "F-BAT-003", night)
        tap(client, "acted_no", "F-BAT-003", night)
    assert store.get_farm("F-BAT-003")["offset"] == -1
    assert [store.get_feedback("F-BAT-003", n)["offset_change"] for n in ("2026-01-10", "2026-01-11", "2026-01-12")] \
        == [0, 0, -1]


def test_sensitive_crop_stays_at_zero_after_three_false_warnings(client, store):
    for night in ("2026-01-10", "2026-01-11", "2026-01-12"):
        store.put_run({"farm_id": "F-AGR-001", "night_date": night, "risk": "WARN", "sensitivity": 1.0})
        ask(client, "F-AGR-001", night)
        tap(client, "frost_no", "F-AGR-001", night)
    assert store.get_farm("F-AGR-001")["offset"] == 0


# ---------- free text ----------
def test_hinglish_text_answers_both_questions_via_bedrock(client, store, llm):
    llm.tasks["feedback"] = '{"frost_observed": true, "action_taken": true}'
    store.put_run({"farm_id": "F-HIS-002", "night_date": NIGHT, "risk": "WARN"})
    ask(client)
    r = reply(client, "haan bahut pala pada tha, raat ko sinchai kar di thi")
    assert r["done"] is True and r["message"]["text_hi"] == strings.get("thanks")
    fb = store.get_feedback("F-HIS-002", NIGHT)
    assert fb["frost_observed"] is True and fb["action_taken"] is True
    assert llm.task_calls("feedback") == ["claude-primary"]
    assert "sinchai" in llm.messages["feedback"][1][1]


def test_plain_yes_word_needs_no_bedrock(client, store, llm):
    ask(client)
    r = reply(client, "हाँ")
    assert r["message"]["text_hi"].endswith(strings.get("q_acted"))
    assert store.get_feedback("F-HIS-002", NIGHT)["frost_observed"] is True
    assert llm.task_calls("feedback") == []


def test_bedrock_failure_means_unclear_and_asks_for_buttons(client, store, llm):
    llm.tasks["feedback"] = client_error("ThrottlingException")
    ask(client)
    r = reply(client, "kal raat kuch thanda tha shayad")
    assert r["done"] is False
    assert r["message"]["text_hi"] == strings.get("use_buttons") + "\n" + strings.get("q_frost", name="Sunita")
    assert [b["action"] for b in r["message"]["buttons"]] == ["frost_yes", "frost_no"]
    assert store.get_feedback("F-HIS-002", NIGHT)["frost_observed"] is None
    assert tap(client, "frost_no")["message"]["text_hi"] == strings.get("q_acted")   # still waiting


def test_bedrock_cannot_invent_values(client, store, llm):
    llm.tasks["feedback"] = '{"frost_observed": "maybe", "action_taken": 1}'
    ask(client)
    r = reply(client, "pata nahin")
    assert r["done"] is False and store.get_feedback("F-HIS-002", NIGHT)["frost_observed"] is None


def test_known_farm_text_through_onboard_reaches_the_morning_thread(client, store, monkeypatch, llm):
    store.update_farm("F-HIS-002", {"chat_id": 555})
    night = "2026-12-18"                                              # yesterday for the fixed test clock
    ask(client, night=night)
    r = client.post("/agent/onboard", json={"chat_id": 555, "reply": "नहीं"}, headers=H).json()
    assert r["farm_id"] == "F-HIS-002" and r["night_date"] == night
    assert r["message"]["text_hi"] == strings.get("q_acted")
    assert store.get_feedback("F-HIS-002", night)["frost_observed"] is False


# ---------- second ask, no reply ----------
def test_second_ask_then_close_as_no_reply(client, store):
    store.put_run({"farm_id": "F-AGR-001", "night_date": NIGHT, "risk": "NONE"})
    assert ask(client, "F-AGR-001")["asked_count"] == 1                 # 07:30
    second = ask(client, "F-AGR-001")                                   # 10:00
    assert second["send"] is True and second["asked_count"] == 2
    assert second["message"]["text_hi"] == strings.get("q_frost", name="Ramesh")
    third = ask(client, "F-AGR-001")                                    # later: close
    assert third["send"] is False and third["closed"] == "no_reply"
    fb = store.get_feedback("F-AGR-001", NIGHT)
    assert fb["no_reply"] is True and fb["offset_change"] == 0 and fb["offset_reason"] == "no reply"
    assert store.get_farm("F-AGR-001")["offset"] == 0
    assert morning.status("F-AGR-001", NIGHT)["waiting"] is False


def test_evening_run_closes_last_nights_unanswered_question(client, store, forecast, llm):
    ask(client, "F-AGR-001", "2026-01-11")
    ask(client, "F-AGR-001", "2026-01-11")
    client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": NIGHT}, headers=H)
    assert store.get_feedback("F-AGR-001", "2026-01-11")["no_reply"] is True


def test_evening_does_not_close_a_question_asked_only_once(client, store, forecast, llm):
    ask(client, "F-AGR-001", "2026-01-11")
    client.post("/agent/evening", json={"farm_id": "F-AGR-001", "night_date": NIGHT}, headers=H)
    assert morning.status("F-AGR-001", "2026-01-11")["waiting"] is True


def test_no_second_ask_after_a_partial_answer(client, store):
    ask(client)
    tap(client, "frost_no")
    r = ask(client)
    assert r["send"] is False and r["asked_count"] == 1


def test_paused_farm_gets_no_morning_question(client, store):
    store.update_farm("F-HIS-002", {"paused": True})
    assert ask(client)["send"] is False


# ---------- quiet hours ----------
def test_morning_question_is_held_in_quiet_hours(client, store, fresh_threads_and_daytime):
    from conftest import DAYTIME
    fresh_threads_and_daytime["now"] = DAYTIME.replace(hour=6, minute=30)
    r = ask(client)
    assert r["send"] is False and r["held"] == "quiet_hours"


def test_replies_are_answered_in_quiet_hours(client, store, fresh_threads_and_daytime):
    ask(client)
    from conftest import DAYTIME
    fresh_threads_and_daytime["now"] = DAYTIME.replace(hour=23)
    r = tap(client, "frost_no")
    assert r["message"]["text_hi"] == strings.get("q_acted")


# ---------- resume after interrupt ----------
def test_resume_after_interrupt_on_a_new_graph_instance(store):
    """Same saver, new compiled graph (like a new Lambda container): the thread continues."""
    from langgraph.checkpoint.memory import InMemorySaver
    saver = InMemorySaver()
    morning.set_checkpointer(saver)
    first = morning.start("F-HIS-002", NIGHT)
    assert first["actions"] == ["frost_yes", "frost_no"]
    morning.set_checkpointer(saver)                                     # "cold start"
    assert morning.status("F-HIS-002", NIGHT) | {"values": None} == \
        {"exists": True, "waiting": True, "pending": "frost", "values": None}
    out, done = morning.resume("F-HIS-002", NIGHT, f"frost_yes|F-HIS-002|{NIGHT}")
    assert done is False and out["actions"] == ["acted_yes", "acted_no"]


def test_resume_after_interrupt_with_dynamodb_checkpointer(store, monkeypatch):
    """Real DynamoDBSaver on a moto table: the waiting thread survives a new saver and graph."""
    moto = pytest.importorskip("moto")
    import boto3
    for k, v in {"AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "y", "AWS_DEFAULT_REGION": "us-east-1",
                 "CHECKPOINTS_TABLE": "pg-LangGraphCheckpoints"}.items():
        monkeypatch.setenv(k, v)
    with moto.mock_aws():
        boto3.client("dynamodb", region_name="us-east-1").create_table(
            TableName="pg-LangGraphCheckpoints", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
        from paalaguard.graphs.evening import get_checkpointer
        morning.set_checkpointer(get_checkpointer())
        morning.start("F-AGR-001", NIGHT)
        morning.set_checkpointer(get_checkpointer())                    # new saver + new graph
        out, done = morning.resume("F-AGR-001", NIGHT, f"frost_yes|F-AGR-001|{NIGHT}")
        assert done is False and out["actions"] == ["acted_yes", "acted_no"]
        out, done = morning.resume("F-AGR-001", NIGHT, f"acted_yes|F-AGR-001|{NIGHT}")
        assert done is True and out["text_hi"] == strings.get("thanks")   # "sorry" came with q_acted
        items = boto3.client("dynamodb", region_name="us-east-1").scan(TableName="pg-LangGraphCheckpoints")["Items"]
        assert any("F-AGR-001#2026-01-12#morning" in i["PK"]["S"] for i in items)
        morning.delete_threads("F-AGR-001", [NIGHT])
        items = boto3.client("dynamodb", region_name="us-east-1").scan(TableName="pg-LangGraphCheckpoints")["Items"]
        assert not any("F-AGR-001#2026-01-12#morning" in i["PK"]["S"] for i in items)
