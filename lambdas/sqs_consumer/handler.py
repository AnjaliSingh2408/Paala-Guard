"""SQS -> n8n WF1. One Telegram Update per message, POSTed to N8N_WF1_URL with X-N8N-Secret.

A message that still fails after the in-function retries is reported as a batch item failure,
so SQS delivers it again. After 3 receives (maxReceiveCount) it moves to the DLQ.

Env:
  N8N_WF1_URL          e.g. https://n8n.example.com/webhook/wf1-inbound
  N8N_SECRET_ID        Secrets Manager name (default paalaguard/internal), key n8n_webhook_secret
  N8N_WEBHOOK_SECRET   local runs only (sam local / tests); never set in AWS
"""
import json
import logging
import os
import time
import urllib.error
import urllib.request

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-east-1")
SECRET_ID = os.environ.get("N8N_SECRET_ID", "paalaguard/internal")
TIMEOUT_S = 8
RETRIES = 2          # in-function retries per receive (3 attempts), then SQS retries, then DLQ
BACKOFF_S = (1, 2)

_secret = None


def _n8n_secret() -> str:
    global _secret
    if _secret is None:
        local = os.environ.get("N8N_WEBHOOK_SECRET")
        if local:
            _secret = local
        else:
            sm = boto3.client("secretsmanager", region_name=REGION)
            _secret = json.loads(sm.get_secret_value(SecretId=SECRET_ID)["SecretString"])["n8n_webhook_secret"]
    return _secret


def _post(url: str, body: str) -> int:
    req = urllib.request.Request(
        url, data=body.encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "X-N8N-Secret": _n8n_secret()},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return resp.status


def deliver(body: str) -> bool:
    url = os.environ["N8N_WF1_URL"]
    for attempt in range(RETRIES + 1):
        try:
            status = _post(url, body)
            if 200 <= status < 300:
                return True
            log.warning("n8n answered %s", status)
        except urllib.error.HTTPError as exc:
            log.warning("n8n answered %s", exc.code)
            if 400 <= exc.code < 500 and exc.code != 429:
                return False  # wrong secret / path: retrying now will not help
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log.warning("n8n unreachable: %s", exc)
        if attempt < RETRIES:
            time.sleep(BACKOFF_S[attempt])
    return False


def handler(event, context):
    failures = []
    for record in event.get("Records", []):
        if deliver(record["body"]):
            log.info("delivered message %s", record["messageId"])
        else:
            log.error("failed message %s (receive %s)", record["messageId"],
                      record.get("attributes", {}).get("ApproximateReceiveCount"))
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
