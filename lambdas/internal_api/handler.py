"""Internal routes for n8n (X-Internal-Key). These DO include chat_id; the dashboard routes never do.

GET /internal/farms-for-run[?night_date=YYYY-MM-DD&risk=WARN,WATCH]
    -> JSON array of unpaused farms (farms still in sign-up are skipped). With night_date+risk: only farms whose Run for that night
       has one of those risks. n8n's HTTP Request node turns the array into one item per farm.
GET /internal/runs?night_date=YYYY-MM-DD
    -> JSON array of that night's Runs (via GSI by_night), each with the farm's chat_id.

Env: FARMS_TABLE, RUNS_TABLE, INTERNAL_SECRET_ID (default paalaguard/internal), INTERNAL_KEY (local only)
"""
import hmac
import json
import os
import re
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

REGION = os.environ.get("AWS_REGION", "us-east-1")
SECRET_ID = os.environ.get("INTERNAL_SECRET_ID", "paalaguard/internal")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RISKS = {"NONE", "WATCH", "WARN"}
FARM_FIELDS = ("farm_id", "chat_id", "name", "district", "crop", "language", "paused")
_db = None
_key = None


def db():
    global _db
    if _db is None:
        _db = boto3.resource("dynamodb", region_name=REGION)
    return _db


def internal_key() -> str:
    global _key
    if _key is None:
        _key = os.environ.get("INTERNAL_KEY") or json.loads(
            boto3.client("secretsmanager", region_name=REGION)
            .get_secret_value(SecretId=SECRET_ID)["SecretString"])["internal_key"]
    return _key


def plain(v):
    if isinstance(v, list):
        return [plain(x) for x in v]
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


def respond(status, body):
    return {"statusCode": status, "headers": {"content-type": "application/json"},
            "body": json.dumps(body, ensure_ascii=False)}


def error(status, msg):
    return respond(status, {"error": msg, "fallback": False})


def all_farms() -> dict:
    table, items, kwargs = db().Table(os.environ["FARMS_TABLE"]), [], {}
    while True:  # a handful of farms; paginate anyway
        page = table.scan(**kwargs)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return {f["farm_id"]: plain(f) for f in items}


def runs_for_night(night_date: str) -> list[dict]:
    table, items, kwargs = db().Table(os.environ["RUNS_TABLE"]), [], {
        "IndexName": "by_night", "KeyConditionExpression": Key("night_date").eq(night_date)}
    while True:
        page = table.query(**kwargs)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return [plain(r) for r in items]


def farm_view(f: dict) -> dict:
    return {k: f.get(k) for k in FARM_FIELDS} | {"paused": bool(f.get("paused", False))}


def farms_for_run(q: dict):
    farms = {fid: f for fid, f in all_farms().items()
             if not f.get("paused") and not f.get("onboarding") and f.get("chat_id") is not None}
    night, risk = q.get("night_date"), q.get("risk")
    if risk:
        wanted = {r.strip().upper() for r in risk.split(",") if r.strip()}
        if not night or not DATE_RE.match(night) or not wanted <= RISKS:
            return error(400, "use ?night_date=YYYY-MM-DD&risk=WARN,WATCH")
        hit = {r["farm_id"] for r in runs_for_night(night) if r.get("risk") in wanted}
        farms = {fid: f for fid, f in farms.items() if fid in hit}
    return respond(200, [farm_view(f) for fid, f in sorted(farms.items())])


def runs(q: dict):
    night = q.get("night_date", "")
    if not DATE_RE.match(night):
        return error(400, "use ?night_date=YYYY-MM-DD")
    farms = all_farms()
    out = []
    for r in sorted(runs_for_night(night), key=lambda r: r["farm_id"]):
        f = farms.get(r["farm_id"], {})
        out.append(r | {"chat_id": f.get("chat_id"), "name": f.get("name"), "paused": bool(f.get("paused", False))})
    return respond(200, out)


def handler(event, context):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    try:
        expected = internal_key()
    except (ClientError, BotoCoreError):
        return error(503, "auth unavailable")
    given = headers.get("x-internal-key", "")
    if not given or not hmac.compare_digest(given.encode(), expected.encode()):
        return error(401, "missing or wrong X-Internal-Key")
    path = event.get("rawPath", "")
    q = event.get("queryStringParameters") or {}
    try:
        if path.endswith("/internal/farms-for-run"):
            return farms_for_run(q)
        if path.endswith("/internal/runs"):
            return runs(q)
    except (ClientError, BotoCoreError) as exc:
        return error(500, f"storage error: {type(exc).__name__}")
    return error(404, "unknown route")
