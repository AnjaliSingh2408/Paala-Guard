"""EventBridge Scheduler -> n8n webhook (Scheduler cannot call HTTP URLs directly).

Input (set on each schedule):  {"url": "https://<n8n>/webhook/wf2-evening", "body": {}}
Sends POST <url> with header X-N8N-Secret (n8n_webhook_secret from Secrets Manager).
Raises on failure, so the async invoke is retried (2x) and then lands in the DLQ.

Env:
  N8N_BASE_URL         only URLs under this base are allowed (the secret never goes anywhere else)
  N8N_SECRET_ID        default paalaguard/internal (key n8n_webhook_secret)
  N8N_WEBHOOK_SECRET   local runs only; never set in AWS
"""
import json
import logging
import os
import urllib.error
import urllib.request

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-east-1")
SECRET_ID = os.environ.get("N8N_SECRET_ID", "paalaguard/internal")
TIMEOUT_S = 10
_secret = None


class TriggerFailed(Exception):
    pass


def _n8n_secret() -> str:
    global _secret
    if _secret is None:
        _secret = os.environ.get("N8N_WEBHOOK_SECRET") or json.loads(
            boto3.client("secretsmanager", region_name=REGION)
            .get_secret_value(SecretId=SECRET_ID)["SecretString"])["n8n_webhook_secret"]
    return _secret


def _allowed(url: str) -> bool:
    base = os.environ.get("N8N_BASE_URL", "").rstrip("/")
    return bool(base) and url.startswith(base + "/webhook/")   # base is the https n8n domain


def handler(event, context):
    url = (event or {}).get("url", "")
    body = (event or {}).get("body") or {}
    if not _allowed(url):
        raise TriggerFailed(f"url not allowed: {url[:80]}")
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-N8N-Secret": _n8n_secret()})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310 - https, allow-listed base
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    except (urllib.error.URLError, OSError) as exc:
        raise TriggerFailed(f"n8n unreachable: {type(exc).__name__}") from exc
    if not 200 <= status < 300:
        raise TriggerFailed(f"n8n answered {status}")
    log.info("triggered %s -> %s", url.rsplit("/", 1)[-1], status)
    return {"ok": True, "status": status}
