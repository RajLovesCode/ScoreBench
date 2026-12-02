"""Tests for the free-model runner, against a fake OpenRouter server."""
import json, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scorebench import run

PROMPTS = run.load_prompts("orchestration")
CALLS = []


class Fake(BaseHTTPRequestHandler):
    mode = "ok"

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        CALLS.append(body)
        if Fake.mode == "minute" and len(CALLS) == 1:
            return self.send(429, {"error": {"code": 429}}, {"X-RateLimit-Reset": str(int((run.time.time() + 1) * 1000))})
        if Fake.mode == "daily":
            return self.send(429, {"error": {"code": 429}}, {"X-RateLimit-Reset": str(int((run.time.time() + 36000) * 1000))})
        self.send(200, {"choices": [{"message": {"content": '{"parts": {}}'}, "finish_reason": "stop"}],
                        "usage": {"completion_tokens": 5}})

    def do_GET(self):
        self.send(200, {"data": {"free_model_daily_requests": 42, "usage": 0}})

    def send(self, code, obj, headers=()):
        self.send_response(code)
        for k, v in dict(headers).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode())


def serve():
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    run.API = f"http://127.0.0.1:{srv.server_port}"
    run.MIN_GAP = 0
    return srv


MODEL = {"name": "fake", "provider": "openrouter", "model": "x/y:free", "effort": "high", "max_tokens": 100}


def test_request_shape_and_minute_limit():
    serve()
    CALLS.clear()
    Fake.mode = "minute"
    text, usage, finish, _ = run.call_openrouter(MODEL, "hi", "k", 10)
    assert text == '{"parts": {}}' and finish == "stop"
    assert len(CALLS) == 2                                   # waited out the 429, then retried
    assert CALLS[0]["reasoning"] == {"effort": "high"} and CALLS[0]["max_tokens"] == 100


def test_daily_limit_stops(tmp=ROOT / "results" / "raw" / "orchestration" / "fake.jsonl"):
    serve()
    Fake.mode = "daily"
    tmp.unlink(missing_ok=True)
    stopped = run.run_model(MODEL, "orchestration", PROMPTS, 2, 10, 3)
    assert stopped and (not tmp.exists() or tmp.read_text() == "")   # nothing recorded, so it resumes later
    Fake.mode = "ok"
    run.run_model(MODEL, "orchestration", PROMPTS, 2, 10, 3)
    assert len(tmp.read_text().splitlines()) == 3
    run.run_model(MODEL, "orchestration", PROMPTS, 2, 10, 3)     # resume: nothing new
    assert len(tmp.read_text().splitlines()) == 3
    tmp.unlink()


def test_quota(capsys=None):
    serve()
    run.quota("k")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
