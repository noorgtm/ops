"""The score. Plain arithmetic, so the same ticks always give the same number."""

import re

COVERED = 2   # a criterion counts as covered from this score up
LEVELS = {0: "Not covered", 1: "Mentioned", 2: "Clear", 3: "Confirmed in detail"}


def score_call(call):
    criteria = call["framework"]["criteria"]
    checks = call["checks"]
    rows = []
    for c in criteria:
        check = checks.get(c["id"], {})
        rows.append({**c, "score": check.get("score", 0), "by": check.get("by"),
                     "evidence": check.get("evidence", ""), "gap": check.get("gap", "")})
    possible = sum(r["weight"] * 3 for r in rows)
    earned = sum(r["weight"] * r["score"] for r in rows)
    gaps = sorted((r for r in rows if r["score"] < COVERED and r["weight"] > 0),
                  key=lambda r: (-r["weight"], r["score"]))
    return {
        "total": round(100 * earned / possible) if possible else 0,
        "covered": sum(r["score"] >= COVERED for r in rows),
        "count": len(rows),
        "gaps": [r["id"] for r in gaps],
        "rows": rows,
        **talk_stats(call),
    }


def talk_stats(call):
    words = {"rep": 0, "prospect": 0}
    questions = 0
    for turn in call["turns"]:
        words[turn["speaker"]] += len(turn["text"].split())
        if turn["speaker"] == "rep":
            questions += turn["text"].count("?")
    total = sum(words.values())
    steps = call["steps"]
    return {
        "talk_share": round(100 * words["rep"] / total) if total else None,
        "questions": questions,
        "steps_done": sum(s["done"] for s in steps),
        "steps_count": len(steps),
    }


def set_check(call, criterion_id, score):
    """A tick or score you set yourself. The AI can't change it afterwards."""
    if criterion_id not in {c["id"] for c in call["framework"]["criteria"]}:
        raise ValueError("That criterion isn't in this call's framework")
    old = call["checks"].get(criterion_id, {})
    if score is None:                       # hand it back to the AI
        call["checks"][criterion_id] = {**old, "by": "auto"}
        return
    if score not in LEVELS:
        raise ValueError("Scores run from 0 to 3")
    call["checks"][criterion_id] = {**old, "score": score, "by": "you"}


def _plain(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", "")))


def quote_is_real(quote, turns):
    """True if the prospect said this. Stops the AI ticking a box on a made-up
    quote, or on something only the rep said."""
    wanted = _plain(quote or "")
    if len(wanted.split()) < 3:
        # Very short quotes only count when they are the whole turn.
        return bool(wanted) and any(_plain(t["text"]) == wanted for t in turns if t["speaker"] == "prospect")
    return any(f" {wanted} " in f" {_plain(t['text'])} " for t in turns if t["speaker"] == "prospect")


def apply_checks(call, found, source):
    """Merge new scores. Your own scores and unproven ones are left alone."""
    known = {c["id"] for c in call["framework"]["criteria"]}
    for item in found if isinstance(found, list) else []:
        if not isinstance(item, dict) or item.get("id") not in known:
            continue
        old = call["checks"].get(item["id"], {})
        if old.get("by") == "you":
            continue
        score = item.get("score")
        if isinstance(score, bool) or not isinstance(score, int) or score not in LEVELS:
            continue
        if source == "rules" and old.get("by") == "ai" and score <= old.get("score", 0):
            continue                        # the AI read it properly, so keep its score
        gap = str(item.get("gap") or "")
        if score == 0 or not quote_is_real(str(item.get("evidence") or ""), call["turns"]):
            if old.get("score", 0) == 0:
                call["checks"][item["id"]] = {"score": 0, "by": source, "evidence": "", "gap": gap}
            continue
        call["checks"][item["id"]] = {"score": score, "by": source,
                                      "evidence": str(item["evidence"]), "gap": gap}


def unknown_numbers(text, sources):
    """Numbers in a suggested line that appear nowhere in what we know."""
    find = lambda s: {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,.]*", s or "")}
    return sorted(find(text) - find(" ".join(sources)))
