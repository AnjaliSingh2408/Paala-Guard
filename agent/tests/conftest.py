"""Shared fixtures: in-memory store, fake weather, fake Bedrock."""
import pytest
from botocore.exceptions import ClientError

from paalaguard import store as store_mod
from paalaguard import weather
from paalaguard.graphs import evening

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
    """Records calls; `script` maps model_id -> reply text or Exception."""

    def __init__(self, script):
        self.script, self.calls = script, []

    def factory(self, model_id, timeout_s):
        self.calls.append((model_id, timeout_s))
        outcome = self.script[model_id]
        llm = self

        class _Model:
            def invoke(self, messages):
                llm.last_messages = messages
                if isinstance(outcome, Exception):
                    raise outcome
                return type("Msg", (), {"content": outcome})()
        return _Model()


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


@pytest.fixture()
def with_message(monkeypatch):
    """Stand-in for the future compose_message node, so the send path can be tested."""
    monkeypatch.setattr(evening, "compose_message",
                        lambda s: {"message_hi": "TEST MESSAGE", "message_key_list": ["warn_intro"]})
    monkeypatch.setattr(evening, "GRAPH", evening.build_graph())
