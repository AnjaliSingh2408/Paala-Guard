"""Dashboard routes (Cognito JWT authorizer on the HTTP API). Responses NEVER contain chat_id.

GET /farms?date=YYYY-MM-DD   farms + that night's Run (GSI by_night); date defaults to today in IST
GET /farms/{id}/runs          newest first: rule_reasons, llm_reasoning, advice_ids, message_hi,
                              presigned audio URL (1 h), feedback
GET /backtest                 newest s3://<bucket>/backtest/*.json, {} if there is none

Env: FARMS_TABLE, RUNS_TABLE, FEEDBACK_TABLE, AUDIO_BUCKET
"""
import hashlib
import json
import os
import re
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

REGION = os.environ.get("AWS_REGION", "us-east-1")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FARM_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,40}$")
AUDIO_URL_EXPIRY_S = 3600
MAX_RUNS = 30
FARM_FIELDS = ("farm_id", "name", "district", "lat", "lon", "crop", "sowing_date",
               "irrigation", "livestock", "offset", "paused")
RUN_FIELDS = ("night_date", "forecast_summary", "crop_stage", "sensitivity", "offset",
              "rule_points", "rule_score", "rule_reasons", "risk",
              "advice_ids", "llm_reasoning", "message_hi", "sent", "sent_at", "audio_key")
_db = _s3 = None


def db():
    global _db
    if _db is None:
        _db = boto3.resource("dynamodb", region_name=REGION)
    return _db


def s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3", region_name=REGION, config=Config(signature_version="s3v4"))
    return _s3


def plain(v):
    if isinstance(v, list):
        return [plain(x) for x in v]
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


def no_chat_id(obj):
    """Belt and braces: strip chat_id at any depth."""
    if isinstance(obj, dict):
        return {k: no_chat_id(v) for k, v in obj.items() if k != "chat_id"}
    if isinstance(obj, list):
        return [no_chat_id(v) for v in obj]
    return obj


def respond(status, body):
    return {"statusCode": status, "headers": {"content-type": "application/json"},
            "body": json.dumps(no_chat_id(body), ensure_ascii=False)}


def error(status, msg):
    return respond(status, {"error": msg, "fallback": False})


def _scan_farms() -> list[dict]:
    fields = FARM_FIELDS + ("onboarding",)      # onboarding is read to skip the farm, never returned
    table, items, kwargs = db().Table(os.environ["FARMS_TABLE"]), [], {
        "ProjectionExpression": ", ".join(f"#f{i}" for i in range(len(fields))),
        "ExpressionAttributeNames": {f"#f{i}": f for i, f in enumerate(fields)}}
    while True:
        page = table.scan(**kwargs)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return [plain(f) for f in items]


def get_farms(q: dict):
    night = q.get("date") or datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    if not DATE_RE.match(night):
        return error(400, "use ?date=YYYY-MM-DD")
    runs = db().Table(os.environ["RUNS_TABLE"]).query(
        IndexName="by_night", KeyConditionExpression=Key("night_date").eq(night)).get("Items", [])
    by_farm = {r["farm_id"]: plain(r) for r in runs}
    farms = []
    for f in sorted(_scan_farms(), key=lambda f: f["farm_id"]):
        if f.get("onboarding"):          # sign-up not finished: no location or crop yet
            continue
        run = by_farm.get(f["farm_id"])
        farms.append({k: f.get(k) for k in FARM_FIELDS} | {
            "risk": run.get("risk") if run else None,
            "rule_score": run.get("rule_score") if run else None,
            "sent": run.get("sent") if run else None})
    return respond(200, {"night_date": night, "farms": farms})


def audio_url(run: dict):
    """Presigned URL for the night's voice note. Runs may not store audio_key; the voice Lambda caches
    audio under audio/<sha256(message_hi)>.ogg, so derive it from the message text."""
    key = run.get("audio_key")
    if not key and run.get("message_hi"):
        key = f"audio/{hashlib.sha256(run['message_hi'].encode('utf-8')).hexdigest()}.ogg"
    if not key:
        return None
    bucket = os.environ["AUDIO_BUCKET"]
    try:
        s3().head_object(Bucket=bucket, Key=key)
    except ClientError:
        return None  # never made, or expired after 30 days
    return s3().generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key},
                                       ExpiresIn=AUDIO_URL_EXPIRY_S)


def get_farm_runs(farm_id: str):
    if not FARM_ID_RE.match(farm_id or ""):
        return error(404, "unknown farm_id")
    if "Item" not in db().Table(os.environ["FARMS_TABLE"]).get_item(
            Key={"farm_id": farm_id}, ProjectionExpression="farm_id"):
        return error(404, "unknown farm_id")
    items = db().Table(os.environ["RUNS_TABLE"]).query(
        KeyConditionExpression=Key("farm_id").eq(farm_id), ScanIndexForward=False, Limit=MAX_RUNS).get("Items", [])
    fb_table = db().Table(os.environ["FEEDBACK_TABLE"])
    out = []
    for r in map(plain, items):
        fb = fb_table.get_item(Key={"farm_id": farm_id, "night_date": r["night_date"]}).get("Item")
        out.append({k: r.get(k) for k in RUN_FIELDS} | {
            "advice_ids": r.get("advice_ids") or [], "rule_reasons": r.get("rule_reasons") or [],
            "audio_url": audio_url(r),
            "feedback": ({"frost_observed": fb.get("frost_observed"), "action_taken": fb.get("action_taken")}
                         if fb else None)})
    return respond(200, {"farm_id": farm_id, "runs": out})


def get_backtest():
    bucket = os.environ["AUDIO_BUCKET"]
    objs = s3().list_objects_v2(Bucket=bucket, Prefix="backtest/").get("Contents", [])
    objs = [o for o in objs if o["Key"].endswith(".json")]
    if not objs:
        return respond(200, {})
    newest = max(objs, key=lambda o: (o["LastModified"], o["Key"]))   # ties: date-named keys sort
    data = json.loads(s3().get_object(Bucket=bucket, Key=newest["Key"])["Body"].read())
    return respond(200, data)


def handler(event, context):
    # The HTTP API's Cognito JWT authorizer has already checked the token.
    route = event.get("routeKey", "")
    q = event.get("queryStringParameters") or {}
    try:
        if route == "GET /farms":
            return get_farms(q)
        if route == "GET /farms/{id}/runs":
            return get_farm_runs((event.get("pathParameters") or {}).get("id", ""))
        if route == "GET /backtest":
            return get_backtest()
    except (ClientError, BotoCoreError) as exc:
        return error(500, f"storage error: {type(exc).__name__}")
    except ValueError:
        return error(500, "backtest file is not valid JSON")
    return error(404, "unknown route")
