"""Talks to the model. Three choices, none of which needs a paid API key:

rules   no AI at all: matches phrases from your framework and playbook
claude  the Claude Code CLI, signed in with a plan you already have
openai  any OpenAI-compatible server, such as Ollama running on your computer
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request


class AIError(Exception):
    pass


def available(settings):
    return {"rules": True, "claude": bool(shutil.which("claude")), "openai": bool(settings["openai_model"])}


def ask_json(system, user, settings, model_key="live_model", timeout=90):
    provider = settings["provider"]
    if provider == "claude":
        text = _claude(system, user, settings[model_key], timeout)
    elif provider == "openai":
        text = _openai(system, user, settings, timeout)
    else:
        raise AIError("No AI is selected")
    return parse_json(text)


def _claude(system, user, model, timeout):
    exe = shutil.which("claude")
    if not exe:
        raise AIError("Claude Code isn't installed")
    command = [exe, "-p", "--safe-mode", "--tools", "", "--no-session-persistence",
               "--model", model, "--system-prompt", system, "--output-format", "json"]
    try:
        # An empty folder, so no project files leak into the answers.
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run(command, input=user, capture_output=True, text=True,
                                  encoding="utf-8", timeout=timeout, cwd=folder)
        reply = json.loads(done.stdout)
    except subprocess.TimeoutExpired:
        raise AIError("Claude took too long to answer")
    except (OSError, json.JSONDecodeError):
        raise AIError("Claude Code didn't return an answer. Try running `claude` once to sign in.")
    if reply.get("is_error"):
        raise AIError(str(reply.get("result"))[:300])
    return str(reply.get("result", ""))


def _openai(system, user, settings, timeout):
    headers = {"Content-Type": "application/json", "User-Agent": "sales-call-assistant"}
    key = os.environ.get("OPENAI_COMPATIBLE_KEY", "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    body = {"model": settings["openai_model"], "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    url = settings["openai_url"].rstrip("/")
    if not re.match(r"https?://", url):
        raise AIError("The server address must start with http:// or https://")
    request = urllib.request.Request(f"{url}/chat/completions", data=json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)["choices"][0]["message"]["content"]
    except Exception as error:
        raise AIError(f"The model server didn't answer: {error}")


def parse_json(text):
    """Models sometimes wrap JSON in a code fence or a sentence. Find the object."""
    start, end = text.find("{"), text.rfind("}")
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise AIError("The model didn't return usable JSON")
    return value
