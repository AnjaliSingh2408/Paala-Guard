"""Shared fixtures: in-memory store, fake weather, fake Bedrock."""
from datetime import datetime

import pytest
from botocore.exceptions import ClientError
from langgraph.checkpoint.memory import InMemorySaver

from paalaguard import store as store_mod
from paalaguard import weather
from paalaguard import quiet
from paalaguard.graphs import evening, morning, signup

HOURS = 15


def night(temp=1.5, soil=0.5, cloud=5, wind=3, dew_gap=1.0):
    return {"time": [f"h{i}" for i in range(HOURS)], "temperature_2m": [temp] * HOURS,
            "soil_temperature_0cm": [soil] * HOURS, "cloud_cover": [cloud] * HOURS,
            "wind_speed_10m": [wind] * HOURS, "dew_point_2m": [temp - dew_gap] * HOURS,
            "source": "test"}


COLD = night()                                                   # 10 points
MILD_WATCH = night(temp=3, soil=5, cloud=50, wind=3, dew_gap=1)  # 5 points
WARM = night(temp=10, soil=10, cloud=90, wind=20, dew_gap=5)     # 0 points


class FakeLLM:
    """Fake Bedrock. `script[model]` answers TASK=assess; `tasks[task]` (str, Exception, or
    {model: ...}) answers TASK=advice / TASK=compose. Calls are recorded as (model, timeout, task)."""

    def __init__(self, script):
        self.script, self.tasks, self.calls, self.messages = script, {}, [], {}

    def factory(self, model_id, timeout_s):
        llm = self

        class _Model:
            def invoke(self, messages):
                task = messages[0][1].split(".", 1)[0].replace("TASK=", "")
                llm.calls.append((model_id, timeout_s, task))
                llm.messages[task] = messages
                outcome = llm.script[model_id] if task == "assess" else llm.tasks.get(task, "no json here")
                if isinstance(outcome, dict):
                    outcome = outcome[model_id]
                if isinstance(outcome, Exception):
                    raise outcome
                return type("Msg", (), {"content": outcome})()
        return _Model()

    def task_calls(self, task="assess"):
        return [m for m, _, t in self.calls if t == task]

    @property
    def last_messages(self):
        return self.messages["assess"]


def client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "Converse")


@pytest.fixture()
def store():
    s = store_mod.LocalStore()
    store_mod.set_store(s)
    yield s
    store_mod.set_store(None)


@pytest.fixture()
def forecast(monkeypatch):
    """Call forecast(COLD) to choose tonight's weather; forecast(None) for an Open-Meteo failure."""
    box = {"value": COLD}
    monkeypatch.setattr(weather, "fetch_night_forecast", lambda *a, **k: box["value"])
    return lambda value: box.__setitem__("value", value)


@pytest.fixture()
def llm(monkeypatch):
    monkeypatch.setenv("BEDROCK_MODEL_ID", "claude-primary")
    monkeypatch.setenv("BEDROCK_FALLBACK_MODEL_ID", "nova-fallback")
    fake = FakeLLM({"claude-primary": '{"risk": "WARN", "reasoning": "Clear, calm and cold."}',
                    "nova-fallback": '{"risk": "WARN", "reasoning": "Nova says WARN."}'})
    monkeypatch.setattr(evening, "make_llm", fake.factory)
    return fake


DAYTIME = datetime(2026, 12, 19, 11, 0, tzinfo=quiet.IST)


@pytest.fixture(autouse=True)
def fresh_threads_and_daytime(monkeypatch):
    """Every test: new in-memory LangGraph threads, and an IST clock at 11:00 (outside quiet hours)."""
    morning.set_checkpointer(InMemorySaver())
    signup.set_checkpointer(InMemorySaver())
    clock = {"now": DAYTIME}
    monkeypatch.setattr(quiet, "now_ist", lambda: clock["now"])
    monkeypatch.setattr(signup, "today_ist", lambda: clock["now"].date())
    return clock
