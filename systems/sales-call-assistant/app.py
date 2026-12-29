#!/usr/bin/env python3
"""Sales call assistant.

    python3 app.py           start with your own data
    python3 app.py --demo    start with a made-up seller, prospect and call

Runs on your own computer at http://localhost:8765. Needs Python 3.10 or newer.
"""

import argparse
import json
import re
import shutil
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from assistant import ai, live, research, scoring, transcribe
from assistant.store import HERE, Store, clean_framework

PAGES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/audio.js": ("audio.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
MAX_BODY = 8_000_000


class App:
    def __init__(self, root):
        self.store = Store(root)
        self.analyser = live.Analyser(self.store)
        self.researcher = research.Researcher(self.store)

    def view(self, call):
        return {**call, "score": scoring.score_call(call), "thinking": self.analyser.is_busy(call["id"])}

    def state(self):
        settings = self.store.settings()
        return {
            "playbook": self.store.playbook(), "settings": settings,
            "frameworks": self.store.frameworks(), "processors": research.PROCESSORS,
            "ready": {"research": research.has_key(), "audio": transcribe.installed(), **ai.available(settings)},
            "calls": [{**{k: c[k] for k in ("id", "company", "contact", "title", "created")},
                       "framework": c["framework"]["name"], "score": scoring.score_call(c)["total"],
                       "research": c["research"]["status"], "turns": len(c["turns"])} for c in self.store.calls()],
        }

    # actions on one call

    def change(self, call_id, change):
        return self.view(self.store.update_call(call_id, change))

    def new_call(self, body):
        if not str(body.get("company", "")).strip():
            raise ValueError("Add the company name")
        call = self.store.new_call(body)
        if self.store.settings()["auto_research"] and research.has_key():
            call = self.researcher.start(call["id"])
        return self.view(call)

    def add_turns(self, call_id, body):
        if "transcript" in body:
            turns = live.parse_transcript(body["transcript"])
        else:
            turns = [(body.get("speaker"), str(body.get("text", "")).strip())]
        return self.append(call_id, turns)

    def append(self, call_id, turns):
        turns = [(s, t) for s, t in turns if t]
        if any(s not in ("rep", "prospect") for s, _ in turns):
            raise ValueError("The speaker must be 'rep' or 'prospect'")

        def add(call):
            for speaker, text in turns:
                call["turns"].append({"speaker": speaker, "text": text})
        call = self.store.update_call(call_id, add)
        if turns:
            self.analyser.trigger(call_id)
        return self.view(call)

    def set_step(self, call_id, body):
        def change(call):
            for step in call["steps"]:
                if step["id"] == body.get("step"):
                    step.update(done=bool(body.get("done")), by="you")
        return self.change(call_id, change)

    def set_framework(self, call_id, body):
        """Swap or edit the framework mid-call. Scores stay with any criterion that is still there."""
        framework = clean_framework(body)
        view = self.change(call_id, lambda c: c.update(framework=framework))
        if view["turns"]:
            self.analyser.trigger(call_id)
        return view

    def review(self, call_id):
        call = self.store.call(call_id)
        notes = live.review(call, self.store.playbook(), self.store.settings())
        return self.change(call_id, lambda c: c.update(review=notes))

    def audio(self, call_id, speaker, pcm):
        call, playbook = self.store.call(call_id), self.store.playbook()
        if speaker not in ("rep", "prospect"):
            raise ValueError("The speaker must be 'rep' or 'prospect'")
        hint = ", ".join(x for x in (playbook["company"], call["company"], call["contact"]) if x)
        text = transcribe.transcribe(pcm, hint)
        return self.append(call_id, [(speaker, text)]) if text else self.view(call)

    def load_demo(self):
        read = lambda name: json.loads((HERE / "sample_data" / name).read_text(encoding="utf-8"))
        sample = read("call.json")
        self.store.save_playbook(read("playbook.json"))
        call = self.store.new_call(sample["details"])
        self.store.update_call(call["id"], lambda c: c.update(research=sample["research"]))
        self.add_turns(call["id"], {"transcript": sample["transcript"]})
        return call["id"]

    # routes

    def handle(self, method, path, query, body):
        s = self.store
        fixed = {
            ("GET", "/api/state"): self.state,
            ("PUT", "/api/playbook"): lambda: s.save_playbook(body),
            ("PUT", "/api/settings"): lambda: s.save_settings(body),
            ("PUT", "/api/frameworks"): lambda: s.save_framework(body),
            ("POST", "/api/calls"): lambda: self.new_call(body),
        }
        if (method, path) in fixed:
            return fixed[method, path]()
        match = re.fullmatch(r"/api/calls/([a-z0-9_-]+)(?:/([a-z]+))?", path)
        if not match:
            raise KeyError("Not found")
        cid, action = match.groups()
        actions = {
            ("GET", None): lambda: self.view(s.call(cid)),
            ("DELETE", None): lambda: s.delete_call(cid) or {},
            ("POST", "turns"): lambda: self.add_turns(cid, body),
            ("POST", "audio"): lambda: self.audio(cid, query.get("speaker", [""])[0], body),
            ("POST", "check"): lambda: self.change(
                cid, lambda c: scoring.set_check(c, body.get("criterion"), body.get("score"))),
            ("POST", "step"): lambda: self.set_step(cid, body),
            ("PUT", "framework"): lambda: self.set_framework(cid, body),
            ("POST", "research"): lambda: self.view(self.researcher.start(cid)),
            ("POST", "review"): lambda: self.review(cid),
            ("GET", "export"): lambda: live.export_markdown(s.call(cid)),
        }
        if (method, action) not in actions:
            raise KeyError("Not found")
        return actions[method, action]()


def make_handler(app, port):
    hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, content, kind="application/json"):
            data = content if isinstance(content, bytes) else content.encode()
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def run(self):
            # Only this computer's own page may use the API. Without these checks,
            # any website open in the same browser could read your calls.
            origin = self.headers.get("Origin")
            if self.headers.get("Host") not in hosts or (origin and urlsplit(origin).netloc not in hosts):
                return self.reply(403, '{"error": "Open the app at localhost"}')
            url = urlsplit(self.path)
            if self.command == "GET" and url.path in PAGES:
                name, kind = PAGES[url.path]
                return self.reply(200, (HERE / "web" / name).read_bytes(), kind)
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if size > MAX_BODY:
                    return self.reply(413, '{"error": "Too large"}')
                body = self.rfile.read(size)
                if not url.path.endswith("/audio"):
                    body = json.loads(body or b"{}")
                    if not isinstance(body, dict):
                        raise ValueError("Expected a JSON object")
                result = app.handle(self.command, url.path, parse_qs(url.query), body)
                if isinstance(result, str):
                    return self.reply(200, result, "text/markdown")
                self.reply(200, json.dumps(result, ensure_ascii=False))
            except KeyError as error:
                self.reply(404, json.dumps({"error": str(error.args[0])}))
            except (ValueError, TypeError, AttributeError) as error:
                self.reply(400, json.dumps({"error": str(error)}))
            except Exception as error:
                print(f"{self.command} {url.path} failed: {error!r}")
                self.reply(500, json.dumps({"error": f"Something went wrong: {error}"}))

        do_GET = do_POST = do_PUT = do_DELETE = run

        def log_message(self, *args):
            pass

    return Handler


def serve(app, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
    server.RequestHandlerClass = make_handler(app, server.server_port)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description="Sales call assistant")
    parser.add_argument("--demo", action="store_true", help="use made-up data in a temporary folder")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    root = tempfile.mkdtemp(prefix="sales-call-demo-") if args.demo else HERE / "data"
    app = App(root)
    server = serve(app, args.port)
    url = f"http://localhost:{server.server_port}/"
    if args.demo:
        url += f"#call/{app.load_demo()}"
    else:
        app.researcher.resume()
    print(f"Sales call assistant: {url}\nPress Ctrl+C to stop.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if args.demo:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
