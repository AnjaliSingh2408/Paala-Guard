"""Run from the repo root: python -m pytest lambdas/tests -q"""
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "lambdas" / name / "handler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def event_file(name):
    return json.loads((ROOT / "events" / name).read_text(encoding="utf-8"))


# ---------- telegram_webhook ----------
class FakeSQS:
    def __init__(self):
        self.sent = []

    def send_message(self, QueueUrl, MessageBody):
        self.sent.append((QueueUrl, MessageBody))


@pytest.fixture()
def webhook(monkeypatch):
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "local-test-secret")
    monkeypatch.setenv("QUEUE_URL", "https://sqs.local/queue")
    mod = load("telegram_webhook")
    mod._sqs = FakeSQS()
    return mod


def test_good_secret_queues_body_and_returns_200(webhook):
    r = webhook.handler(event_file("telegram_webhook_text.json"), None)
    assert r["statusCode"] == 200
    (url, body), = webhook._sqs.sent
    assert url == "https://sqs.local/queue" and json.loads(body)["update_id"] == 100000001


def test_wrong_or_missing_secret_is_401_and_nothing_queued(webhook):
    r = webhook.handler(event_file("telegram_webhook_bad_secret.json"), None)
    assert r["statusCode"] == 401
    ev = event_file("telegram_webhook_text.json")
    ev["headers"].pop("x-telegram-bot-api-secret-token")
    assert webhook.handler(ev, None)["statusCode"] == 401
    assert webhook._sqs.sent == []


def test_header_name_is_case_insensitive(webhook):
    ev = event_file("telegram_webhook_text.json")
    ev["headers"] = {"X-Telegram-Bot-Api-Secret-Token": "local-test-secret"}
    assert webhook.handler(ev, None)["statusCode"] == 200


def test_not_an_update_is_400(webhook):
    ev = event_file("telegram_webhook_text.json")
    ev["body"] = '{"hello": 1}'
    assert webhook.handler(ev, None)["statusCode"] == 400


# ---------- sqs_consumer ----------
class N8n(BaseHTTPRequestHandler):
    statuses = []
    received = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        N8n.received.append((self.headers.get("X-N8N-Secret"), body))
        status = N8n.statuses.pop(0) if N8n.statuses else 200
        self.send_response(status)
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture()
def consumer(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), N8n)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    N8n.statuses, N8n.received = [], []
    monkeypatch.setenv("N8N_WF1_URL", f"http://127.0.0.1:{server.server_port}/webhook/wf1-inbound")
    monkeypatch.setenv("N8N_WEBHOOK_SECRET", "local-n8n-secret")
    mod = load("sqs_consumer")
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    yield mod
    server.shutdown()


def test_delivers_with_secret_header(consumer):
    r = consumer.handler(event_file("sqs_consumer_text.json"), None)
    assert r == {"batchItemFailures": []}
    secret, body = N8n.received[0]
    assert secret == "local-n8n-secret" and json.loads(body)["message"]["text"] == "hello"


def test_retries_5xx_then_succeeds(consumer):
    N8n.statuses = [502, 500]
    assert consumer.handler(event_file("sqs_consumer_text.json"), None) == {"batchItemFailures": []}
    assert len(N8n.received) == 3


def test_gives_up_and_reports_failure(consumer):
    N8n.statuses = [500, 500, 500]
    r = consumer.handler(event_file("sqs_consumer_text.json"), None)
    assert r == {"batchItemFailures": [{"itemIdentifier": "11111111-1111-1111-1111-111111111111"}]}


def test_403_is_not_retried(consumer):
    N8n.statuses = [403]
    r = consumer.handler(event_file("sqs_consumer_text.json"), None)
    assert len(N8n.received) == 1 and r["batchItemFailures"]
