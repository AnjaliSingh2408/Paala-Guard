import time

from conftest import COLD, MILD_WATCH, WARM, client_error

from paalaguard import strings
from paalaguard.graphs import evening
from paalaguard.store import AlreadySent

NIGHT = "2026-01-12"


def run(farm="F-AGR-001", night=NIGHT):
    return evening.run_evening(farm, night)


# ---------- rules + LLM ----------
def test_cold_night_on_potato_is_warn_and_logged(store, forecast, llm):
    st = run()
    assert st["rule_risk"] == "WARN" and st["risk"] == "WARN"
    assert st["llm_reasoning"] == "Clear, calm and cold."
    row = store.get_run("F-AGR-001", NIGHT)
    assert row["risk"] == "WARN" and row["rule_points"] == 10 and row["forecast_summary"]["min_temp_c"] == 1.5
    assert row["morning_followup"] is True
    assert row["crop_stage"] == "flowering" and row["sensitivity"] == 1.0 and row["offset"] == 0


def test_llm_cannot_lower_risk(store, forecast, llm):
    llm.script["claude-primary"] = '{"risk": "NONE", "reasoning": "looks fine"}'
    assert run()["risk"] == "WARN"


def test_llm_can_raise_risk(store, forecast, llm):
    forecast(MILD_WATCH)
    llm.script["claude-primary"] = '{"risk": "WARN", "reasoning": "Flowering stage, raise."}'
    st = run()
    assert st["rule_risk"] == "WATCH" and st["risk"] == "WARN"


def test_wheat_same_cold_night_is_none_and_not_marked_for_morning(store, forecast, llm):
    llm.script["claude-primary"] = '{"risk": "NONE", "reasoning": "Wheat is hardy."}'
    st = run("F-BAT-003")
    assert st["risk"] == "NONE" and st["send"] is False
    assert store.get_run("F-BAT-003", NIGHT)["morning_followup"] is False


def test_watch_is_marked_for_morning(store, forecast, llm):
    forecast(MILD_WATCH)
    llm.script["claude-primary"] = '{"risk": "WATCH", "reasoning": "ok"}'
    st = run()
    assert st["risk"] == "WATCH" and st["send"] is False
    assert store.get_run("F-AGR-001", NIGHT)["morning_followup"] is True


def test_validation_error_retries_once_with_nova(store, forecast, llm):
    llm.script["claude-primary"] = client_error("ValidationException")
    st = run()
    assert llm.task_calls() == ["claude-primary", "nova-fallback"]
    assert st["llm_reasoning"] == "Nova says WARN."


def test_access_denied_retries_once_with_nova(store, forecast, llm):
    llm.script["claude-primary"] = client_error("AccessDeniedException")
    run()
    assert llm.task_calls() == ["claude-primary", "nova-fallback"]


def test_other_errors_keep_rule_risk_without_fallback(store, forecast, llm):
    forecast(MILD_WATCH)
    llm.script["claude-primary"] = client_error("ThrottlingException")
    st = run()
    assert llm.task_calls() == ["claude-primary"]
    assert st["risk"] == "WATCH" and st["llm_reasoning"] == evening.RULES_ONLY


def test_both_models_failing_keeps_rule_risk(store, forecast, llm):
    llm.script["claude-primary"] = client_error("ValidationException")
    llm.script["nova-fallback"] = client_error("AccessDeniedException")
    st = run()
    assert st["risk"] == "WARN" and st["llm_reasoning"] == evening.RULES_ONLY


def test_invalid_llm_json_keeps_rule_risk(store, forecast, llm):
    forecast(WARM)
    llm.script["claude-primary"] = "I think it will be cold!"
    st = run()
    assert st["risk"] == "NONE" and st["llm_reasoning"] == evening.RULES_ONLY


def test_llm_json_inside_text_and_wrong_risk_value():
    assert evening.parse_llm_json('Sure: {"risk": "WATCH", "reasoning": "x"} done') == ("WATCH", "x")
    for bad in ('{"risk": "HIGH", "reasoning": "x"}', '{"risk": "WARN"}', '{"risk": "WARN", "reasoning": ""}'):
        try:
            evening.parse_llm_json(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_llm_input_has_farm_facts_and_last_3_runs(store, forecast, llm):
    for d in ("2026-01-08", "2026-01-09", "2026-01-10", "2026-01-11"):
        store.put_run({"farm_id": "F-AGR-001", "night_date": d, "risk": "WATCH", "sent": False})
    run()
    import json
    payload = json.loads(llm.last_messages[1][1])
    assert payload["crop"] == "potato" and payload["irrigation"] is True and payload["farm_offset"] == 0
    assert [r["night_date"] for r in payload["last_3_runs"]] == ["2026-01-11", "2026-01-10", "2026-01-09"]


def test_bedrock_timeout_is_at_most_8s(store, forecast, llm):
    run()
    assert all(t <= 8 for _, t, _ in llm.calls)


def test_no_llm_call_when_time_budget_is_used_up(store, forecast, llm, monkeypatch):
    real = time.monotonic
    monkeypatch.setattr(evening.time, "monotonic", lambda: real() + 18)  # 18 s already "spent"
    state = evening.GRAPH.invoke({"farm_id": "F-AGR-001", "night_date": NIGHT, "started_at": real()})
    assert llm.calls == [] and state["llm_reasoning"] == evening.RULES_ONLY


# ---------- fail safe ----------
def test_weather_failure_is_rules_only_with_fallback_text(store, forecast, llm):
    forecast(None)
    st = run()
    assert llm.calls == []
    assert st["rule_reasons"] == ["weather unavailable"] and st["risk"] == "WATCH"
    assert st["message_hi"] == strings.get("fallback_weather") and st["send"] is True
    assert store.get_run("F-AGR-001", NIGHT)["sent"] is True


# ---------- sending ----------
def test_warn_with_message_sets_sent_and_sent_at(store, forecast, llm):
    st = run()
    row = store.get_run("F-AGR-001", NIGHT)
    assert st["send"] is True and row["sent"] is True and row["sent_at"].endswith("+05:30")


def test_only_one_warning_per_farm_per_night(store, forecast, llm):
    assert run()["send"] is True
    calls_before = len(llm.calls)
    second = run()
    assert second["send"] is False and second["risk"] == "WARN"
    assert len(llm.calls) == calls_before          # second call stops at load_farm
    assert store.get_run("F-AGR-001", NIGHT)["sent"] is True


def test_concurrent_send_is_blocked_by_conditional_write(store, forecast, llm, monkeypatch):
    def put_run(item, only_if_not_sent=False):
        raise AlreadySent()
    monkeypatch.setattr(store, "put_run", put_run)
    assert run()["send"] is False


def test_paused_farm_is_not_sent(store, forecast, llm):
    store.farms["F-AGR-001"] = {**store.farms["F-AGR-001"], "paused": True}
    st = run()
    assert st["risk"] == "WARN" and st["send"] is False


def test_unknown_farm_raises(store, forecast, llm):
    try:
        run("F-XXX-999")
    except evening.FarmNotFound:
        return
    raise AssertionError("expected FarmNotFound")


# ---------- checkpointing ----------
def test_runs_are_checkpointed_per_farm_and_night(store, forecast, llm, monkeypatch):
    from langgraph.checkpoint.memory import InMemorySaver
    saver = InMemorySaver()
    monkeypatch.setattr(evening, "GRAPH", evening.build_graph(saver))
    first = run()
    assert first["send"] is True
    cfg = {"configurable": {"thread_id": "F-AGR-001#2026-01-12#evening"}}
    saved = saver.get_tuple(cfg)
    assert saved and saved.checkpoint["channel_values"]["risk"] == "WARN"
    # Same thread again: earlier fields must not leak into the new run
    second = run()
    assert second["send"] is False and second["already_sent"] is True
    assert saver.get_tuple(cfg).checkpoint["channel_values"]["compose_attempts"] == 0


def test_thread_id_format():
    assert evening.thread_id("F-AGR-001", "2026-01-12") == "F-AGR-001#2026-01-12#evening"
    assert evening.thread_id("F-AGR-001", "2026-01-12", "morning") == "F-AGR-001#2026-01-12#morning"


def test_checkpointer_is_dynamodb_when_table_is_set(monkeypatch):
    monkeypatch.setenv("CHECKPOINTS_TABLE", "pg-checkpoints")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "x")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "y")
    saver = evening.get_checkpointer()
    assert type(saver).__name__ == "DynamoDBSaver" and saver.table_name == "pg-checkpoints"
    monkeypatch.delenv("CHECKPOINTS_TABLE")
    assert evening.get_checkpointer() is None
