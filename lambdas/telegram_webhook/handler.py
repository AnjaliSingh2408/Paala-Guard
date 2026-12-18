"""POST /telegram/webhook: check Telegram's secret header, enqueue the Update, answer 200 fast.

Env:
  QUEUE_URL                  SQS queue for Telegram updates
  TELEGRAM_SECRET_ID         Secrets Manager name (default paalaguard/telegram), key webhook_secret
  TELEGRAM_WEBHOOK_SECRET    local runs only (sam local / tests); never set in AWS
"""
import base64
import hmac
import json
import logging
import os

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-east-1")
SECRET_ID = os.environ.get("TELEGRAM_SECRET_ID", "paalaguard/telegram")
HEADER = "x-telegram-bot-api-secret-token"

_sqs = None
_secret = None


def _sqs_client():
    global _sqs
    if _sqs is None:
        _sqs = boto3.client("sqs", region_name=REGION)
    return _sqs


def _webhook_secret() -> str:
    global _secret
    if _secret is None:
        local = os.environ.get("TELEGRAM_WEBHOOK_SECRET")
        if local:
            _secret = local
        else:
            sm = boto3.client("secretsmanager", region_name=REGION)
            _secret = json.loads(sm.get_secret_value(SecretId=SECRET_ID)["SecretString"])["webhook_secret"]
    return _secret


def _response(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def handler(event, context):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    given = headers.get(HEADER, "")
    if not given or not hmac.compare_digest(given.encode(), _webhook_secret().encode()):
        log.warning("rejected update: missing or wrong secret header")
        return _response(401, {"error": "unauthorized", "fallback": False})

    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        update = json.loads(raw)
        update_id = update["update_id"]
    except (ValueError, KeyError, TypeError):
        return _response(400, {"error": "body is not a Telegram Update", "fallback": False})

    _sqs_client().send_message(QueueUrl=os.environ["QUEUE_URL"], MessageBody=raw)
    log.info("queued update_id=%s", update_id)  # never log the body (farmer messages)
    return _response(200, {"ok": True})
