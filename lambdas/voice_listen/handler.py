"""Voice replies from farmers (Telegram voice note -> Hindi text).

POST /voice/listen {"file_id": "..."}  -> {"job_id": "pg-..."}
    Telegram getFile -> download .oga (Ogg Opus) -> s3://<bucket>/audio-in/<file_id>.ogg
    -> Amazon Transcribe batch job (hi-IN, ogg).
GET  /voice/listen/{job_id}            -> {"status": "IN_PROGRESS|COMPLETED|FAILED", "text": "..."|null}

Both need X-Internal-Key. Telegram/Transcribe/S3 failures answer HTTP 200
{"error": "...", "fallback": true} so n8n can ask the farmer to tap a button instead.

Env:
  AUDIO_BUCKET
  TELEGRAM_SECRET_ID   default paalaguard/telegram (key bot_token)
  INTERNAL_SECRET_ID   default paalaguard/internal (key internal_key)
  TELEGRAM_API_BASE    default https://api.telegram.org (tests point this at a local server)
  INTERNAL_KEY, TELEGRAM_BOT_TOKEN   local runs only; never set in AWS
"""
import base64
import hmac
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

log = logging.getLogger()
log.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-east-1")
TELEGRAM_SECRET_ID = os.environ.get("TELEGRAM_SECRET_ID", "paalaguard/telegram")
INTERNAL_SECRET_ID = os.environ.get("INTERNAL_SECRET_ID", "paalaguard/internal")
HTTP_TIMEOUT_S = 8
MAX_AUDIO_BYTES = 10 * 1024 * 1024          # a voice reply is a few seconds; Telegram bots allow 20 MB
FILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,200}$")
JOB_ID_RE = re.compile(r"^pg-[0-9a-f]{32}$")
TRANSCRIPT_PREFIX = "audio-in/transcripts/"   # under audio-in/, so the 30-day lifecycle removes it too

_clients = {}
_secrets = {}


def client(name):
    if name not in _clients:
        cfg = Config(connect_timeout=2, read_timeout=8, retries={"total_max_attempts": 2})
        _clients[name] = boto3.client(name, region_name=REGION, config=cfg)
    return _clients[name]


def _secret(secret_id: str, key: str, local_env: str) -> str:
    if local_env in os.environ:
        return os.environ[local_env]
    if (secret_id, key) not in _secrets:
        raw = client("secretsmanager").get_secret_value(SecretId=secret_id)["SecretString"]
        _secrets[(secret_id, key)] = json.loads(raw)[key]
    return _secrets[(secret_id, key)]


def respond(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json"},
            "body": json.dumps(body, ensure_ascii=False)}


def fallback(reason: str) -> dict:
    log.error("voice_listen fallback: %s", reason)
    return respond(200, {"error": reason, "fallback": True})


def _tg_base() -> str:
    return os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")


def _http_get(url: str, max_bytes: int | None = None) -> bytes:
    with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_S) as resp:  # noqa: S310 - fixed https host
        data = resp.read(max_bytes + 1 if max_bytes else -1)
    if max_bytes and len(data) > max_bytes:
        raise ValueError("audio file too large")
    return data


def download_voice(file_id: str) -> bytes:
    """Telegram getFile + file download. The bot token is in the URL, so URLs are never logged."""
    token = _secret(TELEGRAM_SECRET_ID, "bot_token", "TELEGRAM_BOT_TOKEN")
    query = urllib.parse.urlencode({"file_id": file_id})
    meta = json.loads(_http_get(f"{_tg_base()}/bot{token}/getFile?{query}"))
    if not meta.get("ok") or "file_path" not in meta.get("result", {}):
        raise ValueError("getFile did not return a file_path")
    if meta["result"].get("file_size", 0) > MAX_AUDIO_BYTES:
        raise ValueError("audio file too large")
    return _http_get(f"{_tg_base()}/file/bot{token}/{meta['result']['file_path']}", MAX_AUDIO_BYTES)


def start_listen(body: dict) -> dict:
    file_id = body.get("file_id") if isinstance(body, dict) else None
    if not isinstance(file_id, str) or not FILE_ID_RE.match(file_id):
        return respond(400, {"error": "body must be {\"file_id\": \"<Telegram file_id>\"}", "fallback": False})
    bucket = os.environ["AUDIO_BUCKET"]
    key = f"audio-in/{file_id}.ogg"
    try:
        audio = download_voice(file_id)
    except (urllib.error.URLError, ValueError, OSError) as exc:
        return fallback(f"telegram download failed: {type(exc).__name__}")
    if audio[:4] != b"OggS":
        return fallback("not an Ogg voice note")
    job_id = f"pg-{uuid.uuid4().hex}"
    try:
        client("s3").put_object(Bucket=bucket, Key=key, Body=audio, ContentType="audio/ogg")
        client("transcribe").start_transcription_job(
            TranscriptionJobName=job_id, LanguageCode="hi-IN", MediaFormat="ogg",
            Media={"MediaFileUri": f"s3://{bucket}/{key}"},
            OutputBucketName=bucket, OutputKey=f"{TRANSCRIPT_PREFIX}{job_id}.json")
    except (ClientError, BotoCoreError) as exc:
        return fallback(f"transcribe start failed: {type(exc).__name__}")
    log.info("started %s (%d bytes)", job_id, len(audio))
    return respond(200, {"job_id": job_id})


def get_listen(job_id: str) -> dict:
    if not isinstance(job_id, str) or not JOB_ID_RE.match(job_id):
        return respond(404, {"error": "unknown job_id", "fallback": False})
    try:
        job = client("transcribe").get_transcription_job(TranscriptionJobName=job_id)["TranscriptionJob"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("BadRequestException", "NotFoundException"):
            return respond(404, {"error": "unknown job_id", "fallback": False})
        return fallback(f"transcribe status failed: {exc.response['Error']['Code']}")
    except BotoCoreError as exc:
        return fallback(f"transcribe status failed: {type(exc).__name__}")

    status = job["TranscriptionJobStatus"]
    if status in ("QUEUED", "IN_PROGRESS"):
        return respond(200, {"status": "IN_PROGRESS", "text": None})
    if status == "FAILED":
        log.warning("%s failed: %s", job_id, job.get("FailureReason", "")[:200])
        return respond(200, {"status": "FAILED", "text": None})
    try:
        obj = client("s3").get_object(Bucket=os.environ["AUDIO_BUCKET"], Key=f"{TRANSCRIPT_PREFIX}{job_id}.json")
        transcript = json.loads(obj["Body"].read())["results"]["transcripts"]
        text = " ".join(t.get("transcript", "") for t in transcript).strip()
    except (ClientError, BotoCoreError, KeyError, ValueError) as exc:
        return fallback(f"transcript read failed: {type(exc).__name__}")
    return respond(200, {"status": "COMPLETED", "text": text})  # never log the farmer's words


def handler(event, context):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    try:
        expected = _secret(INTERNAL_SECRET_ID, "internal_key", "INTERNAL_KEY")
    except (ClientError, BotoCoreError):
        return respond(503, {"error": "auth unavailable", "fallback": False})
    given = headers.get("x-internal-key", "")
    if not given or not hmac.compare_digest(given.encode(), expected.encode()):
        return respond(401, {"error": "missing or wrong X-Internal-Key", "fallback": False})

    method = event.get("requestContext", {}).get("http", {}).get("method", "")
    if method == "GET":
        return get_listen((event.get("pathParameters") or {}).get("job_id"))
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        body = json.loads(raw or "{}")
    except ValueError:
        return respond(400, {"error": "body is not JSON", "fallback": False})
    return start_listen(body)
