"""simulate Lambda and scripts/reset_demo.py. Run from the repo root: python -m pytest lambdas/tests -q
DynamoDB is faked with moto, the trigger Lambda with a recorder, the agent with a local HTTP server."""
import importlib.util
import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import boto3
import pytest

moto = pytest.importorskip("moto")
ROOT = Path(__file__).resolve().parents[2]
NIGHT = "2026-01-11"


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def event(path, body=None, q=None, api_id="abc123defg"):
    return {"rawPath": path, "queryStringParameters": q, "body": json.dumps(body) if body is not None else None,
            "requestContext": {"http": {"method": "POST"}, "apiId": api_id}}


def result(r):
    return r["statusCode"], json.loads(r["body"])


@pytest.fixture()
def aws(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "y", "AWS_DEFAULT_REGION": "us-east-1",
                 "FARMS_TABLE": "farms", "TRIGGER_FUNCTION": "pg-trigger",
                 "N8N_WF2_URL": "https://n8n.example/webhook/wf2-evening", "INTERNAL_KEY": "k"}.items():
        monkeypatch.setenv(k, v)
    with moto.mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        ddb.create_table(TableName="farms", BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "farm_id", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "farm_id", "KeyType": "HASH"}])
        yield ddb


# ---------------- /simulate/evening ----------------
class Recorder:
    def __init__(self):
        self.calls = []

    def invoke(self, **kw):
        self.calls.append(kw)
        return {"StatusCode": 202}


@pytest.fixture()
def sim(aws, monkeypatch):
    mod = load(ROOT / "lambdas" / "simulate" / "handler.py", "simulate")
    rec = Recorder()
    monkeypatch.setattr(mod, "lambda_client", lambda: rec)
    monkeypatch.setattr(mod, "now_ist", lambda: datetime(2026, 12, 19, 11, 0, tzinfo=mod.IST))
    aws.Table("farms").put_item(Item={"farm_id": "F-AGR-001", "chat_id": 111, "offset": 0})
    aws.Table("farms").put_item(Item={"farm_id": "F-HIS-002", "chat_id": 222, "offset": 1})
    return mod, rec


def test_evening_invokes_trigger_async_and_returns_202(sim):
    mod, rec = sim
    status, body = result(mod.handler(event("/simulate/evening", q={"date": NIGHT}), None))
    assert status == 202 and body == {"accepted": True, "night_date": NIGHT, "farm_ids": None}
    (call,) = rec.calls
    assert call["FunctionName"] == "pg-trigger" and call["InvocationType"] == "Event"
    assert json.loads(call["Payload"]) == {"url": "https://n8n.example/webhook/wf2-evening",
                                           "body": {"night_date": NIGHT}}


def test_evening_with_farm_ids(sim):
    mod, rec = sim
    status, body = result(mod.handler(event("/simulate/evening", {"farm_ids": ["F-HIS-002", "F-AGR-001"]},
                                            {"date": NIGHT}), None))
    assert status == 202 and body["farm_ids"] == ["F-AGR-001", "F-HIS-002"]
    assert json.loads(rec.calls[0]["Payload"])["body"] == {"night_date": NIGHT, "farm_ids": ["F-AGR-001", "F-HIS-002"]}


@pytest.mark.parametrize("q, body, status", [
    (None, None, 400), ({"date": "11-01-2026"}, None, 400), ({"date": "2026-02-30"}, None, 400),
    ({"date": "2027-01-10"}, None, 400),                                   # far beyond the forecast
    ({"date": NIGHT}, {"farm_ids": "F-AGR-001"}, 400), ({"date": NIGHT}, {"farm_ids": []}, 400),
    ({"date": NIGHT}, {"farm_ids": ["f-agr-001; drop"]}, 400), ({"date": NIGHT}, {"farm_ids": ["F-NOPE-9"]}, 404)])
def test_evening_rejects_bad_input_without_triggering(sim, q, body, status):
    mod, rec = sim
    assert mod.handler(event("/simulate/evening", body, q), None)["statusCode"] == status
    assert rec.calls == []


def test_evening_flags_quiet_hours(sim, monkeypatch):
    mod, rec = sim
    monkeypatch.setattr(mod, "now_ist", lambda: datetime(2026, 12, 19, 22, 0, tzinfo=mod.IST))
    status, body = result(mod.handler(event("/simulate/evening", q={"date": NIGHT}), None))
    assert status == 202 and body["quiet_hours"] is True and len(rec.calls) == 1


# ---------------- /simulate/reply ----------------
class Agent(BaseHTTPRequestHandler):
    seen, answer, status = [], {}, 200

    def do_POST(self):
        Agent.seen.append((self.path, self.headers.get("X-Internal-Key"),
                           json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        data = json.dumps(Agent.answer).encode()
        self.send_response(Agent.status)
        self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture()
def agent(sim, monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), Agent)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Agent.seen, Agent.status = [], 200
    Agent.answer = {"farm_id": "F-HIS-002", "night_date": NIGHT, "flow": "morning", "done": False,
                    "message": {"text_hi": "...", "button_keys": [], "buttons": []}}
    monkeypatch.setenv("AGENT_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    yield sim[0]
    server.shutdown()


def test_reply_calls_agent_resume_and_adds_offset(agent):
    reply = f"frost_yes|F-HIS-002|{NIGHT}"
    status, body = result(agent.handler(event("/simulate/reply",
                                              {"farm_id": "F-HIS-002", "night_date": NIGHT, "reply": reply}), None))
    assert status == 200 and body["offset"] == 1 and body["farm_deleted"] is False and body["done"] is False
    path, key, sent = Agent.seen[0]
    assert path == "/agent/resume" and key == "k"
    assert sent == {"farm_id": "F-HIS-002", "night_date": NIGHT, "flow": "morning", "reply": reply}


def test_reply_flow_from_button_and_demo_date(agent):
    agent.handler(event("/simulate/reply", {"farm_id": "F-AGR-001", "night_date": "DEMO_DATE",
                                            "reply": "more|F-AGR-001|DEMO_DATE"}), None)
    assert Agent.seen[0][2]["flow"] == "evening" and Agent.seen[0][2]["night_date"] == "DEMO_DATE"


def test_reply_after_delete_command_reports_farm_deleted(agent, aws):
    aws.Table("farms").delete_item(Key={"farm_id": "F-AGR-001"})
    real = agent.get_farm
    calls = {"n": 0}

    def get_farm(farm_id):                     # exists before the agent call, gone after it
        calls["n"] += 1
        return {"farm_id": farm_id, "offset": 0} if calls["n"] == 1 else real(farm_id)
    agent.get_farm = get_farm
    status, body = result(agent.handler(event("/simulate/reply", {"farm_id": "F-AGR-001", "night_date": NIGHT,
                                                                  "reply": "mera data hatao"}), None))
    assert status == 200 and body["farm_deleted"] is True and body["offset"] is None


def test_reply_passes_agent_404_and_hides_other_errors(agent):
    Agent.status, Agent.answer = 404, {"error": "unknown farm_id", "fallback": False}
    body = {"farm_id": "F-AGR-001", "night_date": NIGHT, "reply": "x"}
    assert agent.handler(event("/simulate/reply", body), None)["statusCode"] == 404
    Agent.status, Agent.answer = 500, {}
    assert agent.handler(event("/simulate/reply", body), None)["statusCode"] == 502


@pytest.mark.parametrize("body, status", [
    ({"night_date": NIGHT, "reply": "x"}, 400), ({"farm_id": "F-AGR-001", "night_date": "yesterday", "reply": "x"}, 400),
    ({"farm_id": "F-AGR-001", "night_date": NIGHT, "reply": "x" * 501}, 400),
    ({"farm_id": "F-AGR-001", "night_date": NIGHT, "reply": "x", "flow": "admin"}, 400),
    ({"farm_id": "F-NOPE-9", "night_date": NIGHT, "reply": "x"}, 404)])
def test_reply_rejects_bad_input_without_calling_agent(agent, body, status):
    assert agent.handler(event("/simulate/reply", body), None)["statusCode"] == status
    assert Agent.seen == []


def test_reply_agent_url_comes_only_from_the_api_id(sim, monkeypatch):
    mod, _ = sim
    monkeypatch.delenv("AGENT_BASE_URL", raising=False)
    assert mod.agent_base({"requestContext": {"apiId": "abc123defg"}}) == \
        "https://abc123defg.execute-api.us-east-1.amazonaws.com"
    assert mod.agent_base({"requestContext": {"apiId": "evil.example/x"}}) is None


def test_unknown_route_404(sim):
    assert sim[0].handler(event("/simulate/other"), None)["statusCode"] == 404


# ---------------- scripts/reset_demo.py ----------------
SEED = ["F-AGR-001", "F-HIS-002", "F-BAT-003", "F-MZF-004", "F-JAI-005"]


@pytest.fixture()
def demo_tables(aws):
    ddb = aws
    for t in ("runs", "feedback"):
        ddb.create_table(TableName=t, BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "farm_id", "AttributeType": "S"},
                                               {"AttributeName": "night_date", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "farm_id", "KeyType": "HASH"},
                                    {"AttributeName": "night_date", "KeyType": "RANGE"}])
    ddb.create_table(TableName="ckpt", BillingMode="PAY_PER_REQUEST",
                     AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                           {"AttributeName": "SK", "AttributeType": "S"}],
                     KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
    tables = {"farms": ddb.Table("farms"), "runs": ddb.Table("runs"), "feedback": ddb.Table("feedback"),
              "checkpoints": ddb.Table("ckpt")}
    for f in SEED:
        tables["farms"].put_item(Item={"farm_id": f, "offset": 1 if f == "F-HIS-002" else 0})
    tables["farms"].put_item(Item={"farm_id": "F-TG-ABC234", "offset": 2})          # a real sign-up
    for f in ("F-AGR-001", "F-HIS-002", "F-TG-ABC234"):
        for n in (NIGHT, "2026-01-12", "2026-01-13"):
            tables["runs"].put_item(Item={"farm_id": f, "night_date": n, "sent": True})
            tables["feedback"].put_item(Item={"farm_id": f, "night_date": n})
            for flow in ("evening", "morning"):
                t = f"{f}#{n}#{flow}"
                tables["checkpoints"].put_item(Item={"PK": f"CHECKPOINT_{t}", "SK": "a"})
                tables["checkpoints"].put_item(Item={"PK": f"WRITES_{t}#ns#cid", "SK": "b"})
    tables["checkpoints"].put_item(Item={"PK": "CHECKPOINT_F-AGR-001#2026-01-11#evening-old", "SK": "x"})  # look-alike
    return tables


def reset_module():
    return load(ROOT / "scripts" / "reset_demo.py", "reset_demo")


def keys(table):
    return sorted((i.get("farm_id") or i["PK"], i.get("night_date", "")) for i in table.scan()["Items"])


def test_reset_deletes_only_seed_farms_on_demo_night_and_next_day(demo_tables):
    mod = reset_module()
    assert mod.demo_date() == NIGHT                                     # shared/seed/demo.json
    assert mod.main([], tables=demo_tables, ask=lambda _: "RESET") == 0
    runs = keys(demo_tables["runs"])
    assert runs == sorted([("F-AGR-001", "2026-01-13"), ("F-HIS-002", "2026-01-13"),
                           ("F-TG-ABC234", NIGHT), ("F-TG-ABC234", "2026-01-12"), ("F-TG-ABC234", "2026-01-13")])
    assert keys(demo_tables["feedback"]) == runs
    left = {pk for pk, _ in keys(demo_tables["checkpoints"])}
    assert "CHECKPOINT_F-AGR-001#2026-01-11#evening" not in left and "WRITES_F-HIS-002#2026-01-12#morning#ns#cid" not in left
    assert "CHECKPOINT_F-AGR-001#2026-01-13#evening" in left and "CHECKPOINT_F-TG-ABC234#2026-01-11#evening" in left
    assert "CHECKPOINT_F-AGR-001#2026-01-11#evening-old" in left       # exact thread match only
    offsets = {i["farm_id"]: i["offset"] for i in demo_tables["farms"].scan()["Items"]}
    assert offsets["F-HIS-002"] == 0 and offsets["F-TG-ABC234"] == 2


def test_reset_needs_the_confirm_word(demo_tables, capsys):
    mod = reset_module()
    assert mod.main([], tables=demo_tables, ask=lambda _: "yes") == 1
    assert len(demo_tables["runs"].scan()["Items"]) == 9 and "Cancelled" in capsys.readouterr().out


def test_reset_dry_run_changes_nothing(demo_tables):
    mod = reset_module()
    assert mod.main(["--dry-run"], tables=demo_tables, ask=lambda _: pytest.fail("must not ask")) == 0
    assert len(demo_tables["runs"].scan()["Items"]) == 9


def test_reset_refuses_farms_not_in_the_seed(demo_tables, capsys):
    mod = reset_module()
    assert mod.main(["--farm", "F-TG-ABC234", "--yes"], tables=demo_tables) == 2
    assert "Refusing" in capsys.readouterr().err and len(demo_tables["runs"].scan()["Items"]) == 9


def test_reset_one_seed_farm_and_reports_missing_or_paused(demo_tables, capsys):
    mod = reset_module()
    demo_tables["farms"].delete_item(Key={"farm_id": "F-MZF-004"})
    demo_tables["farms"].update_item(Key={"farm_id": "F-JAI-005"}, UpdateExpression="SET paused = :t",
                                     ExpressionAttributeValues={":t": True})
    assert mod.main(["--farm", "F-AGR-001", "--yes"], tables=demo_tables) == 0
    assert ("F-HIS-002", NIGHT) in keys(demo_tables["runs"]) and ("F-AGR-001", NIGHT) not in keys(demo_tables["runs"])
    assert mod.main(["--dry-run"], tables=demo_tables) == 0
    out = capsys.readouterr().out
    assert "F-MZF-004" in out and "seed_tables.py" in out and "F-JAI-005" in out and "START" in out
