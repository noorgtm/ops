"""Pre-call research with the Parallel Task API.

A run on the top processor can take up to two hours and costs money, so:
- the run ID is saved the moment we have it, and a restart picks it back up
- a request to start a run is never retried automatically, because the first
  one may have gone through and a second would be charged too
"""

import json
import os
import threading
import time
import urllib.error
import urllib.request

API = os.environ.get("PARALLEL_API_URL", "https://api.parallel.ai").rstrip("/")

# Dollars per run and how long a run can take. From docs.parallel.ai, December 2026.
PROCESSORS = {
    "ultra8x": {"usd": 2.40, "time": "5 min to 2 hr"},
    "ultra4x": {"usd": 1.20, "time": "5 to 90 min"},
    "ultra2x": {"usd": 0.60, "time": "5 to 50 min"},
    "ultra": {"usd": 0.30, "time": "3 to 25 min"},
    "pro": {"usd": 0.10, "time": "2 to 10 min"},
    "core": {"usd": 0.025, "time": "1 to 5 min"},
    "base": {"usd": 0.01, "time": "15 sec to 3 min"},
}
GIVE_UP_AFTER = 4 * 3600


def has_key():
    return bool(os.environ.get("PARALLEL_API_KEY", "").strip())


def _request(method, path, body=None, timeout=60):
    request = urllib.request.Request(
        API + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"x-api-key": os.environ.get("PARALLEL_API_KEY", "").strip(),
                 "Content-Type": "application/json", "User-Agent": "sales-call-assistant"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _error_text(error):
    if isinstance(error, urllib.error.HTTPError):
        try:
            message = json.load(error)["error"]["message"]
        except Exception:
            message = error.reason
        hint = {401: "Check PARALLEL_API_KEY.", 402: "The Parallel account is out of credit.",
                429: "Rate limited. Try again in a minute."}.get(error.code, "")
        return f"Parallel said {error.code}: {message} {hint}".strip()
    return f"Couldn't reach Parallel: {error}"


def output_schema(framework):
    text = lambda d: {"type": "string", "description": d}
    many = lambda d: {"type": "array", "items": {"type": "string"}, "description": d}
    obj = lambda props: {"type": "object", "properties": props, "required": list(props),
                         "additionalProperties": False}
    ids = [c["id"] for c in framework["criteria"]]
    return obj({
        "summary": text("What the company does, who it sells to, and its size. Three sentences at most."),
        "icp_fit": text("Good, partial or poor fit with the seller's ideal customer profile, and why."),
        "recent_events": many("Dated events from the last 12 months that matter for this sale: funding, "
                              "launches, hiring, leadership changes. Newest first."),
        "contact": text("The contact's role, background and public priorities. Say so if nothing reliable "
                        "was found. Do not guess."),
        "likely_pains": many("Problems this company probably has that the offer solves. "
                             "Name the public evidence for each one."),
        "current_tools": many("Tools or vendors they appear to use today, with how we know."),
        "likely_objections": many("Objections this buyer is likely to raise."),
        "opener": text("One specific, true observation to open the call with."),
        "criteria": {"type": "array", "description": "One entry for each framework criterion.",
                     "items": obj({"id": {"type": "string", "enum": ids},
                                   "known": text("What public evidence suggests. Say 'Unknown' if nothing."),
                                   "ask": text("The best question to ask on the call.")})},
    })


def build_input(call, playbook):
    """What Parallel is told. Private notes are left out on purpose."""
    return {
        "task": "Research this company and contact before a sales call. Use only public sources. "
                "Separate what is confirmed from what is inferred, and say when something can't be found.",
        "prospect_company": call["company"], "prospect_website": call["website"],
        "contact_name": call["contact"], "contact_title": call["title"], "call_goal": call["goal"],
        "seller": playbook["company"], "seller_offer": playbook["offer"],
        "ideal_customer_profile": playbook["icp"],
        "framework": [{"id": c["id"], "name": c["name"], "good_answer": c["good"]}
                      for c in call["framework"]["criteria"]],
    }


class Researcher:
    def __init__(self, store, poll_seconds=20):
        self.store = store
        self.poll_seconds = poll_seconds
        self.watching = set()
        self.lock = threading.Lock()

    def start(self, call_id):
        if not has_key():
            raise ValueError("Set PARALLEL_API_KEY and restart to run research")
        processor = self.store.settings()["processor"]
        if processor not in PROCESSORS:
            raise ValueError("Pick a processor in Settings")

        def claim(call):
            if call["research"]["status"] in ("starting", "running"):
                raise ValueError("Research is already running for this call")
            call["research"] = {"status": "starting", "processor": processor, "started": time.time()}

        call = self.store.update_call(call_id, claim)
        threading.Thread(target=self._create, args=(call, processor), daemon=True).start()
        return call

    def _set(self, call_id, **changes):
        try:
            self.store.update_call(call_id, lambda c: c["research"].update(changes))
        except KeyError:
            pass                            # the call was deleted meanwhile

    def _create(self, call, processor):
        body = {
            "processor": processor,
            "input": build_input(call, self.store.playbook()),
            "task_spec": {"output_schema": {"type": "json", "json_schema": output_schema(call["framework"])}},
        }
        try:
            run = _request("POST", "/v1/tasks/runs", body)
            run_id = run["run_id"]
        except urllib.error.HTTPError as error:
            return self._set(call["id"], status="failed", error=_error_text(error))
        except Exception as error:
            return self._set(call["id"], status="failed", error=_error_text(error) +
                             ". The run may still have started, so check your Parallel dashboard before retrying.")
        self._set(call["id"], status="running", run_id=run_id)
        self.watch(call["id"], run_id)

    def resume(self):
        """After a restart, carry on with runs that were in progress."""
        for call in self.store.calls():
            research = call["research"]
            if research["status"] == "running" and has_key():
                threading.Thread(target=self.watch, args=(call["id"], research["run_id"]), daemon=True).start()
            elif research["status"] == "starting":
                self._set(call["id"], status="failed", error="The app closed while research was starting. "
                          "Check your Parallel dashboard before retrying.")

    def watch(self, call_id, run_id):
        with self.lock:
            if run_id in self.watching:
                return
            self.watching.add(run_id)
        try:
            self._watch(call_id, run_id)
        finally:
            with self.lock:
                self.watching.discard(run_id)

    def _watch(self, call_id, run_id):
        deadline = time.time() + GIVE_UP_AFTER
        while time.time() < deadline:
            try:
                run = _request("GET", f"/v1/tasks/runs/{run_id}")
                if run["status"] == "completed":
                    output = _request("GET", f"/v1/tasks/runs/{run_id}/result", timeout=120)["output"]
                    if not isinstance(output.get("content"), dict):
                        return self._set(call_id, status="failed", error="Parallel returned an unexpected format")
                    return self._set(call_id, status="done", result=output["content"],
                                     basis=output.get("basis") or [], finished=time.time())
                if run["status"] in ("failed", "cancelled", "action_required"):
                    detail = (run.get("error") or {}).get("message", "")
                    return self._set(call_id, status="failed", error=f"Run {run['status']}. {detail}".strip())
            except urllib.error.HTTPError as error:
                if error.code in (401, 403, 404):
                    return self._set(call_id, status="failed", error=_error_text(error))
            except Exception:
                pass                        # network blip: reading again is free
            time.sleep(self.poll_seconds)
        self._set(call_id, status="failed", error=f"No result after 4 hours. Run ID: {run_id}")
