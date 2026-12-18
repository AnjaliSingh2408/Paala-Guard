"""Run from the repo root: python -m pytest lambdas/tests -q"""
import importlib.util
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
OGG = b"OggS" + b"\x00" * 60          # enough for the magic-bytes check
FILE_ID = "AwACAgUAAxkBAAIBY2V0ZXN0X2ZpbGVfaWQ"


def load():
    spec = importlib.util.spec_from_file_location("voice_listen", ROOT / "lambdas" / "voice_listen" / "handler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Telegram(BaseHTTPRequestHandler):
    audio = OGG
    paths = []

    def do_GET(self):
        Telegram.paths.append(self.path)
        if "/getFile" in self.path:
            body = json.dumps({"ok": True, "result": {"file_id": FILE_ID, "file_size": len(Telegram.audio),
                                                      "file_path": "voice/file_7.oga"}}).encode()
        elif self.path.endswith("/voice/file_7.oga"):
            body = Telegram.audio
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.end_headers(); self.wfile.write(body)

    def log_message(self, *a):
        pass


class FakeAWS:
    def __init__(self):
        self.objects, self.jobs, self.started = {}, {}, []

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def start_transcription_job(self, **kw):
        self.started.append(kw)
        self.jobs[kw["TranscriptionJobName"]] = {"TranscriptionJobStatus": "IN_PROGRESS"}

    def get_transcription_job(self, TranscriptionJobName):
        if TranscriptionJobName not in self.jobs:
            raise ClientError({"Error": {"Code": "BadRequestException", "Message": "x"}}, "GetTranscriptionJob")
        return {"TranscriptionJob": self.jobs[TranscriptionJobName]}


@pytest.fixture()
def voice(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), Telegram)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Telegram.audio, Telegram.paths = OGG, []
    monkeypatch.setenv("TELEGRAM_API_BASE", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:TESTTOKEN")
    monkeypatch.setenv("INTERNAL_KEY", "k")
    monkeypatch.setenv("AUDIO_BUCKET", "bucket")
    mod = load()
    aws = FakeAWS()
    mod._clients = {"s3": aws, "transcribe": aws}
    yield mod, aws
    server.shutdown()


def post(mod, body, key="k"):
    ev = {"headers": {"x-internal-key": key} if key else {}, "requestContext": {"http": {"method": "POST"}},
          "body": json.dumps(body), "isBase64Encoded": False}
    r = mod.handler(ev, None)
    return r["statusCode"], json.loads(r["body"])


def get(mod, job_id, key="k"):
    ev = {"headers": {"x-internal-key": key}, "requestContext": {"http": {"method": "GET"}},
          "pathParameters": {"job_id": job_id}}
    r = mod.handler(ev, None)
    return r["statusCode"], json.loads(r["body"])


def test_post_downloads_uploads_and_starts_hindi_job(voice):
    mod, aws = voice
    status, body = post(mod, {"file_id": FILE_ID})
    assert status == 200 and body["job_id"].startswith("pg-")
    assert aws.objects[f"audio-in/{FILE_ID}.ogg"] == OGG
    job = aws.started[0]
    assert job["LanguageCode"] == "hi-IN" and job["MediaFormat"] == "ogg"
    assert job["Media"]["MediaFileUri"] == f"s3://bucket/audio-in/{FILE_ID}.ogg"
    assert job["OutputKey"] == f"audio-in/transcripts/{body['job_id']}.json"
    assert Telegram.paths[0].startswith("/bot123:TESTTOKEN/getFile?file_id=")


def test_get_in_progress_then_completed(voice):
    mod, aws = voice
    job_id = post(mod, {"file_id": FILE_ID})[1]["job_id"]
    assert get(mod, job_id) == (200, {"status": "IN_PROGRESS", "text": None})
    aws.jobs[job_id] = {"TranscriptionJobStatus": "COMPLETED"}
    aws.objects[f"audio-in/transcripts/{job_id}.json"] = json.dumps(
        {"results": {"transcripts": [{"transcript": "हाँ पाला पड़ा था"}]}}, ensure_ascii=False).encode()
    assert get(mod, job_id) == (200, {"status": "COMPLETED", "text": "हाँ पाला पड़ा था"})


def test_get_failed_job(voice):
    mod, aws = voice
    job_id = post(mod, {"file_id": FILE_ID})[1]["job_id"]
    aws.jobs[job_id] = {"TranscriptionJobStatus": "FAILED", "FailureReason": "bad audio"}
    assert get(mod, job_id) == (200, {"status": "FAILED", "text": None})


def test_unknown_or_foreign_job_id_is_404(voice):
    mod, _ = voice
    assert get(mod, "pg-" + "0" * 32)[0] == 404
    assert get(mod, "someone-elses-job")[0] == 404


def test_telegram_failure_and_non_ogg_are_200_fallback(voice, monkeypatch):
    mod, aws = voice
    Telegram.audio = b"ID3not-ogg"
    assert post(mod, {"file_id": FILE_ID}) == (200, {"error": "not an Ogg voice note", "fallback": True})
    monkeypatch.setenv("TELEGRAM_API_BASE", "http://127.0.0.1:1")      # nothing listening
    status, body = post(mod, {"file_id": FILE_ID})
    assert status == 200 and body["fallback"] is True and aws.started == []


def test_transcribe_start_failure_is_fallback(voice):
    mod, aws = voice

    def boom(**kw):
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "x"}}, "StartTranscriptionJob")
    aws.start_transcription_job = boom
    assert post(mod, {"file_id": FILE_ID})[1] == {"error": "transcribe start failed: ClientError", "fallback": True}


def test_auth_and_bad_input(voice):
    mod, _ = voice
    assert post(mod, {"file_id": FILE_ID}, key="wrong")[0] == 401
    assert post(mod, {"file_id": FILE_ID}, key=None)[0] == 401
    assert post(mod, {"file_id": "../../etc"})[0] == 400
    assert post(mod, {})[0] == 400
