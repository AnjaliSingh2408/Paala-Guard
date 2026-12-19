"""Demo control for the dashboard (docs/contracts.md §3.13-3.14). Cognito JWT authorizer on both routes.

POST /simulate/evening?date=YYYY-MM-DD   optional body {"farm_ids": ["F-AGR-001", ...]}
    Validates the date (and farm ids), invokes the trigger_n8n Lambda asynchronously
    (InvocationType=Event) for WF2 with {"night_date": date[, "farm_ids": [...]]}, and returns 202 at once.
    The agent is NOT called here: WF2 calls /agent/evening once per farm and sends the messages.
    A second click is harmless: the agent sends at most one warning per farm per night.

POST /simulate/reply   {"farm_id", "night_date", "reply"[, "flow"]}
    Acts as the farmer: calls POST /agent/resume (X-Internal-Key) on this same API and returns the
    agent's answer plus the farm's offset after the reply. Sync (the agent answers within 25 s).
    flow defaults from the reply: ack/more -> evening, anything else -> morning
    (the agent sends sign-up replies to sign-up by itself).

Env:
  TRIGGER_FUNCTION   name of the trigger_n8n Lambda
  N8N_WF2_URL        https://<n8n>/webhook/wf2-evening
  FARMS_TABLE        to check farm ids and read the offset
  INTERNAL_SECRET_ID default paalaguard/internal (key internal_key)
  AGENT_BASE_URL     local runs only; in AWS the agent URL is built from requestContext.apiId
  INTERNAL_KEY       local runs only; never set in AWS
Responses never include chat_id.
"""
import json
import logging
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-east-1")
IST = ZoneInfo("Asia/Kolkata")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FARM_RE = re.compile(r"^F-[A-Z0-9-]{1,32}$")
MAX_FARMS = 50
MAX_REPLY = 500
MAX_DAYS_AHEAD = 7            # the evening graph needs a forecast
AGENT_TIMEOUT_S = 25          # API Gateway HTTP APIs stop at 30 s
FLOWS = {"evening", "morning", "onboard"}
_key = None


# ---------- helpers ----------
def respond(status: int, body: dict) -> dict:
    body = {k: v for k, v in body.items() if k != "chat_id"}
    return {"statusCode": status, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(body, ensure_ascii=False, default=str)}


def error(status: int, message: str, fallback: bool = False) -> dict:
    return respond(status, {"error": message, "fallback": fallback})


def now_ist() -> datetime:
    return datetime.now(IST)


def in_quiet_hours() -> bool:
    h = now_ist().hour
    return h >= 21 or h < 7


def parse_json(event) -> tuple[dict | None, str | None]:
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        import base64
        raw = base64.b64decode(raw).decode("utf-8", "replace")
    if not raw.strip():
        return {}, None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None, "body must be JSON"
    return (data, None) if isinstance(data, dict) else (None, "body must be a JSON object")


def valid_night(value) -> tuple[str | None, str | None]:
    if not isinstance(value, str) or not DATE_RE.match(value):
        return None, "date must be YYYY-MM-DD"
    try:
        d = date.fromisoformat(value)
    except ValueError:
        return None, f"{value} is not a real date"
    if d > now_ist().date() + timedelta(days=MAX_DAYS_AHEAD):
        return None, f"date is more than {MAX_DAYS_AHEAD} days ahead (no forecast)"
    return value, None


def farms_table():
    return boto3.resource("dynamodb", region_name=REGION).Table(os.environ["FARMS_TABLE"])


def get_farm(farm_id: str) -> dict | None:
    return farms_table().get_item(Key={"farm_id": farm_id}, ProjectionExpression="farm_id, #o, onboarding",
                                  ExpressionAttributeNames={"#o": "offset"}).get("Item")


def lambda_client():
    return boto3.client("lambda", region_name=REGION)


def internal_key() -> str:
    global _key
    if _key is None:
        _key = os.environ.get("INTERNAL_KEY") or json.loads(
            boto3.client("secretsmanager", region_name=REGION).get_secret_value(
                SecretId=os.environ.get("INTERNAL_SECRET_ID", "paalaguard/internal"))["SecretString"])["internal_key"]
    return _key


def agent_base(event) -> str | None:
    """This API's own URL, from API Gateway's request context (never from the Host header)."""
    if os.environ.get("AGENT_BASE_URL"):
        return os.environ["AGENT_BASE_URL"].rstrip("/")
    api_id = (event.get("requestContext") or {}).get("apiId", "")
    return f"https://{api_id}.execute-api.{REGION}.amazonaws.com" if re.fullmatch(r"[a-z0-9]{10}", api_id) else None


def call_agent(base: str, path: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(f"{base}{path}", data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Internal-Key": internal_key()})
    try:
        with urllib.request.urlopen(req, timeout=AGENT_TIMEOUT_S) as resp:  # noqa: S310 - our own API
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except json.JSONDecodeError:
            return exc.code, {}


def as_number(v):
    return None if v is None else (int(v) if float(v).is_integer() else float(v))


# ---------- routes ----------
def simulate_evening(event) -> dict:
    q = event.get("queryStringParameters") or {}
    night, err = valid_night(q.get("date"))
    if err:
        return error(400, err)
    body, err = parse_json(event)
    if err:
        return error(400, err)
    farm_ids = body.get("farm_ids")
    if farm_ids is not None:
        if not isinstance(farm_ids, list) or not farm_ids or len(farm_ids) > MAX_FARMS \
                or not all(isinstance(f, str) and FARM_RE.match(f) for f in farm_ids):
            return error(400, f"farm_ids must be a list of 1-{MAX_FARMS} farm ids")
        farm_ids = sorted(set(farm_ids))
        unknown = [f for f in farm_ids if not get_farm(f)]
        if unknown:
            return error(404, f"unknown farm_id: {', '.join(unknown)}")

    wf2_body = {"night_date": night} | ({"farm_ids": farm_ids} if farm_ids else {})
    lambda_client().invoke(FunctionName=os.environ["TRIGGER_FUNCTION"], InvocationType="Event",
                           Payload=json.dumps({"url": os.environ["N8N_WF2_URL"], "body": wf2_body}).encode())
    log.info("simulate evening %s farms=%s", night, farm_ids or "all")
    out = {"accepted": True, "night_date": night, "farm_ids": farm_ids}
    if in_quiet_hours():
        out["quiet_hours"] = True   # the agent logs the decisions but holds the messages until 07:00
    return respond(202, out)


def simulate_reply(event) -> dict:
    body, err = parse_json(event)
    if err:
        return error(400, err)
    farm_id, night, reply = body.get("farm_id"), body.get("night_date"), body.get("reply")
    if not isinstance(farm_id, str) or not FARM_RE.match(farm_id):
        return error(400, "farm_id is required")
    if night != "DEMO_DATE":
        night, err = valid_night(night)
        if err:
            return error(400, f"night_date: {err}")
    if not isinstance(reply, str) or len(reply) > MAX_REPLY:
        return error(400, f"reply must be text of at most {MAX_REPLY} characters")
    flow = body.get("flow") or ("evening" if reply.split("|", 1)[0] in ("ack", "more") else "morning")
    if flow not in FLOWS:
        return error(400, "flow must be evening, morning or onboard")
    if not get_farm(farm_id):
        return error(404, f"unknown farm_id {farm_id}")
    base = agent_base(event)
    if not base:
        return error(500, "cannot work out the agent URL")

    try:
        status, answer = call_agent(base, "/agent/resume",
                                    {"farm_id": farm_id, "night_date": night, "flow": flow, "reply": reply})
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("agent unreachable: %s", type(exc).__name__)
        return error(502, "agent did not answer", fallback=True)
    if status != 200:
        return respond(status if status in (400, 404) else 502,
                       {"error": answer.get("error", f"agent returned {status}"), "fallback": answer.get("fallback", False)})
    farm = get_farm(farm_id)          # None if the reply was the delete command
    return respond(200, {**answer, "offset": as_number(farm.get("offset", 0)) if farm else None,
                         "farm_deleted": farm is None})


ROUTES = {("POST", "/simulate/evening"): simulate_evening, ("POST", "/simulate/reply"): simulate_reply}


def handler(event, context):
    http = (event.get("requestContext") or {}).get("http") or {}
    route = ROUTES.get((http.get("method", "POST"), event.get("rawPath", "")))
    if not route:
        return error(404, "not found")
    try:
        return route(event)
    except Exception:  # noqa: BLE001 - one error format for the dashboard
        log.exception("simulate failed")
        return error(500, "internal error")
