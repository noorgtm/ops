"""Decide who to call first, and work out what it's worth.

The cut-offs come from Trestle's guide to its activity score: 70 or more means
the phone is connected and in use, 30 or less means it's disconnected or nobody
answers, and 50 means there isn't enough to go on.
"""

import math
from collections import Counter

FIRST, NEXT, LAST, SKIP = "Call first", "Call next", "Call last", "Don't call"
ORDER = [FIRST, NEXT, LAST, SKIP]


def bucket(phone, result):
    """Return the bucket and the reason for it."""
    if not phone:
        return SKIP, "Not a usable phone number"
    if not result:
        return LAST, "No result came back"
    if result["is_valid"] is False:
        return SKIP, "Not a valid number"
    line = "".join(c for c in result["line_type"].lower() if c.isalnum())
    score = result["activity_score"]
    if line in ("premium", "tollfree", "voicemail", "voicemailservice"):
        return SKIP, f"{result['line_type']} line"
    if score is None:
        return LAST, "No activity score"
    if score <= 30:
        return SKIP, "Disconnected, or nobody answers"
    if score < 70:
        return LAST, "Not enough activity to tell"
    if line == "mobile":
        return FIRST, "Active mobile"
    if line in ("landline", "fixedvoip"):
        return NEXT, "Active, but it's a desk line"
    return LAST, f"Active, but the line type is {result['line_type'] or 'unknown'}"


def rank(contacts, phones, results):
    shared = Counter(p for p in phones if p)
    ranked = []
    for contact, phone in zip(contacts, phones):
        result = results.get(phone) or {}
        where, why = bucket(phone, result)
        if where == FIRST and shared[phone] > 1:
            where, why = NEXT, f"{shared[phone]} contacts share this number"
        ranked.append({**contact, "checked_phone": phone or "", "bucket": where, "why": why,
                       "activity_score": result.get("activity_score", ""),
                       "line_type": result.get("line_type", ""), "carrier": result.get("carrier", "")})
    score = lambda row: row["activity_score"] if isinstance(row["activity_score"], int) else -1
    return sorted(ranked, key=lambda row: (ORDER.index(row["bucket"]), -score(row)))


def lift_from_cutting(ranked):
    """Best case from only removing the dead numbers: same answers, fewer dials."""
    kept = sum(row["bucket"] != SKIP for row in ranked)
    return len(ranked) / kept if kept else None


def forecast(connect_rate, dials_per_hour, cost_per_hour, meeting_rate, meeting_value=0):
    """What 1x, 2x and 3x mean for a team. It's arithmetic, not a prediction."""
    rows = []
    for times in (1, 2, 3):
        rate = min(connect_rate * times, 1)
        dials = 100 / rate
        meetings = 1000 * rate * meeting_rate
        rows.append({"times": times, "rate": rate, "dials": dials, "hours": dials / dials_per_hour,
                     "cost": dials / dials_per_hour * cost_per_hour, "meetings": meetings,
                     "pipeline": meetings * meeting_value})
    return rows


def interval(hits, total):
    """95% Wilson interval, which holds up on small samples."""
    if not total:
        return 0, 0
    z, p = 1.96, hits / total
    middle = (p + z * z / (2 * total)) / (1 + z * z / total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return max(0, middle - spread), min(1, middle + spread)


def measure(buckets, dials, connected):
    """Connect rate per bucket. `buckets` maps phone to bucket, `dials` is (phone, outcome) pairs."""
    total, hits, unmatched = Counter(), Counter(), 0
    for phone, outcome in dials:
        if phone not in buckets:
            unmatched += 1
            continue
        for name in (buckets[phone], "Whole list"):
            total[name] += 1
            hits[name] += outcome.strip().lower() in connected
    rows = [{"bucket": name, "dials": total[name], "connects": hits[name], "rate": hits[name] / total[name],
             "range": interval(hits[name], total[name])} for name in [*ORDER, "Whole list"] if total[name]]
    return rows, unmatched
