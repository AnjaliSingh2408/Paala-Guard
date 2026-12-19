"""DynamoStore against moto tables (the store the agent uses on AWS)."""
import pytest
from botocore.exceptions import ClientError

moto = pytest.importorskip("moto")
import boto3  # noqa: E402

from paalaguard.store import AlreadySent, DynamoStore  # noqa: E402


@pytest.fixture()
def dyn(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "y", "AWS_DEFAULT_REGION": "us-east-1"}.items():
        monkeypatch.setenv(k, v)
    with moto.mock_aws():
        db = boto3.resource("dynamodb", region_name="us-east-1")
        db.create_table(TableName="farms", BillingMode="PAY_PER_REQUEST",
                        AttributeDefinitions=[{"AttributeName": "farm_id", "AttributeType": "S"}],
                        KeySchema=[{"AttributeName": "farm_id", "KeyType": "HASH"}])
        for t in ("runs", "feedback"):
            db.create_table(TableName=t, BillingMode="PAY_PER_REQUEST",
                            AttributeDefinitions=[{"AttributeName": "farm_id", "AttributeType": "S"},
                                                  {"AttributeName": "night_date", "AttributeType": "S"}],
                            KeySchema=[{"AttributeName": "farm_id", "KeyType": "HASH"},
                                       {"AttributeName": "night_date", "KeyType": "RANGE"}])
        yield DynamoStore("farms", "runs", "feedback")


FARM = {"farm_id": "F-TG-ABC234", "chat_id": 987654321, "name": None, "lat": 29.1492, "lon": 75.7217,
        "crop": "mustard", "offset": 0, "paused": False, "onboarding": True}


def test_farm_round_trip_keeps_floats_and_drops_none(dyn):
    dyn.put_farm(FARM)
    farm = dyn.get_farm("F-TG-ABC234")
    assert farm["lat"] == 29.1492 and isinstance(farm["lat"], float) and farm["chat_id"] == 987654321
    assert "name" not in farm and farm["onboarding"] is True


def test_update_farm_sets_fields_and_refuses_unknown_farms(dyn):
    dyn.put_farm(FARM)
    dyn.update_farm("F-TG-ABC234", {"offset": 1, "paused": True, "sowing_date": "2026-10-27"})
    farm = dyn.get_farm("F-TG-ABC234")
    assert (farm["offset"], farm["paused"], farm["sowing_date"]) == (1, True, "2026-10-27")
    with pytest.raises(ClientError) as err:
        dyn.update_farm("F-NOPE-1", {"paused": True})
    assert err.value.response["Error"]["Code"] == "ConditionalCheckFailedException"


def test_find_farm_by_chat(dyn):
    dyn.put_farm(FARM)
    dyn.put_farm({"farm_id": "F-AGR-001", "chat_id": 111, "offset": 0})
    assert dyn.find_farm_by_chat(987654321)["farm_id"] == "F-TG-ABC234"
    assert dyn.find_farm_by_chat("111")["farm_id"] == "F-AGR-001"
    assert dyn.find_farm_by_chat(5) is None


def test_one_warning_per_farm_per_night_is_a_conditional_write(dyn):
    run = {"farm_id": "F-AGR-001", "night_date": "2026-01-11", "risk": "WARN"}
    dyn.put_run({**run, "sent": False}, only_if_not_sent=True)        # logged, not sent yet: allowed
    dyn.put_run({**run, "sent": True}, only_if_not_sent=True)         # first send: allowed
    with pytest.raises(AlreadySent):
        dyn.put_run({**run, "sent": True}, only_if_not_sent=True)     # second send: refused
    assert dyn.get_run("F-AGR-001", "2026-01-11")["sent"] is True


def test_recent_runs_are_newest_first_and_before_the_night(dyn):
    for n in ("2026-01-08", "2026-01-09", "2026-01-10", "2026-01-11"):
        dyn.put_run({"farm_id": "F-AGR-001", "night_date": n, "risk": "WARN", "rule_score": 7.5})
    rows = dyn.recent_runs("F-AGR-001", "2026-01-11", 2)
    assert [r["night_date"] for r in rows] == ["2026-01-10", "2026-01-09"] and rows[0]["rule_score"] == 7.5


def test_feedback_round_trip_and_delete_farm(dyn):
    dyn.put_farm(FARM)
    for n in ("2026-01-10", "2026-01-11"):
        dyn.put_run({"farm_id": "F-TG-ABC234", "night_date": n, "risk": "WATCH"})
    dyn.put_feedback({"farm_id": "F-TG-ABC234", "night_date": "2026-01-12", "frost_observed": True,
                      "action_taken": None, "asked_count": 2, "offset_change": 1})
    fb = dyn.get_feedback("F-TG-ABC234", "2026-01-12")
    assert fb["frost_observed"] is True and fb["asked_count"] == 2 and "action_taken" not in fb
    assert dyn.delete_farm("F-TG-ABC234") == ["2026-01-10", "2026-01-11", "2026-01-12"]
    assert dyn.get_farm("F-TG-ABC234") is None and dyn.get_run("F-TG-ABC234", "2026-01-10") is None
    assert dyn.get_feedback("F-TG-ABC234", "2026-01-12") is None
