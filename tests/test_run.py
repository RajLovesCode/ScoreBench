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
        if self.path.endswith("/messages"):                  # anthropic
            if Fake.mode == "credits":
                return self.send(400, {"type": "error", "error": {"type": "invalid_request_error",
                                 "message": "Your credit balance is too low to access the Anthropic API."}})
            return self.send(200, {"content": [{"type": "text", "text": '{"parts": {}}'}],
                                   "stop_reason": "max_tokens", "usage": {"output_tokens": 64000}})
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
    run.ANTHROPIC_API = f"http://127.0.0.1:{srv.server_port}/v1"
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


# ------------------------------------------------------- statuses and paid models ---
def rec(iid, model="m", error=None, truncated=False, raw="x", usage=None):
    return {"id": iid, "model": model, "raw": "" if error else raw, "error": error,
            "truncated": truncated, "usage": usage or {}}


MOCK_RECORDS = [
    rec("a", raw="first", usage={"completion_tokens": 10}),
    rec("a", error="HTTP 502"),                                   # later error: success still wins
    rec("b", truncated=True, usage={"output_tokens": 64000}),
    rec("c", error="network: offline"), rec("c", error="HTTP 500"),
    rec("d", error="HTTP 502"), rec("d", raw="second", usage={"completion_tokens": 7}),
    rec("e", raw="old"), rec("e", truncated=True),                # latest success is cut off
]


def test_answers_csv_status(tmp_path):
    import csv
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "m.jsonl").write_text("".join(json.dumps(r) + "\n" for r in MOCK_RECORDS))
    out, n = run.write_answers_csv("x", raw_dir=raw, out=tmp_path / "answers.csv")
    rows = {r["id"]: r for r in csv.DictReader(open(out))}
    assert list(rows["a"]) == ["id", "model", "status", "out_tokens", "raw"] and n == 5
    assert (rows["a"]["status"], rows["a"]["raw"], rows["a"]["out_tokens"]) == ("answered", "first", "10")
    assert (rows["b"]["status"], rows["b"]["out_tokens"]) == ("cut_off", "64000")
    assert (rows["c"]["status"], rows["c"]["out_tokens"], rows["c"]["raw"]) == ("no_reply", "", "")
    assert (rows["d"]["status"], rows["d"]["raw"]) == ("answered", "second")
    assert rows["e"]["status"] == "cut_off"


def test_redo_unfinished_picks_items():
    prompts = [(i, "p") for i in "abcdef"]
    assert [p[0] for p in run.todo_items(prompts, MOCK_RECORDS)] == ["c", "f"]
    assert [p[0] for p in run.todo_items(prompts, MOCK_RECORDS, redo_unfinished=True)] == ["b", "c", "e", "f"]


def test_paid_models_need_flag():
    import pytest
    cfg = json.load(open(ROOT / "models.json"))["models"]
    fable = next(m for m in cfg if m["name"] == "fable-5.2")
    assert fable["paid"] and fable["enabled"] is False and fable["provider"] == "anthropic"
    assert all(m.get("max_tokens") == 64000 for m in cfg)
    paid_or = {"name": "paid-or", "provider": "openrouter", "model": "x/y", "max_tokens": 64000}
    for m in (fable, paid_or):
        with pytest.raises(SystemExit):
            run.select_models([m], [m["name"]])
        assert run.select_models([m], [m["name"]], allow_paid=True) == [m]
    with pytest.raises(SystemExit):                                    # "paid": true wins over :free
        run.select_models([{**MODEL, "paid": True}], ["fake"])
    assert run.select_models([MODEL], ["fake"]) == [MODEL]
    assert "fable-5.2" not in [m["name"] for m in run.select_models(cfg, None, allow_paid=True)]


ANTHROPIC = {"name": "fake-claude", "provider": "anthropic", "model": "claude-x", "effort": "high",
             "max_tokens": 64000, "paid": True}


def test_anthropic_records_and_credits(tmp=ROOT / "results" / "raw" / "orchestration" / "fake-claude.jsonl"):
    serve()
    tmp.unlink(missing_ok=True)
    CALLS.clear()
    Fake.mode = "credits"
    stats = {}
    run.run_model(ANTHROPIC, "orchestration", PROMPTS, 2, 10, 3, stats_out=stats)
    assert len(CALLS) <= 2 and stats["credits_out"] == ["fake-claude"]     # no retries
    assert not tmp.exists() or tmp.read_text() == ""
    Fake.mode = "ok"
    run.run_model(ANTHROPIC, "orchestration", PROMPTS, 1, 10, 1)
    r = json.loads(tmp.read_text().splitlines()[0])
    assert r["stop"] == "max_tokens" and r["truncated"] and run.out_tokens(r["usage"]) == 64000
    assert CALLS[-1]["output_config"] == {"effort": "high"} and CALLS[-1]["max_tokens"] == 64000
    tmp.unlink()


if __name__ == "__main__":
    import inspect, tempfile
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            if "tmp_path" in inspect.signature(fn).parameters:
                with tempfile.TemporaryDirectory() as d:
                    fn(Path(d))
            else:
                fn()
            print("ok", name)
