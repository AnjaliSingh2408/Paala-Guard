"""Evening admin summary: EventBridge Scheduler at 17:30 IST -> this Lambda -> SNS topic paalaguard-admin.

Reads tonight's Runs through the GSI by_night, compares them with the farms that should have run,
and publishes a short plain-text summary (email to the admin):
  - counts per risk (WARN / WATCH / NONE)
  - farms warned (farm_id + district; never chat_id or farmer names)
  - problems: active farms with no Run tonight, WARN not cleared for sending, weather fallback,
    and nights decided by rules only because Bedrock was unavailable (information only)
"sent" in Runs means the agent cleared the warning for sending; Telegram delivery is checked by n8n
(WF2 outcome + WF4 alerts), not here.

Event (optional): {"night_date": "YYYY-MM-DD"}; default today in Asia/Kolkata.
Env: FARMS_TABLE, RUNS_TABLE, ADMIN_TOPIC_ARN.
"""
import json
import logging
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import boto3
from boto3.dynamodb.conditions import Key

log = logging.getLogger()
log.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-east-1")
IST = ZoneInfo("Asia/Kolkata")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RISKS = ("WARN", "WATCH", "NONE")
SUBJECT_MAX = 100   # SNS email subject limit


def db():
    return boto3.resource("dynamodb", region_name=REGION)


def sns():
    return boto3.client("sns", region_name=REGION)


def tonight_ist() -> str:
    return datetime.now(IST).date().isoformat()


def runs_for_night(night: str) -> list[dict]:
    table, items = db().Table(os.environ["RUNS_TABLE"]), []
    kwargs = {"IndexName": "by_night", "KeyConditionExpression": Key("night_date").eq(night)}
    while True:
        page = table.query(**kwargs)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def all_farms() -> list[dict]:
    """Only the fields the summary needs. chat_id is read only to know whether n8n can run the farm
    (farms-for-run skips farms without one) and is dropped at once; names are never read."""
    table, items = db().Table(os.environ["FARMS_TABLE"]), []
    kwargs = {"ProjectionExpression": "farm_id, district, paused, onboarding, chat_id"}
    while True:
        page = table.scan(**kwargs)
        items += [{**{k: v for k, v in i.items() if k != "chat_id"}, "has_chat": "chat_id" in i}
                  for i in page.get("Items", [])]
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def label(farm_id: str, farms: dict) -> str:
    f = farms.get(farm_id) or {}
    return f"{farm_id} ({f['district']})" if f.get("district") else farm_id


def summarise(night: str, runs: list[dict], farms_list: list[dict]) -> dict:
    farms = {f["farm_id"]: f for f in farms_list}
    active = {fid for fid, f in farms.items()        # the farms WF2 runs (same filter as farms-for-run)
              if f.get("has_chat", True) and not f.get("paused") and not f.get("onboarding")}
    by_farm = {r["farm_id"]: r for r in runs}
    counts = {r: sum(1 for x in runs if x.get("risk") == r) for r in RISKS}

    warned = sorted(fid for fid, r in by_farm.items() if r.get("risk") == "WARN" and r.get("sent"))
    problems = []
    missing = sorted(active - set(by_farm))
    if missing:
        problems.append(f"No run tonight for {len(missing)} active farm(s): " + ", ".join(label(f, farms) for f in missing))
    unsent = sorted(fid for fid, r in by_farm.items()
                    if r.get("risk") == "WARN" and not r.get("sent") and fid in active)
    if unsent:
        problems.append("WARN but not cleared for sending (held in quiet hours, or the run had no message): "
                        + ", ".join(label(f, farms) for f in unsent))
    weather = sorted(fid for fid, r in by_farm.items() if not r.get("forecast_summary"))
    if weather:
        problems.append("Weather unavailable, fixed fallback message: " + ", ".join(label(f, farms) for f in weather))
    rules_only = sorted(fid for fid, r in by_farm.items() if str(r.get("llm_reasoning") or "").startswith("rules only"))

    lines = [
        f"Paala Guard evening summary for the night of {night}",
        f"Farms: {len(active)} active, {len(runs)} decided tonight.",
        "Risk: " + ", ".join(f"{r} {counts[r]}" for r in RISKS) + ".",
        "Warned: " + (", ".join(label(f, farms) for f in warned) if warned else "none") + ".",
    ]
    lines += ["", "Problems:"] + [f"- {p}" for p in problems] if problems else ["", "Problems: none."]
    if rules_only:
        lines.append(f"Info: rules only (Bedrock unavailable) for {', '.join(rules_only)}.")
    lines += ["", "\"Warned\" means the agent cleared the warning for sending. Telegram delivery problems "
              "come as WF4 alerts from n8n."]

    status = f"{len(problems)} problem(s)" if problems else "OK"
    subject = f"Paala Guard {night}: WARN {counts['WARN']}, WATCH {counts['WATCH']}, NONE {counts['NONE']} - {status}"
    return {"subject": subject[:SUBJECT_MAX], "message": "\n".join(lines),
            "counts": counts, "warned": warned, "problems": len(problems)}


def handler(event, context):
    night = (event or {}).get("night_date") or tonight_ist()
    if not DATE_RE.match(str(night)):
        raise ValueError("night_date must be YYYY-MM-DD")
    summary = summarise(night, runs_for_night(night), all_farms())
    if "chat_id" in summary["message"]:   # never: the farms list carries no chat ids
        raise RuntimeError("summary would contain chat_id")
    sns().publish(TopicArn=os.environ["ADMIN_TOPIC_ARN"], Subject=summary["subject"], Message=summary["message"])
    log.info("admin summary %s: %s", night, json.dumps({k: summary[k] for k in ("counts", "problems")}))
    return {k: summary[k] for k in ("subject", "counts", "warned", "problems")}
