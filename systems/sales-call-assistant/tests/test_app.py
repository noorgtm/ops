"""Run with: python3 -m unittest discover -s tests

No keys, no internet and no AI needed. Parallel and the model server are
replaced by a small local server that answers in the same shape.
"""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app as app_module
from assistant import live, research, scoring
from assistant.store import clean_framework


def wait_for(check, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("Timed out")


class Fake(BaseHTTPRequestHandler):
    """Plays both Parallel and an OpenAI-compatible model server."""
    seen, statuses, answer, create_error = [], [], {}, None

    def reply(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.seen.append((self.path, dict(self.headers), body))
        if self.path.endswith("/chat/completions"):
            return self.reply(200, {"choices": [{"message": {"content": json.dumps(Fake.answer)}}]})
        if Fake.create_error:
            return self.reply(Fake.create_error, {"type": "error", "error": {"ref_id": "x", "message": "No credit"}})
        self.reply(202, {"run_id": "trun_1", "status": "queued"})

    def do_GET(self):
        if self.path.endswith("/result"):
            return self.reply(200, {"run": {"status": "completed"}, "output": {
                "type": "json", "content": {"summary": "Found"}, "basis": [{"field": "summary", "citations": []}]}})
        self.reply(200, {"run_id": "trun_1", "status": Fake.statuses.pop(0) if Fake.statuses else "completed"})

    def log_message(self, *args):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.fake.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.fake.server_close)
        self.addCleanup(self.fake.shutdown)
        Fake.seen, Fake.statuses, Fake.answer, Fake.create_error = [], [], {}, None
        url = f"http://127.0.0.1:{self.fake.server_port}"
        for patch in (mock.patch.object(research, "API", url),
                      mock.patch.dict(os.environ, {"PARALLEL_API_KEY": ""})):
            patch.start()
            self.addCleanup(patch.stop)
        self.app = app_module.App(self.folder.name)
        self.app.researcher.poll_seconds = 0.02
        self.app.store.save_playbook(json.loads((app_module.HERE / "sample_data/playbook.json").read_text()))
        self.url = url

    def use_model(self):
        self.app.store.save_settings({"provider": "openai", "openai_url": self.url, "openai_model": "test"})

    def settle(self, cid):
        wait_for(lambda: not self.app.analyser.is_busy(cid))
        return self.app.view(self.app.store.call(cid))

    def new(self, **details):
        return self.app.new_call({"company": "Fernhill", **details})["id"]


class Scoring(Base):
    def test_weights_decide_the_score(self):
        cid = self.new()
        view = self.app.change(cid, lambda c: scoring.set_check(c, "pain", 3))
        total = sum(c["weight"] for c in view["framework"]["criteria"])
        self.assertEqual(view["score"]["total"], round(100 * 3 / total))
        self.assertEqual(view["score"]["covered"], 1)
        self.assertNotIn("pain", view["score"]["gaps"])

    def test_biggest_gap_comes_first(self):
        view = self.app.view(self.app.store.call(self.new()))
        weights = {c["id"]: c["weight"] for c in view["framework"]["criteria"]}
        order = [weights[g] for g in view["score"]["gaps"]]
        self.assertEqual(order, sorted(order, reverse=True))

    def test_quote_must_come_from_the_prospect(self):
        turns = [{"speaker": "rep", "text": "Does it cost 4,000 a month?"},
                 {"speaker": "prospect", "text": "It costs us about 900 a month. Yes, really."}]
        self.assertTrue(scoring.quote_is_real("costs us about 900 a month", turns))
        self.assertFalse(scoring.quote_is_real("cost 4,000 a month", turns))
        self.assertFalse(scoring.quote_is_real("Yes", turns))
        self.assertFalse(scoring.quote_is_real("", turns))

    def test_numbers_we_never_gave_are_flagged(self):
        self.assertEqual(scoring.unknown_numbers("We save 30% for $1,200.", ["Costs $1200 a month"]), ["30"])


class Live(Base):
    def test_demo_runs_without_ai(self):
        cid = self.app.load_demo()
        view = self.settle(cid)
        self.assertGreater(view["score"]["total"], 0)
        self.assertEqual(view["coach"]["objection"]["name"], "Drivers won't use it")
        self.assertIn("economic-buyer", view["score"]["gaps"])
        self.assertEqual(view["research"]["status"], "done")

    def test_newest_objection_is_shown(self):
        cid = self.app.load_demo()
        self.app.append(cid, [("prospect", "It also sounds expensive.")])
        self.assertEqual(self.settle(cid)["coach"]["objection"]["name"], "Too expensive")

    def test_model_cannot_tick_a_box_without_a_real_quote(self):
        self.use_model()
        Fake.answer = {"criteria": [{"id": "pain", "score": 3, "evidence": "we are losing everything", "gap": ""},
                                    {"id": "metrics", "score": 2, "evidence": "about 3 hours a day", "gap": "cost"},
                                    {"id": "made-up", "score": 3, "evidence": "about 3 hours a day"}],
                       "say_next": "We cut that by 80%.", "ask_next": "Who signs off?", "objection": 99}
        cid = self.new()
        self.app.append(cid, [("prospect", "It takes about 3 hours a day.")])
        view = self.settle(cid)
        scores = {r["id"]: r["score"] for r in view["score"]["rows"]}
        self.assertEqual((scores["pain"], scores["metrics"]), (0, 2))
        self.assertNotIn("made-up", view["checks"])
        self.assertEqual(view["coach"]["check_numbers"], ["80"])
        self.assertIsNone(view["coach"]["objection"])

    def test_your_own_tick_always_wins(self):
        self.use_model()
        Fake.answer = {"criteria": [{"id": "metrics", "score": 1, "evidence": "about 3 hours a day"}]}
        cid = self.new()
        self.app.change(cid, lambda c: scoring.set_check(c, "metrics", 3))
        self.app.append(cid, [("prospect", "It takes about 3 hours a day.")])
        self.assertEqual(self.settle(cid)["checks"]["metrics"]["score"], 3)
        self.app.change(cid, lambda c: scoring.set_check(c, "metrics", None))
        self.app.append(cid, [("prospect", "Every day.")])
        self.assertEqual(self.settle(cid)["checks"]["metrics"]["score"], 1)

    def test_private_notes_are_never_sent(self):
        self.use_model()
        cid = self.new()
        self.app.append(cid, [("prospect", "Tell me about price.")])
        self.settle(cid)
        self.app.review(cid)
        with mock.patch.dict(os.environ, {"PARALLEL_API_KEY": "test"}):
            self.app.researcher.start(cid)
            wait_for(lambda: self.app.store.call(cid)["research"]["status"] == "done")
        self.assertEqual(len(Fake.seen), 3)
        self.assertNotIn("Only offer it if they ask twice", json.dumps([s[2] for s in Fake.seen]))

    def test_falls_back_when_the_model_is_down(self):
        self.app.store.save_settings({"provider": "openai", "openai_url": "http://127.0.0.1:1", "openai_model": "x"})
        cid = self.new()
        self.app.append(cid, [("prospect", "We do it by hand and it's a problem.")])
        view = self.settle(cid)
        self.assertEqual(view["checks"]["pain"]["score"], 2)
        self.assertIn("phrase matching", view["coach"]["warning"])

    def test_changing_the_framework_keeps_matching_scores(self):
        cid = self.new()
        self.app.change(cid, lambda c: scoring.set_check(c, "champion", 3))
        view = self.app.set_framework(cid, self.app.store.frameworks()["meddpicc"])
        self.assertEqual(view["score"]["count"], 8)
        self.assertEqual({r["id"]: r["score"] for r in view["score"]["rows"]}["champion"], 3)

    def test_framework_checks(self):
        self.assertRaises(ValueError, clean_framework, {"name": "Empty", "criteria": []})
        made = clean_framework({"name": "Mine", "criteria": [{"name": "Fit"}, {"name": "Fit", "weight": 99}]})
        self.assertEqual(len({c["id"] for c in made["criteria"]}), 2)
        self.assertEqual(made["criteria"][1]["weight"], 10)

    def test_pasted_transcript(self):
        self.assertEqual(live.parse_transcript("Me: Hi\nThem: Hello\nthere"), [("rep", "Hi"), ("prospect", "Hello there")])
        self.assertRaises(ValueError, live.parse_transcript, "no speaker")

    def test_export(self):
        cid = self.app.load_demo()
        self.settle(cid)
        text = live.export_markdown(self.app.store.call(cid))
        self.assertIn("MEDDIC score:", text)
        self.assertIn("Still to ask:", text)


class Research(Base):
    def test_starts_by_itself_on_the_top_processor(self):
        Fake.statuses = ["queued", "running", "completed"]
        with mock.patch.dict(os.environ, {"PARALLEL_API_KEY": "test"}):
            cid = self.new(website="fernhill.example.com")
            done = wait_for(lambda: (r := self.app.store.call(cid)["research"])["status"] == "done" and r)
        self.assertEqual(done["result"], {"summary": "Found"})
        path, headers, body = Fake.seen[0]
        self.assertEqual((path, body["processor"], len(Fake.seen)), ("/v1/tasks/runs", "ultra8x", 1))
        self.assertEqual({k.lower(): v for k, v in headers.items()}["x-api-key"], "test")
        self.assertEqual(body["task_spec"]["output_schema"]["type"], "json")

    def test_no_key_means_no_run(self):
        self.assertEqual(self.app.store.call(self.new())["research"]["status"], "none")
        self.assertEqual(Fake.seen, [])

    def test_error_is_shown_and_not_retried(self):
        Fake.create_error = 402
        with mock.patch.dict(os.environ, {"PARALLEL_API_KEY": "test"}):
            cid = self.new()
            failed = wait_for(lambda: (r := self.app.store.call(cid)["research"])["status"] == "failed" and r)
        self.assertIn("out of credit", failed["error"])
        self.assertEqual(len(Fake.seen), 1)

    def test_second_click_does_not_pay_twice(self):
        cid = self.new()
        self.app.store.update_call(cid, lambda c: c.update(research={"status": "running", "run_id": "trun_1"}))
        with mock.patch.dict(os.environ, {"PARALLEL_API_KEY": "test"}):
            self.assertRaises(ValueError, self.app.researcher.start, cid)

    def test_picks_up_a_run_after_a_restart(self):
        cid = self.new()
        self.app.store.update_call(cid, lambda c: c.update(research={"status": "running", "run_id": "trun_1"}))
        with mock.patch.dict(os.environ, {"PARALLEL_API_KEY": "test"}):
            again = app_module.App(self.folder.name)
            again.researcher.resume()
            wait_for(lambda: again.store.call(cid)["research"]["status"] == "done")
        self.assertEqual(Fake.seen, [])


class Server(Base):
    def setUp(self):
        super().setUp()
        self.server = app_module.serve(self.app, 0)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def fetch(self, path, method="GET", body=None, **headers):
        request = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}", method=method,
                                         data=json.dumps(body).encode() if body is not None else None, headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def test_page_and_api(self):
        self.assertIn("Sales call assistant", self.fetch("/")[1])
        status, text = self.fetch("/api/calls", "POST", {"company": "Fernhill"})
        self.assertEqual(status, 200)
        cid = json.loads(text)["id"]
        self.assertEqual(self.fetch(f"/api/calls/{cid}/step", "POST", {"step": "s0", "done": True})[0], 200)
        self.assertEqual(self.fetch(f"/api/calls/{cid}", "DELETE")[0], 200)
        self.assertEqual(self.fetch(f"/api/calls/{cid}")[0], 404)

    def test_other_websites_are_refused(self):
        self.assertEqual(self.fetch("/api/state", Origin="https://example.com")[0], 403)
        self.assertEqual(self.fetch("/api/state", Host="example.com")[0], 403)

    def test_bad_requests(self):
        self.assertEqual(self.fetch("/api/calls", "POST", {})[0], 400)
        self.assertEqual(self.fetch("/api/calls/..%2f..%2fsettings")[0], 404)


if __name__ == "__main__":
    unittest.main()
