---
name: connect-rate-optimizer
description: Scores the recent activity of phone numbers from a CRM, CSV or database with Trestle through Databar, then ranks who is most likely to answer so reps reach more people with fewer dials. Use when someone wants a higher cold call connect rate, a ranked call list, or to know which numbers are active or dead.
---

# Connect Rate Optimizer

Turn a contact list into a call list ranked by who is most likely to answer. Trestle scores each phone's activity over the last 12 months. Databar runs the check with its own Trestle key, so the user doesn't need a Trestle account or its business verification.

## 1. Find the contacts

Ask where the contacts are if it isn't clear. Pick one source:

| Source | Flag | Needs |
| --- | --- | --- |
| CSV | `--csv contacts.csv` | Nothing |
| HubSpot | `--hubspot` | `HUBSPOT_TOKEN` |
| Salesforce | `--salesforce` | `SALESFORCE_URL`, `SALESFORCE_TOKEN` |
| Snowflake | `--snowflake CONNECTION --sql "SELECT ..."` | `snowflake-connector-python` and a saved connection |
| Postgres | `--postgres --sql "SELECT ..."` | `psycopg` and `DATABASE_URL` |
| SQLite | `--sqlite file.db --sql "SELECT ..."` | Nothing |

For any other database or CRM, export a CSV.

Never ask for a key in the chat. Ask the user to set it in their own terminal, then start Claude Code again.

## 2. Show the price first

```bash
python3 "${CLAUDE_SKILL_DIR}/connect_rate.py" score --csv contacts.csv
```

This checks nothing and charges nothing. It needs `DATABAR_API_KEY` to look up the price. Tell the user how many numbers will be checked, how many credits it will use, and which phone columns it picked. If the column is wrong, pass `--phone-column`. Copy file paths from the user as full paths.

Wait for a yes before you go on. On a list of more than 1,000, suggest `--limit 100` first.

## 3. Check the numbers

Run the same command with `--run`. If you know the user's connect rate, add it with `--connect-rate 5` to show what 2x and 3x would mean for them. Ask for these too, because the defaults are only placeholders: `--dials-per-hour`, `--cost-per-hour`, `--meeting-rate`, `--meeting-value`.

If it stops halfway, run the same command again. It picks up lookups that were already paid for.

## 4. Report back

Give the user:

1. How many contacts are in each bucket.
2. The most the connect rate can rise from cutting dead numbers alone.
3. Where the call list was saved.

| Bucket | What to do |
| --- | --- |
| Call first | Active mobiles. Call these at the best time of day. |
| Call next | Active desk lines, and mobiles that more than one contact shares |
| Call last | Not enough to go on. Try email or LinkedIn before you dial. |
| Don't call | Dead or invalid. Find a new number. |

## 5. Measure it

After the calls, export a dial log with a phone column and an outcome column:

```bash
python3 "${CLAUDE_SKILL_DIR}/connect_rate.py" measure --dials dials.csv
```

## Rules

- Never promise a 2x or 3x lift. Those are targets until `measure` shows the user's own number.
- If the likely ranges overlap, say there isn't enough data yet.
- This doesn't check do-not-call lists or consent. Say so before anyone starts dialing.
- Don't write to the CRM. Hand over the call list and let the user import it.
