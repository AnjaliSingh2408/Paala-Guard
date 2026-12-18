"""POST /voice/speak {"text_hi": "...", "chat_id": 123 (optional)} -> {audio_url, audio_key, cached[, sent]}.

Polly (Kajal, neural, hi-IN) -> MP3 -> ffmpeg -> OGG/Opus (Telegram voice note), cached by sha256(text).
Polly/ffmpeg/S3 failures answer HTTP 200 {"error": "...", "fallback": true} so n8n sends text only.

With chat_id, the Lambda also sends the voice note to Telegram (sendVoice): first by the presigned URL,
and if Telegram cannot fetch it, by uploading the file. "sent" says whether that worked. (n8n's Telegram
node has no Send Voice operation, and the bot token must stay out of n8n workflows.)

Env:
  AUDIO_BUCKET, AUDIO_CACHE_TABLE
  INTERNAL_SECRET_ID   default paalaguard/internal (key internal_key)
  TELEGRAM_SECRET_ID   default paalaguard/telegram (key bot_token), only used with chat_id
  TELEGRAM_API_BASE    default https://api.telegram.org (tests point this at a local server)
  INTERNAL_KEY, TELEGRAM_BOT_TOKEN   local runs only; never set in AWS
  FFMPEG_PATH          default /opt/bin/ffmpeg (the image puts the static build there)
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import subprocess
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
SECRET_ID = os.environ.get("INTERNAL_SECRET_ID", "paalaguard/internal")
TELEGRAM_SECRET_ID = os.environ.get("TELEGRAM_SECRET_ID", "paalaguard/telegram")
TELEGRAM_TIMEOUT_S = 6
FFMPEG = os.environ.get("FFMPEG_PATH", "/opt/bin/ffmpeg")
URL_EXPIRY_S = 24 * 3600
MAX_CHARS = 3000          # Polly limit for billed characters per request
FFMPEG_TIMEOUT_S = 8

_clients = {}
_key = None
_bot_token = None


def client(name):
    if name not in _clients:
        cfg = Config(connect_timeout=2, read_timeout=8, retries={"total_max_attempts": 2})
        if name == "s3":
            cfg = cfg.merge(Config(signature_version="s3v4"))
        _clients[name] = boto3.client(name, region_name=REGION, config=cfg)
    return _clients[name]


def internal_key() -> str:
    global _key
    if _key is None:
        _key = os.environ.get("INTERNAL_KEY") or json.loads(
            client("secretsmanager").get_secret_value(SecretId=SECRET_ID)["SecretString"])["internal_key"]
    return _key


def respond(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json"},
            "body": json.dumps(body, ensure_ascii=False)}


def fallback(reason: str) -> dict:
    log.error("voice fallback: %s", reason)
    return respond(200, {"error": reason, "fallback": True})


def presigned(key: str) -> str:
    return client("s3").generate_presigned_url(
        "get_object", Params={"Bucket": os.environ["AUDIO_BUCKET"], "Key": key}, ExpiresIn=URL_EXPIRY_S)


def cached_key(message_hash: str):
    """Return the S3 key if AudioCache has it AND the object still exists (S3 expires audio/ after 30 days)."""
    table = os.environ["AUDIO_CACHE_TABLE"]
    item = client("dynamodb").get_item(TableName=table, Key={"message_hash": {"S": message_hash}}).get("Item")
    if not item:
        return None
    key = item["s3_key"]["S"]
    try:
        client("s3").head_object(Bucket=os.environ["AUDIO_BUCKET"], Key=key)
        return key
    except ClientError:
        return None


def synthesize_mp3(text: str) -> bytes:
    resp = client("polly").synthesize_speech(
        Text=text, VoiceId="Kajal", Engine="neural", LanguageCode="hi-IN", OutputFormat="mp3")
    return resp["AudioStream"].read()


def mp3_to_ogg_opus(mp3: bytes) -> bytes:
    """Mono Opus in an OGG container, 32 kbit/s: what Telegram expects for a voice note."""
    proc = subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "mp3", "-i", "pipe:0",
         "-vn", "-ac", "1", "-c:a", "libopus", "-b:a", "32k", "-f", "ogg", "pipe:1"],
        input=mp3, capture_output=True, timeout=FFMPEG_TIMEOUT_S, check=False)
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"ffmpeg exit {proc.returncode}: {proc.stderr.decode(errors='replace')[:200]}")
    return proc.stdout


def bot_token() -> str:
    global _bot_token
    if _bot_token is None:
        _bot_token = os.environ.get("TELEGRAM_BOT_TOKEN") or json.loads(
            client("secretsmanager").get_secret_value(SecretId=TELEGRAM_SECRET_ID)["SecretString"])["bot_token"]
    return _bot_token


def _tg_post(method: str, data: bytes, content_type: str) -> bool:
    """POST to the Bot API. The token is in the URL, so the URL is never logged."""
    base = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")
    req = urllib.request.Request(f"{base}/bot{bot_token()}/{method}", data=data, method="POST",
                                 headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=TELEGRAM_TIMEOUT_S) as resp:  # noqa: S310
            return bool(json.loads(resp.read()).get("ok"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log.warning("telegram %s failed: %s", method, type(exc).__name__)
        return False


def send_voice(chat_id, audio_url: str, audio_key: str) -> tuple[bool, str]:
    """sendVoice by URL; if Telegram cannot fetch it, upload the OGG file itself."""
    form = urllib.parse.urlencode({"chat_id": chat_id, "voice": audio_url}).encode()
    if _tg_post("sendVoice", form, "application/x-www-form-urlencoded"):
        return True, "url"
    try:
        ogg = client("s3").get_object(Bucket=os.environ["AUDIO_BUCKET"], Key=audio_key)["Body"].read()
    except (ClientError, BotoCoreError):
        return False, "none"
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"voice\"; filename=\"warning.ogg\"\r\n"
            f"Content-Type: audio/ogg\r\n\r\n").encode() + ogg + f"\r\n--{boundary}--\r\n".encode()
    if _tg_post("sendVoice", body, f"multipart/form-data; boundary={boundary}"):
        return True, "upload"
    return False, "none"


def _result(audio_url: str, audio_key: str, cached: bool, chat_id) -> dict:
    out = {"audio_url": audio_url, "audio_key": audio_key, "cached": cached}
    if chat_id is not None:
        try:
            out["sent"], out["sent_by"] = send_voice(chat_id, audio_url, audio_key)
        except (ClientError, BotoCoreError):      # bot token unreadable
            out["sent"], out["sent_by"] = False, "none"
    return respond(200, out)


def handler(event, context):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    try:
        given = headers.get("x-internal-key", "")
        if not given or not hmac.compare_digest(given.encode(), internal_key().encode()):
            return respond(401, {"error": "missing or wrong X-Internal-Key", "fallback": False})
    except (ClientError, BotoCoreError):
        return respond(503, {"error": "auth unavailable", "fallback": False})

    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        body = json.loads(raw)
        text = body["text_hi"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError
        chat_id = body.get("chat_id")
        if chat_id is not None and not (isinstance(chat_id, int) or (isinstance(chat_id, str) and chat_id.lstrip("-").isdigit())):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError):
        return respond(400, {"error": "body must be {\"text_hi\": \"...\", \"chat_id\": <number, optional>}", "fallback": False})
    if len(text) > MAX_CHARS:
        return respond(400, {"error": f"text_hi longer than {MAX_CHARS} characters", "fallback": False})

    message_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    audio_key = f"audio/{message_hash}.ogg"

    try:
        hit = cached_key(message_hash)
        if hit:
            return _result(presigned(hit), hit, True, chat_id)
    except (ClientError, BotoCoreError) as exc:
        log.warning("cache lookup failed, synthesizing anyway: %s", exc)

    try:
        mp3 = synthesize_mp3(text)
    except (ClientError, BotoCoreError) as exc:
        return fallback(f"polly failed: {type(exc).__name__}")
    try:
        ogg = mp3_to_ogg_opus(mp3)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        return fallback(f"ffmpeg failed: {type(exc).__name__}")
    try:
        client("s3").put_object(Bucket=os.environ["AUDIO_BUCKET"], Key=audio_key, Body=ogg,
                                ContentType="audio/ogg")
        client("dynamodb").put_item(TableName=os.environ["AUDIO_CACHE_TABLE"],
                                    Item={"message_hash": {"S": message_hash}, "s3_key": {"S": audio_key}})
        url = presigned(audio_key)
    except (ClientError, BotoCoreError) as exc:
        return fallback(f"storage failed: {type(exc).__name__}")

    log.info("synthesized %s (%d bytes)", audio_key, len(ogg))  # never log the text or chat_id
    return _result(url, audio_key, False, chat_id)
