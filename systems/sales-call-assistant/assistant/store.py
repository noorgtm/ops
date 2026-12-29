"""Saves everything as plain JSON files in data/, which git ignores."""

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
ID = re.compile(r"^[a-z0-9_-]{1,60}$")

DEFAULT_SETTINGS = {
    "provider": "rules",               # rules | claude | openai
    "live_model": "haiku",
    "review_model": "sonnet",
    "openai_url": "http://localhost:11434/v1",
    "openai_model": "",
    "framework": "meddic",
    "auto_research": True,
    "processor": "ultra8x",
}

EMPTY_PLAYBOOK = {
    "company": "", "offer": "", "icp": "", "voice": "", "proof": "",
    "private_notes": "",
    "objections": [],                  # {"name", "triggers": [], "response"}
    "script": [],                      # {"stage", "say"}
}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40] or "item"


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.lock = threading.RLock()
        (self.root / "calls").mkdir(parents=True, exist_ok=True)
        (self.root / "frameworks").mkdir(exist_ok=True)

    # files

    def _read(self, path, default=None):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default

    def _write(self, path, value):
        path = Path(path)
        tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
        tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def _call_path(self, call_id):
        if not ID.match(call_id or ""):
            raise KeyError("No such call")
        return self.root / "calls" / f"{call_id}.json"

    # settings and playbook

    def settings(self):
        return {**DEFAULT_SETTINGS, **(self._read(self.root / "settings.json") or {})}

    def save_settings(self, changes):
        with self.lock:
            merged = self.settings()
            merged.update({k: v for k, v in changes.items() if k in DEFAULT_SETTINGS})
            self._write(self.root / "settings.json", merged)
            return merged

    def playbook(self):
        return {**EMPTY_PLAYBOOK, **(self._read(self.root / "playbook.json") or {})}

    def save_playbook(self, value):
        clean = {k: value.get(k, default) for k, default in EMPTY_PLAYBOOK.items()}
        clean["objections"] = [o for o in clean["objections"] if o.get("name")]
        clean["script"] = [s for s in clean["script"] if s.get("stage")]
        with self.lock:
            self._write(self.root / "playbook.json", clean)
        return clean

    # frameworks: built-in ones, with your saved versions on top

    def frameworks(self):
        found = {}
        for folder in (HERE / "frameworks", self.root / "frameworks"):
            for path in sorted(folder.glob("*.json")):
                item = self._read(path)
                found[item["id"]] = item
        return found

    def save_framework(self, value):
        clean = clean_framework(value)
        with self.lock:
            self._write(self.root / "frameworks" / f"{clean['id']}.json", clean)
        return clean

    # calls

    def calls(self):
        rows = [self._read(p) for p in (self.root / "calls").glob("*.json")]
        return sorted((r for r in rows if r), key=lambda c: c["created"], reverse=True)

    def call(self, call_id):
        found = self._read(self._call_path(call_id))
        if found is None:
            raise KeyError("No such call")
        return found

    def new_call(self, details):
        settings, playbook = self.settings(), self.playbook()
        frameworks = self.frameworks()
        framework = frameworks.get(details.get("framework")) or frameworks.get(settings["framework"]) \
            or next(iter(frameworks.values()))
        call = {
            "id": f"{slug(details.get('company'))}-{secrets.token_hex(3)}",
            "created": time.time(),
            **{k: str(details.get(k, "")).strip() for k in ("company", "website", "contact", "title", "goal")},
            "framework": framework,
            "checks": {},
            "steps": [{"id": f"s{i}", "stage": s["stage"], "say": s.get("say", ""), "done": False, "by": None}
                      for i, s in enumerate(playbook["script"])],
            "turns": [], "coach": {}, "research": {"status": "none"}, "review": None, "version": 1,
        }
        with self.lock:
            self._write(self._call_path(call["id"]), call)
        return call

    def update_call(self, call_id, change):
        """Load, change and save one call while holding the lock.

        The research, analysis and audio threads all write to the same call, so
        every write goes through here. That way none can undo another's work.
        """
        with self.lock:
            call = self.call(call_id)
            change(call)
            call["version"] += 1
            self._write(self._call_path(call_id), call)
            return call

    def delete_call(self, call_id):
        with self.lock:
            self._call_path(call_id).unlink(missing_ok=True)


def clean_framework(value):
    """Check an edited framework before it is used for scoring."""
    name = str(value.get("name", "")).strip()
    if not name:
        raise ValueError("The framework needs a name")
    criteria, seen = [], set()
    for item in value.get("criteria", []):
        label = str(item.get("name", "")).strip()
        if not label:
            continue
        cid = item.get("id") if ID.match(str(item.get("id") or "")) else slug(label)
        while cid in seen:
            cid += "-2"
        seen.add(cid)
        try:
            weight = min(10, max(0, float(item.get("weight", 1))))
        except (TypeError, ValueError):
            weight = 1
        criteria.append({
            "id": cid, "name": label, "weight": weight,
            "good": str(item.get("good", "")).strip(),
            "ask": str(item.get("ask", "")).strip(),
            "signals": [str(s).strip().lower() for s in item.get("signals", []) if str(s).strip()],
        })
    if not criteria:
        raise ValueError("The framework needs at least one criterion")
    fid = value.get("id") if ID.match(str(value.get("id") or "")) else slug(name)
    return {"id": fid, "name": name, "criteria": criteria}
