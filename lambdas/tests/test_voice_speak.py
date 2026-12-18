"""Run from the repo root: python -m pytest lambdas/tests -q  (needs ffmpeg with libopus + libmp3lame on PATH)"""
import hashlib
import importlib.util
import io
import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(not FFMPEG, reason="ffmpeg not installed")
TEXT = "राम राम जी, आज रात पाला पड़ सकता है।"


def load():
    spec = importlib.util.spec_from_file_location("voice_speak", ROOT / "lambdas" / "voice_speak" / "handler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tone_mp3() -> bytes:
    return subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                           "sine=frequency=440:duration=1", "-c:a", "libmp3lame", "-f", "mp3", "pipe:1"],
                          capture_output=True, check=True).stdout


def err(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


class FakeAWS:
    def __init__(self):
        self.objects, self.cache, self.polly_calls = {}, {}, []
        self.polly_error = None

    # dynamodb
    def get_item(self, TableName, Key):
        h = Key["message_hash"]["S"]
        return {"Item": {"message_hash": {"S": h}, "s3_key": {"S": self.cache[h]}}} if h in self.cache else {}

    def put_item(self, TableName, Item):
        self.cache[Item["message_hash"]["S"]] = Item["s3_key"]["S"]

    # s3
    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise err("404")

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = (Body, ContentType)

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def generate_presigned_url(self, op, Params, ExpiresIn):
        return f"https://s3.example/{Params['Key']}?expires={ExpiresIn}"

    # polly
    def synthesize_speech(self, **kw):
        self.polly_calls.append(kw)
        if self.polly_error:
            raise self.polly_error
        return {"AudioStream": io.BytesIO(tone_mp3())}


@pytest.fixture()
def voice(monkeypatch):
    monkeypatch.setenv("INTERNAL_KEY", "k")
    monkeypatch.setenv("AUDIO_BUCKET", "bucket")
    monkeypatch.setenv("AUDIO_CACHE_TABLE", "cache")
    monkeypatch.setenv("FFMPEG_PATH", FFMPEG)
    mod = load()
    aws = FakeAWS()
    mod._clients = {"dynamodb": aws, "s3": aws, "polly": aws}
    mod.FFMPEG = FFMPEG
    return mod, aws


def call(mod, body, key="k"):
    ev = {"headers": {"X-Internal-Key": key} if key else {}, "body": json.dumps(body, ensure_ascii=False),
          "isBase64Encoded": False}
    r = mod.handler(ev, None)
    return r["statusCode"], json.loads(r["body"])


def test_first_call_synthesizes_ogg_opus_and_caches(voice):
    mod, aws = voice
    status, body = call(mod, {"text_hi": TEXT})
    h = hashlib.sha256(TEXT.encode()).hexdigest()
    assert status == 200 and body["cached"] is False and body["audio_key"] == f"audio/{h}.ogg"
    assert body["audio_url"].endswith("expires=86400")
    assert aws.polly_calls[0] | {"Text": None} == {"Text": None, "VoiceId": "Kajal", "Engine": "neural",
                                                   "LanguageCode": "hi-IN", "OutputFormat": "mp3"}
    ogg, ctype = aws.objects[body["audio_key"]]
    assert ctype == "audio/ogg" and ogg[:4] == b"OggS"
    probe = subprocess.run([FFMPEG, "-hide_banner", "-i", "pipe:0"], input=ogg, capture_output=True)
    assert b"Audio: opus" in probe.stderr and b"mono" in probe.stderr


def test_second_call_is_cached_without_polly(voice):
    mod, aws = voice
    call(mod, {"text_hi": TEXT})
    status, body = call(mod, {"text_hi": TEXT})
    assert status == 200 and body["cached"] is True and len(aws.polly_calls) == 1


def test_cache_entry_with_expired_s3_object_is_rebuilt(voice):
    mod, aws = voice
    call(mod, {"text_hi": TEXT})
    aws.objects.clear()                                 # S3 lifecycle removed the file
    status, body = call(mod, {"text_hi": TEXT})
    assert body["cached"] is False and len(aws.polly_calls) == 2


def test_polly_failure_is_200_fallback(voice):
    mod, aws = voice
    aws.polly_error = err("ServiceFailureException")
    status, body = call(mod, {"text_hi": TEXT})
    assert status == 200 and body == {"error": "polly failed: ClientError", "fallback": True}


def test_ffmpeg_failure_is_200_fallback(voice, monkeypatch):
    mod, aws = voice
    monkeypatch.setattr(mod, "synthesize_mp3", lambda text: b"not an mp3")
    status, body = call(mod, {"text_hi": TEXT})
    assert status == 200 and body["fallback"] is True and body["error"].startswith("ffmpeg failed")
    assert aws.objects == {}


def test_wrong_key_and_bad_body(voice):
    mod, _ = voice
    assert call(mod, {"text_hi": TEXT}, key="nope")[0] == 401
    assert call(mod, {"text_hi": TEXT}, key=None)[0] == 401
    assert call(mod, {"text": TEXT})[0] == 400
    assert call(mod, {"text_hi": "  "})[0] == 400
    assert call(mod, {"text_hi": "क" * 3001})[0] == 400


# ---------- sending the voice note to Telegram (optional chat_id) ----------
class Telegram(BaseHTTPRequestHandler):
    url_ok = True
    requests = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        ctype = self.headers["Content-Type"]
        Telegram.requests.append((self.path, ctype, body))
        ok = Telegram.url_ok if ctype.startswith("application/x-www-form-urlencoded") else True
        self.send_response(200 if ok else 400)
        self.end_headers()
        self.wfile.write(json.dumps({"ok": ok}).encode())

    def log_message(self, *a):
        pass


@pytest.fixture()
def telegram(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), Telegram)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Telegram.url_ok, Telegram.requests = True, []
    monkeypatch.setenv("TELEGRAM_API_BASE", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:TEST")
    yield Telegram
    server.shutdown()


def test_without_chat_id_nothing_is_sent(voice, telegram):
    mod, _ = voice
    status, body = call(mod, {"text_hi": TEXT})
    assert "sent" not in body and telegram.requests == []


def test_send_voice_by_url(voice, telegram):
    mod, _ = voice
    status, body = call(mod, {"text_hi": TEXT, "chat_id": 111111111})
    assert body["sent"] is True and body["sent_by"] == "url"
    path, ctype, form = telegram.requests[0]
    assert path == "/bot123:TEST/sendVoice" and b"chat_id=111111111" in form and b"voice=https" in form


def test_send_voice_falls_back_to_upload(voice, telegram):
    mod, aws = voice
    telegram.url_ok = False
    status, body = call(mod, {"text_hi": TEXT, "chat_id": "111111111"})
    assert body["sent"] is True and body["sent_by"] == "upload"
    _, ctype, data = telegram.requests[1]
    assert ctype.startswith("multipart/form-data") and b'name="voice"; filename="warning.ogg"' in data
    assert b"OggS" in data and b"111111111" in data


def test_telegram_down_means_sent_false_but_audio_returned(voice, monkeypatch):
    mod, _ = voice
    monkeypatch.setenv("TELEGRAM_API_BASE", "http://127.0.0.1:1")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:TEST")
    status, body = call(mod, {"text_hi": TEXT, "chat_id": 5})
    assert status == 200 and body["sent"] is False and body["audio_key"].startswith("audio/")


def test_bad_chat_id_is_400(voice):
    mod, _ = voice
    assert call(mod, {"text_hi": TEXT, "chat_id": "abc"})[0] == 400
