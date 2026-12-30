"""Check phone numbers with Trestle, through the Databar API.

Every lookup costs credits, so:
- a number checked in the last 30 days is read from disk
- the task ID is saved the moment we have it, and the next run picks it back up
- a request that starts a lookup is never retried automatically, because the
  first one may have gone through and a second would be charged too
"""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

API = os.environ.get("DATABAR_API_URL", "https://api.databar.ai/v1").rstrip("/")
BATCH = 100
KEEP_DAYS = 30
FIELDS = {"is_valid", "activity_score", "line_type"}


class DatabarError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def _request(method, path, body=None):
    key = os.environ.get("DATABAR_API_KEY", "").strip()
    if not key:
        raise DatabarError("Set DATABAR_API_KEY first")
    request = urllib.request.Request(
        API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"x-apikey": key, "Content-Type": "application/json", "User-Agent": "connect-rate-optimizer"})
    tries = 3 if method == "GET" else 1
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if attempt < tries - 1 and (error.code == 429 or error.code >= 500):
                time.sleep(2 ** attempt)
                continue
            hint = {401: "Check DATABAR_API_KEY.", 406: "The account is out of credits, or at its plan limit.",
                    403: "API access needs a paid Databar plan."}.get(error.code, "")
            detail = error.read().decode("utf-8", "replace")[:300]
            raise DatabarError(f"Databar said {error.code}: {detail} {hint}".strip(), error.code)
        except (OSError, ValueError) as error:
            if attempt < tries - 1:
                time.sleep(2 ** attempt)
                continue
            extra = "" if method == "GET" else " The lookup may still have started. Check Databar before running again."
            raise DatabarError(f"Couldn't reach Databar: {error}.{extra}")


def find_check():
    """Find Trestle's phone check in the Databar catalog, its price and its input name."""
    chosen = os.environ.get("DATABAR_ENRICHMENT_ID", "").strip()
    if not chosen:
        found = _request("GET", "/enrichments/?" + urllib.parse.urlencode({"q": "trestle"}))
        items = found.get("items", []) if isinstance(found, dict) else found
        matches = [e for e in items if "trestle" in f"{e['name']} {e.get('data_source')}".lower()
                   and re.search(r"(?i)(verif|validat).*phone|phone.*(verif|validat)", e["name"])]
        if len(matches) != 1:
            names = "; ".join(f"{e['id']} {e['name']}" for e in items) or "nothing"
            raise DatabarError(f"Couldn't pick the Trestle phone check. Databar listed: {names}. "
                               "Set DATABAR_ENRICHMENT_ID to the right one.")
        chosen = matches[0]["id"]
    check = _request("GET", f"/enrichments/{chosen}")
    params = check.get("params") or []
    phone = [p["name"] for p in params if "phone" in p["name"].lower()]
    needed = [p["name"] for p in params if p.get("is_required")]
    name = phone[0] if phone else needed[0] if len(needed) == 1 else None
    if not name or set(needed) - {name}:
        raise DatabarError(f"Don't know how to fill in this check. It needs: {', '.join(needed) or 'nothing listed'}")
    return {"id": check["id"], "name": check["name"], "param": name, "credits": float(check.get("price") or 0)}


def balance():
    """Credits left, or None if Databar doesn't say."""
    try:
        return float(_request("GET", "/user/me")["balance"])
    except (DatabarError, KeyError, TypeError, ValueError):
        return None


def read(result):
    """Turn one result into plain fields. Returns None for a miss, raises if the shape is new to us."""
    if isinstance(result, list):
        result = result[0] if result else None
    if not result:
        return None
    if not isinstance(result, dict):
        raise DatabarError(f"Expected fields from Databar and got: {str(result)[:100]}")
    flat = {re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_"): value for key, value in result.items()}
    if not FIELDS <= set(flat):
        raise DatabarError(f"Databar's answer is missing {', '.join(sorted(FIELDS - set(flat)))}. "
                           f"It has: {', '.join(sorted(flat))}")
    valid, score = flat["is_valid"], flat["activity_score"]
    if isinstance(valid, str):
        valid = {"true": True, "false": False}.get(valid.strip().lower())
    return {"is_valid": valid, "activity_score": None if score in (None, "") else int(float(score)),
            "line_type": flat["line_type"] or "", "carrier": flat.get("carrier") or ""}


class Checker:
    def __init__(self, folder, wait=3, give_up_after=1800):
        self.folder, self.wait, self.give_up_after = Path(folder), wait, give_up_after
        self.folder.mkdir(parents=True, exist_ok=True)
        self.saved = self._load("lookups.json", {})
        self.pending = self._load("pending.json", [])

    def _load(self, name, empty):
        path = self.folder / name
        try:
            return json.loads(path.read_text()) if path.exists() else empty
        except ValueError:
            raise DatabarError(f"{path} is damaged. Move it somewhere else and run again.")

    def _save(self, name, value):
        temporary = self.folder / (name + ".tmp")
        temporary.write_text(json.dumps(value, indent=1))
        temporary.replace(self.folder / name)

    def known(self, phones):
        oldest = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        return {p: self.saved[p]["result"] for p in phones
                if p in self.saved and self.saved[p]["checked"] >= oldest}

    def to_buy(self, phones):
        waiting = {p for task in self.pending for p in task["phones"]}
        known = self.known(phones)
        return [p for p in phones if p not in known and p not in waiting]

    def resume(self):
        """Collect lookups already paid for."""
        for task in list(self.pending):
            self._collect(task)

    def run(self, phones, check):
        self.resume()
        todo = self.to_buy(phones)
        for start in range(0, len(todo), BATCH):
            batch = todo[start:start + BATCH]
            reply = _request("POST", f"/enrichments/{check['id']}/bulk-run",
                             {"params": [{check["param"]: phone} for phone in batch]})
            if not reply.get("task_id"):
                raise DatabarError("Databar didn't return a task ID. Check your account before running again.")
            task = {"id": reply["task_id"], "phones": batch}
            self.pending.append(task)
            self._save("pending.json", self.pending)
            self._collect(task)
        return self.known(phones)

    def _drop(self, task):
        self.pending.remove(task)
        self._save("pending.json", self.pending)

    def _collect(self, task):
        end = time.time() + self.give_up_after
        while True:
            try:
                reply = _request("GET", f"/tasks/{task['id']}")
            except DatabarError as error:
                if error.code in (404, 410):
                    self._drop(task)
                    raise DatabarError("Databar no longer has the results of an earlier run. It keeps them for "
                                       "24 hours. Run again to check those numbers, which costs credits again.")
                raise
            status = str(reply.get("status", "")).lower()
            if status not in ("processing", "no_data"):
                break
            if time.time() > end:
                raise DatabarError("Databar is still working. Run the same command later to collect the results.")
            time.sleep(self.wait)
        if status == "failed" and reply.get("error_code") == "no_data":
            reply["data"] = [None] * len(task["phones"])
        elif status not in ("completed", "partially_completed"):
            self._drop(task)
            raise DatabarError(f"The lookup ended as '{status}': {reply.get('error') or 'no reason given'}")
        data = reply.get("data")
        if not isinstance(data, list) or len(data) != len(task["phones"]):
            raise DatabarError("Databar's results don't line up with the numbers sent, so none were used")
        results, unread = [], None
        for row in data:
            try:
                results.append(read(row))
            except (DatabarError, ValueError) as error:
                results.append(None)
                unread = error
        if unread and not any(results):
            raise DatabarError(f"Couldn't read any of the results. {unread}")
        for phone, result in zip(task["phones"], results):
            if result:
                self.saved[phone] = {"checked": date.today().isoformat(), "result": result}
        self._save("lookups.json", self.saved)
        self._drop(task)
