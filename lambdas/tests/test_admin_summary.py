"""admin_summary Lambda. DynamoDB faked with moto; SNS publish captured."""
import importlib.util
from decimal import Decimal
from pathlib import Path

import boto3
import pytest

moto = pytest.importorskip("moto")
ROOT = Path(__file__).resolve().parents[2]
NIGHT = "2026-01-11"


def load():
    spec = importlib.util.spec_from_file_location("admin_summary", ROOT / "lambdas" / "admin_summary" / "handler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeSns:
    def __init__(self):
        self.published = []

    def publish(self, **kw):
        self.published.append(kw)
        return {"MessageId": "1"}


@pytest.fixture()
def env(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "y", "AWS_DEFAULT_REGION": "us-east-1",
                 "FARMS_TABLE": "farms", "RUNS_TABLE": "runs",
                 "ADMIN_TOPIC_ARN": "arn:aws:sns:us-east-1:123456789012:paalaguard-admin"}.items():
        monkeypatch.setenv(k, v)
    with moto.mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        ddb.create_table(TableName="farms", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "farm_id", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "farm_id", "KeyType": "HASH"}])
        ddb.create_table(TableName="runs", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "farm_id", "AttributeType": "S"},
                                               {"AttributeName": "night_date", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "farm_id", "KeyType": "HASH"},
                                    {"AttributeName": "night_date", "KeyType": "RANGE"}],
                         GlobalSecondaryIndexes=[{"IndexName": "by_night", "Projection": {"ProjectionType": "ALL"},
                                                  "KeySchema": [{"AttributeName": "night_date", "KeyType": "HASH"}]}])
        farms = ddb.Table("farms")
        for fid, district, chat, extra in [
            ("F-AGR-001", "Agra", 111111111, {}), ("F-HIS-002", "Hisar", 222222222, {}),
            ("F-BAT-003", "Bathinda", 333333333, {}), ("F-MZF-004", "Muzaffarpur", 444444444, {}),
            ("F-JAI-005", "Jaipur", 555555555, {"paused": True}),             # paused: not expected to run
            ("F-TG-ABC234", None, 666666666, {"onboarding": True}),          # still signing up
            ("F-NOC-007", "Nochat", None, {}),                               # no chat id: n8n never runs it
        ]:
            item = {"farm_id": fid, "name": "Ramesh Kumar", **extra}
            if district:
                item["district"] = district
            if chat:
                item["chat_id"] = chat
            farms.put_item(Item=item)
        runs = ddb.Table("runs")
        fs = {"min_temp_c": Decimal("1.2")}
        runs.put_item(Item={"farm_id": "F-AGR-001", "night_date": NIGHT, "risk": "WARN", "sent": True, "forecast_summary": fs,
                            "llm_reasoning": "clear calm night"})
        runs.put_item(Item={"farm_id": "F-HIS-002", "night_date": NIGHT, "risk": "WARN", "sent": False, "forecast_summary": fs,
                            "llm_reasoning": "rules only (LLM unavailable)"})
        runs.put_item(Item={"farm_id": "F-BAT-003", "night_date": NIGHT, "risk": "NONE", "sent": False,
                            "llm_reasoning": "rules only (weather unavailable)"})   # no forecast_summary
        runs.put_item(Item={"farm_id": "F-AGR-001", "night_date": "2026-01-10", "risk": "WATCH"})  # other night
        yield


def run(monkeypatch, event):
    mod = load()
    fake = FakeSns()
    monkeypatch.setattr(mod, "sns", lambda: fake)
    return mod, mod.handler(event, None), fake


def test_summary_counts_warned_and_problems(env, monkeypatch):
    _, out, fake = run(monkeypatch, {"night_date": NIGHT})
    assert out["counts"] == {"WARN": 2, "WATCH": 0, "NONE": 1} and out["warned"] == ["F-AGR-001"]
    (msg,) = fake.published
    assert msg["TopicArn"].endswith(":paalaguard-admin")
    text = msg["Message"]
    assert "Farms: 4 active, 3 decided tonight." in text
    assert "Warned: F-AGR-001 (Agra)." in text
    assert "No run tonight for 1 active farm(s): F-MZF-004 (Muzaffarpur)" in text
    assert "WARN but not cleared for sending" in text and "F-HIS-002 (Hisar)" in text
    assert "Weather unavailable, fixed fallback message: F-BAT-003 (Bathinda)" in text
    assert "rules only (Bedrock unavailable) for F-BAT-003, F-HIS-002" in text
    assert out["problems"] == 3 and msg["Subject"] == f"Paala Guard {NIGHT}: WARN 2, WATCH 0, NONE 1 - 3 problem(s)"


def test_no_chat_ids_or_names_and_skips_paused_onboarding_and_chatless_farms(env, monkeypatch):
    _, _, fake = run(monkeypatch, {"night_date": NIGHT})
    text = fake.published[0]["Message"] + fake.published[0]["Subject"]
    for chat in ("111111111", "222222222", "666666666", "chat_id"):
        assert chat not in text
    assert "Ramesh" not in text
    assert "F-JAI-005" not in text and "F-TG-ABC234" not in text and "F-NOC-007" not in text


def test_quiet_night_without_problems(env, monkeypatch):
    _, out, fake = run(monkeypatch, {"night_date": "2026-01-10"})
    assert out["counts"] == {"WARN": 0, "WATCH": 1, "NONE": 0}
    assert "No run tonight for 3 active farm(s)" in fake.published[0]["Message"]


def test_default_night_is_today_ist_and_bad_dates_raise(env, monkeypatch):
    mod = load()
    fake = FakeSns()
    monkeypatch.setattr(mod, "sns", lambda: fake)
    monkeypatch.setattr(mod, "tonight_ist", lambda: NIGHT)
    assert mod.handler({}, None)["counts"]["WARN"] == 2
    with pytest.raises(ValueError):
        mod.handler({"night_date": "tonight"}, None)


def test_subject_fits_the_sns_limit(env, monkeypatch):
    mod = load()
    s = mod.summarise(NIGHT, [], [{"farm_id": "F-X", "has_chat": True}])
    assert len(s["subject"]) <= 100 and "1 problem(s)" in s["subject"]
