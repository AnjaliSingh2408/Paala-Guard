"""WARN branch: select_advice -> compose_message -> guard_check (Bedrock and Guardrails mocked)."""
import pytest
from conftest import client_error

from paalaguard import guard, strings
from paalaguard.graphs import evening

NIGHT = "2026-01-12"


def run(farm="F-AGR-001"):
    return evening.run_evening(farm, NIGHT)


class FakeGuardrail:
    def __init__(self, actions):
        self.actions, self.calls = list(actions), []

    def factory(self, timeout_s):
        fake = self

        class _Client:
            def apply_guardrail(self, **kw):
                fake.calls.append(kw)
                action = fake.actions.pop(0) if fake.actions else "NONE"
                if isinstance(action, Exception):
                    raise action
                return {"action": action}
        return _Client()


@pytest.fixture()
def guardrail(monkeypatch):
    monkeypatch.setenv("GUARDRAIL_ID", "gr-test")
    monkeypatch.setenv("GUARDRAIL_VERSION", "1")
    fake = FakeGuardrail([])
    monkeypatch.setattr(guard, "make_guardrail_client", fake.factory)
    return fake


def ids(farm_id, store):
    return store.get_run(farm_id, NIGHT)["advice_ids"]


# ---------- select_advice ----------
def test_llm_choice_is_kept_when_allowed(store, forecast, llm):
    llm.tasks["advice"] = '{"advice_ids": ["SMOKE_NW", "IRR_EVENING"]}'
    run()
    assert ids("F-AGR-001", store) == ["SMOKE_NW", "IRR_EVENING"]


def test_irr_evening_removed_when_farm_has_no_irrigation(store, forecast, llm):
    store.farms["F-AGR-001"] = {**store.farms["F-AGR-001"], "irrigation": False}
    llm.tasks["advice"] = '{"advice_ids": ["IRR_EVENING", "COVER_YOUNG"]}'
    run()
    assert ids("F-AGR-001", store) == ["COVER_YOUNG"]
    assert strings.get("adv_IRR_EVENING") not in store.get_run("F-AGR-001", NIGHT)["message_hi"]


def test_sunita_never_gets_irrigation_even_if_llm_insists(store, forecast, llm):
    llm.tasks["advice"] = '{"advice_ids": ["IRR_EVENING"]}'
    run("F-HIS-002")
    got = ids("F-HIS-002", store)
    assert "IRR_EVENING" not in got and len(got) == 1          # falls back to the first allowed item


def test_invented_and_fixed_reply_ids_are_dropped_max_two(store, forecast, llm):
    llm.tasks["advice"] = '{"advice_ids": ["SPRAY_UREA", "ASK_KVK", "COVER_YOUNG", "COVER_YOUNG", "SMOKE_NW", "IRR_EVENING"]}'
    run()
    assert ids("F-AGR-001", store) == ["COVER_YOUNG", "SMOKE_NW"]


def test_llm_failure_uses_first_allowed_item(store, forecast, llm):
    llm.tasks["advice"] = client_error("ThrottlingException")
    run()
    assert ids("F-AGR-001", store) == ["IRR_EVENING"]


# ---------- compose_message ----------
def test_plain_template_is_built_only_from_strings(store, forecast, llm):
    llm.tasks["advice"] = '{"advice_ids": ["IRR_EVENING", "SMOKE_NW"]}'
    st = run()
    expected = "\n".join([
        strings.get("forecast_prefix") + " " + strings.get("warn_intro", name="Ramesh", min_temp=2),
        strings.get("adv_IRR_EVENING"), strings.get("adv_SMOKE_NW")])
    assert st["message_hi"] == expected and st["send"] is True
    row = store.get_run("F-AGR-001", NIGHT)
    assert row["message_hi"] == expected
    assert row["message_key_list"] == ["forecast_prefix", "warn_intro", "adv_IRR_EVENING", "adv_SMOKE_NW"]
    assert llm.task_calls("compose") == []                     # COMPOSE_WITH_LLM is off by default


def test_llm_may_only_reorder(store, forecast, llm, monkeypatch):
    monkeypatch.setattr(evening, "COMPOSE_WITH_LLM", True)
    llm.tasks["advice"] = '{"advice_ids": ["IRR_EVENING", "SMOKE_NW"]}'
    llm.tasks["compose"] = '{"order": ["S1", "S3", "S2"], "join": "newline"}'
    st = run()
    lines = st["message_hi"].split("\n")
    assert lines[1] == strings.get("adv_SMOKE_NW") and lines[2] == strings.get("adv_IRR_EVENING")


def test_llm_compose_that_drops_or_invents_segments_is_ignored(store, forecast, llm, monkeypatch):
    monkeypatch.setattr(evening, "COMPOSE_WITH_LLM", True)
    llm.tasks["advice"] = '{"advice_ids": ["IRR_EVENING", "SMOKE_NW"]}'
    llm.tasks["compose"] = '{"order": ["S1", "S9"], "join": "newline"}'
    st = run()
    assert st["message_hi"] == evening.plain_template(st)[0]


# ---------- guard_check ----------
def test_code_check_rejects_chemical_word():
    segs = [strings.get("adv_SMOKE_NW")]
    ok, note = guard.code_check(segs[0] + " कीटनाशक", segs)
    assert not ok and note == "chemical word"
    ok, note = guard.code_check("Spray 2 ml thiourea per litre", ["Spray 2 ml thiourea per litre"])
    assert not ok and note == "chemical word"


def test_code_check_rejects_sentence_not_from_chosen_strings():
    segs = [strings.get("adv_SMOKE_NW"), strings.get("adv_COVER_YOUNG")]
    assert guard.code_check("\n".join(segs), segs)[0]
    assert guard.code_check(" ".join(reversed(segs)), segs)[0]
    assert not guard.code_check(segs[0] + "\nखेत में यूरिया डालें।", segs)[0]
    assert not guard.code_check(segs[0], segs)[0]                    # a chosen sentence is missing


def test_bad_composer_is_retried_then_plain_template(store, forecast, llm, monkeypatch):
    real = evening.compose_message
    attempts = []

    def bad_compose(state):
        out = real(state)
        attempts.append(out["compose_attempts"])
        return {**out, "message_hi": out["message_hi"] + "\nकीटनाशक का छिड़काव करें।"}
    monkeypatch.setattr(evening, "compose_message", bad_compose)
    monkeypatch.setattr(evening, "GRAPH", evening.build_graph())
    st = run()
    assert attempts == [1, 2]                                   # composed twice
    assert st["message_hi"] == evening.plain_template(st)[0]    # then the plain template
    assert "कीटनाशक" not in st["message_hi"] and st["send"] is True
    assert st["guard_note"].startswith("plain template after 2 failures")


def test_guardrail_called_on_output_and_blocks_twice_then_template(store, forecast, llm, guardrail, monkeypatch):
    monkeypatch.setattr(evening, "COMPOSE_WITH_LLM", True)
    llm.tasks["advice"] = '{"advice_ids": ["IRR_EVENING", "SMOKE_NW"]}'
    llm.tasks["compose"] = '{"order": ["S1", "S3", "S2"], "join": "space"}'
    guardrail.actions = ["GUARDRAIL_INTERVENED", "GUARDRAIL_INTERVENED"]
    st = run()
    assert len(guardrail.calls) == 2
    assert guardrail.calls[0]["source"] == "OUTPUT" and guardrail.calls[0]["guardrailIdentifier"] == "gr-test"
    assert st["message_hi"] == evening.plain_template(st)[0]


def test_guardrail_pass_keeps_composed_message(store, forecast, llm, guardrail):
    guardrail.actions = ["NONE"]
    st = run()
    assert st["guard_note"] == "guardrail passed" and st["send"] is True


def test_guardrail_error_falls_back_to_code_check(store, forecast, llm, guardrail):
    guardrail.actions = [client_error("AccessDeniedException")]
    st = run()
    assert st["send"] is True and "code check only" in st["guard_note"]
