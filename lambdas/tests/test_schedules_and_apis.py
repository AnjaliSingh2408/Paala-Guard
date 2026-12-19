"""trigger_n8n, internal_api, dashboard_api. Run from the repo root: python -m pytest lambdas/tests -q
DynamoDB and S3 are faked with moto."""
import hashlib
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import boto3
import pytest

moto = pytest.importorskip("moto")
ROOT = Path(__file__).resolve().parents[2]
NIGHT = "2026-01-12"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "lambdas" / name / "handler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------- trigger_n8n ----------------
class N8n(BaseHTTPRequestHandler):
    status, seen = 200, []

    def do_POST(self):
        N8n.seen.append((self.path, self.headers.get("X-N8N-Secret"),
                         self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(N8n.status); self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture()
def trigger(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), N8n)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    N8n.status, N8n.seen = 200, []
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("N8N_BASE_URL", base)
    monkeypatch.setenv("N8N_WEBHOOK_SECRET", "s3cret")
    yield load("trigger_n8n"), base
    server.shutdown()


def test_trigger_posts_with_secret(trigger):
    mod, base = trigger
    assert mod.handler({"url": f"{base}/webhook/wf2-evening", "body": {"night_date": NIGHT}}, None)["ok"]
    path, secret, body = N8n.seen[0]
    assert path == "/webhook/wf2-evening" and secret == "s3cret" and json.loads(body) == {"night_date": NIGHT}


def test_trigger_raises_so_scheduler_retries(trigger):
    mod, base = trigger
    N8n.status = 500
    with pytest.raises(mod.TriggerFailed):
        mod.handler({"url": f"{base}/webhook/wf3-morning", "body": {}}, None)


def test_trigger_refuses_other_hosts(trigger):
    mod, _ = trigger
    with pytest.raises(mod.TriggerFailed):
        mod.handler({"url": "https://evil.example/webhook/x", "body": {}}, None)
    assert N8n.seen == []


# ---------------- AWS fixtures (moto) ----------------
@pytest.fixture()
def aws(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "y", "AWS_DEFAULT_REGION": "us-east-1",
                 "FARMS_TABLE": "farms", "RUNS_TABLE": "runs", "FEEDBACK_TABLE": "feedback",
                 "AUDIO_BUCKET": "audio", "INTERNAL_KEY": "k"}.items():
        monkeypatch.setenv(k, v)
    with moto.mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        ddb.create_table(TableName="farms", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "farm_id", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "farm_id", "KeyType": "HASH"}])
        for t in ("runs", "feedback"):
            kw = dict(TableName=t, BillingMode="PAY_PER_REQUEST",
                      AttributeDefinitions=[{"AttributeName": "farm_id", "AttributeType": "S"},
                                            {"AttributeName": "night_date", "AttributeType": "S"}],
                      KeySchema=[{"AttributeName": "farm_id", "KeyType": "HASH"},
                                 {"AttributeName": "night_date", "KeyType": "RANGE"}])
            if t == "runs":
                kw["GlobalSecondaryIndexes"] = [{"IndexName": "by_night", "Projection": {"ProjectionType": "ALL"},
                                                 "KeySchema": [{"AttributeName": "night_date", "KeyType": "HASH"}]}]
            ddb.create_table(**kw)
        farms = ddb.Table("farms")
        farms.put_item(Item={"farm_id": "F-AGR-001", "chat_id": 111, "name": "Ramesh", "district": "Agra",
                             "crop": "potato", "paused": False, "offset": 0})
        farms.put_item(Item={"farm_id": "F-HIS-002", "chat_id": 222, "name": "Sunita", "district": "Hisar",
                             "crop": "mustard", "paused": False, "offset": 0})
        farms.put_item(Item={"farm_id": "F-BAT-003", "chat_id": 333, "name": "Gurpreet", "district": "Bathinda",
                             "crop": "wheat", "paused": True, "offset": 0})
        farms.put_item(Item={"farm_id": "F-JAI-005", "name": None, "district": "Jaipur", "crop": "chickpea",
                             "paused": False})                       # no chat_id yet
        farms.put_item(Item={"farm_id": "F-TG-ABC234", "chat_id": 444, "name": None, "paused": False,
                             "onboarding": True})                    # sign-up not finished
        runs = ddb.Table("runs")
        msg = "मौसम के पूर्वानुमान के अनुसार, ..."
        runs.put_item(Item={"farm_id": "F-AGR-001", "night_date": NIGHT, "risk": "WARN", "rule_score": 10,
                            "rule_reasons": ["min 2C"], "advice_ids": ["IRR_EVENING"], "llm_reasoning": "cold",
                            "message_hi": msg, "sent": True})
        runs.put_item(Item={"farm_id": "F-AGR-001", "night_date": "2026-01-11", "risk": "WATCH", "rule_score": 5})
        runs.put_item(Item={"farm_id": "F-HIS-002", "night_date": NIGHT, "risk": "WATCH", "rule_score": __import__("decimal").Decimal("5.6")})
        runs.put_item(Item={"farm_id": "F-BAT-003", "night_date": NIGHT, "risk": "WARN", "rule_score": 7})
        ddb.Table("feedback").put_item(Item={"farm_id": "F-AGR-001", "night_date": NIGHT,
                                             "frost_observed": True, "action_taken": True})
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="audio")
        s3.put_object(Bucket="audio", Key=f"audio/{hashlib.sha256(msg.encode()).hexdigest()}.ogg", Body=b"OggS")
        yield s3


def http_event(route, path, q=None, params=None, key="k"):
    return {"routeKey": route, "rawPath": path, "queryStringParameters": q, "pathParameters": params,
            "headers": {"x-internal-key": key} if key else {}}


def body(r):
    return r["statusCode"], json.loads(r["body"])


# ---------------- internal_api ----------------
def test_farms_for_run_all_unpaused_with_chat_id(aws):
    mod = load("internal_api")
    status, farms = body(mod.handler(http_event("GET /internal/farms-for-run", "/internal/farms-for-run"), None))
    assert status == 200 and [f["farm_id"] for f in farms] == ["F-AGR-001", "F-HIS-002"]   # paused, no chat, onboarding skipped
    assert farms[0]["chat_id"] == 111


def test_farms_for_run_filtered_by_risk(aws):
    mod = load("internal_api")
    q = {"night_date": NIGHT, "risk": "WARN"}
    status, farms = body(mod.handler(http_event("", "/internal/farms-for-run", q), None))
    assert [f["farm_id"] for f in farms] == ["F-AGR-001"]                                     # BAT is paused
    q["risk"] = "WARN,WATCH"
    assert len(body(mod.handler(http_event("", "/internal/farms-for-run", q), None))[1]) == 2
    assert body(mod.handler(http_event("", "/internal/farms-for-run", {"risk": "HIGH"}), None))[0] == 400


def test_internal_runs_include_chat_id(aws):
    mod = load("internal_api")
    status, runs = body(mod.handler(http_event("", "/internal/runs", {"night_date": NIGHT}), None))
    assert status == 200 and {r["farm_id"]: r["chat_id"] for r in runs}["F-AGR-001"] == 111
    assert body(mod.handler(http_event("", "/internal/runs", {}), None))[0] == 400


def test_internal_needs_key(aws):
    mod = load("internal_api")
    assert mod.handler(http_event("", "/internal/runs", {"night_date": NIGHT}, key="no"), None)["statusCode"] == 401


# ---------------- dashboard_api ----------------
def test_dashboard_farms_join_night_and_never_chat_id(aws):
    mod = load("dashboard_api")
    r = mod.handler(http_event("GET /farms", "/farms", {"date": NIGHT}, key=None), None)
    status, data = body(r)
    assert status == 200 and data["night_date"] == NIGHT and "chat_id" not in r["body"]
    by = {f["farm_id"]: f for f in data["farms"]}
    assert by["F-AGR-001"]["risk"] == "WARN" and by["F-HIS-002"]["rule_score"] == 5.6
    assert by["F-JAI-005"]["risk"] is None
    assert "F-TG-ABC234" not in by                                     # still signing up


def test_dashboard_farm_runs_newest_first_with_audio_and_feedback(aws):
    mod = load("dashboard_api")
    r = mod.handler(http_event("GET /farms/{id}/runs", "/farms/F-AGR-001/runs", params={"id": "F-AGR-001"}, key=None), None)
    status, data = body(r)
    assert status == 200 and [x["night_date"] for x in data["runs"]] == [NIGHT, "2026-01-11"]
    top = data["runs"][0]
    assert top["feedback"] == {"frost_observed": True, "action_taken": True}
    assert top["audio_url"] and "X-Amz-Signature" in top["audio_url"]
    assert data["runs"][1]["audio_url"] is None and data["runs"][1]["feedback"] is None
    assert "chat_id" not in r["body"]


def test_dashboard_unknown_farm_404(aws):
    mod = load("dashboard_api")
    r = mod.handler(http_event("GET /farms/{id}/runs", "", params={"id": "F-XXX-999"}, key=None), None)
    assert r["statusCode"] == 404


def test_backtest_empty_then_newest_file(aws):
    mod = load("dashboard_api")
    assert body(mod.handler(http_event("GET /backtest", "/backtest", key=None), None)) == (200, {})
    aws.put_object(Bucket="audio", Key="backtest/2026-01-01.json", Body=b'{"summary": {"tp": 1}}')
    aws.put_object(Bucket="audio", Key="backtest/2026-01-02.json", Body=b'{"summary": {"tp": 2}}')
    assert body(mod.handler(http_event("GET /backtest", "/backtest", key=None), None))[1] == {"summary": {"tp": 2}}
