#!/usr/bin/env python3
"""Connect Rate Optimizer.

    python3 connect_rate.py demo                       see it work on a sample list
    python3 connect_rate.py score --csv contacts.csv   count the numbers and show the price
    python3 connect_rate.py score --csv contacts.csv --run   check them and write the call list
    python3 connect_rate.py measure --dials dials.csv  compare connect rates after you've called

Needs Python 3.10 or newer.
"""

import argparse
import csv
import json
import re
import sys
import tempfile
from pathlib import Path

from optimizer import databar, phones, ranking, sources

HERE = Path(__file__).resolve().parent
CONNECTED = "connected,conversation,answered,meeting booked"


def pick_columns(rows, wanted):
    """The columns to look for a number in, best first."""
    names = list(rows[0])
    if wanted:
        missing = [w for w in wanted if w not in names]
        if missing:
            raise ValueError(f"No column called {', '.join(missing)}. The columns are: {', '.join(names)}")
        return wanted
    # Mobiles first, then direct lines, then any other phone. Never a switchboard or a fax.
    usable = [n for n in names if not re.search(r"(?i)company|account|hq|office|main|fax|type|status|date", n)]
    found = []
    for pattern in (r"mobile|cell", r"direct", r"phone"):
        found += [n for n in usable if re.search(pattern, n, re.I) and n not in found]
    if not found:
        raise ValueError(f"Which column has the phone number? Pass --phone-column. The columns are: {', '.join(names)}")
    return found


def clean_all(rows, columns, country_code):
    return [next((p for c in columns if (p := phones.clean(row.get(c), country_code))), None) for row in rows]


def table(head, rows):
    rows = [[str(cell) for cell in row] for row in [head, *rows]]
    widths = [max(len(row[i]) for row in rows) for i in range(len(head))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows)


def percent(value):
    return f"{value * 100:.1f}%"


def write_list(ranked, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(key for row in ranked for key in row)))
        writer.writeheader()
        writer.writerows(ranked)


def show_ranking(ranked):
    counts = {name: [r for r in ranked if r["bucket"] == name] for name in ranking.ORDER}
    print(table(["Bucket", "Contacts", "Share"],
                [[name, len(rows), percent(len(rows) / len(ranked))] for name, rows in counts.items()]))
    lift = ranking.lift_from_cutting(ranked)
    if lift:
        print(f"\nCutting the \"Don't call\" numbers takes the connect rate to {lift:.2f}x at best. "
              "\nAnything above that has to come from calling the first bucket first.")


def show_forecast(args):
    if not args.connect_rate:
        return
    rows = ranking.forecast(args.connect_rate / 100, args.dials_per_hour, args.cost_per_hour,
                            args.meeting_rate / 100, args.meeting_value)
    head = ["Connect rate", "Dials per 100 connects", "Hours", "Calling cost", "Meetings per 1,000 dials"]
    body = [[f"{percent(r['rate'])} ({r['times']}x)", f"{r['dials']:,.0f}", f"{r['hours']:,.0f}",
             f"${r['cost']:,.0f}", f"{r['meetings']:.1f}"] for r in rows]
    if args.meeting_value:
        head.append("Pipeline")
        body = [[*line, f"${r['pipeline']:,.0f}"] for line, r in zip(body, rows)]
    print("\nWhat 2x and 3x would mean with your numbers. This is arithmetic, not a prediction.\n")
    print(table(head, body))


def show_measure(rows, unmatched):
    print(table(["Bucket", "Dials", "Connects", "Connect rate", "Likely range"],
                [[r["bucket"], r["dials"], r["connects"], percent(r["rate"]),
                  f"{percent(r['range'][0])} to {percent(r['range'][1])}"] for r in rows]))
    found = {r["bucket"]: r for r in rows}
    first, whole = found.get(ranking.FIRST), found.get("Whole list")
    if first and whole and whole["rate"]:
        print(f"\n\"Call first\" connected at {first['rate'] / whole['rate']:.1f}x the rate of the whole list.")
        if first["range"][0] <= whole["range"][1]:
            print("The likely ranges overlap, so don't trust that number yet. Make more dials.")
    if unmatched:
        print(f"{unmatched} dials didn't match a number on the call list and were left out.")


def load(args):
    if args.csv:
        return sources.from_csv(args.csv)
    if args.hubspot:
        return sources.from_hubspot()
    if args.salesforce:
        return sources.from_salesforce(args.sql)
    if not args.sql:
        raise ValueError("Add --sql with the SELECT that returns your contacts")
    if args.sqlite:
        return sources.from_sqlite(args.sqlite, args.sql)
    if args.snowflake:
        return sources.from_snowflake(args.snowflake, args.sql)
    return sources.from_postgres(args.sql)


def score(args):
    rows = load(args)[:args.limit]
    if not rows:
        raise ValueError("No contacts came back")
    columns = pick_columns(rows, args.phone_column and args.phone_column.split(","))
    numbers = clean_all(rows, columns, args.country_code)
    unique = list(dict.fromkeys(n for n in numbers if n))
    checker = databar.Checker(HERE / "data")
    buy = checker.to_buy(unique)
    print(f"{len(rows)} contacts, {len(unique)} different usable numbers, {len(buy)} to check.")
    print(f"Phone columns, in order: {', '.join(columns)}")
    check = None
    if buy:
        check = databar.find_check()
        cost, left = len(buy) * check["credits"], databar.balance()
        print(f"\"{check['name']}\" costs about {cost:g} Databar credits ({check['credits']:g} each)."
              if cost else f"Databar didn't give a price for \"{check['name']}\". Look it up before you go on.")
        if left is not None:
            print(f"You have {left:g} credits left.")
            if cost > left:
                raise ValueError("That isn't enough. Add credits, or check fewer with --limit.")
    if not args.run:
        print("Nothing has been checked or charged. Add --run to go ahead.")
        return
    results = checker.run(unique, check) if buy or checker.pending else checker.known(unique)
    ranked = ranking.rank(rows, numbers, results)
    write_list(ranked, Path(args.out))
    print(f"\nCall list saved to {args.out}\n")
    show_ranking(ranked)
    show_forecast(args)


def measure(args):
    ranked, dials = sources.from_csv(args.list), sources.from_csv(args.dials)
    if not dials:
        raise ValueError("The dial log is empty")
    if args.outcome_column not in dials[0]:
        raise ValueError(f"No column called {args.outcome_column}. The columns are: {', '.join(dials[0])}")
    columns = pick_columns(dials, args.phone_column and args.phone_column.split(","))
    numbers = clean_all(dials, columns, args.country_code)
    connected = {word.strip().lower() for word in args.connected.split(",")}
    rows, unmatched = ranking.measure({r["checked_phone"]: r["bucket"] for r in ranked if r["checked_phone"]},
                                      [(n, d[args.outcome_column] or "") for n, d in zip(numbers, dials)], connected)
    if not rows:
        raise ValueError("None of the dials match the call list")
    show_measure(rows, unmatched)


def demo(args):
    sample = HERE / "sample_data"
    print("This is the sample list that comes with the skill.\n")
    rows = sources.from_csv(sample / "contacts.csv")
    numbers = clean_all(rows, pick_columns(rows, None), "1")
    answers = {p: databar.read(r) for p, r in json.loads((sample / "trestle_answers.json").read_text()).items()}
    ranked = ranking.rank(rows, numbers, answers)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "call_list.csv"
        write_list(ranked, path)
        print("Top of the call list\n")
        print(table(["Contact", "Company", "Number", "Score", "Line", "Why"],
                    [[r["name"], r["company"], r["checked_phone"], r["activity_score"], r["line_type"], r["why"]]
                     for r in ranked[:5]]), "\n")
        show_ranking(ranked)
        show_forecast(args)
        print("\nAfter calling the whole list once\n")
        measure(argparse.Namespace(list=path, dials=sample / "dials.csv", phone_column=None, country_code="1",
                                   outcome_column="outcome", connected=CONNECTED))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Find out which numbers are worth dialing first.")
    commands = parser.add_subparsers(dest="command", required=True)

    def add_forecast(command, **defaults):
        command.add_argument("--connect-rate", type=float, help="your connect rate today, in percent")
        command.add_argument("--dials-per-hour", type=float, default=20)
        command.add_argument("--cost-per-hour", type=float, default=40, help="what an hour of a rep's time costs")
        command.add_argument("--meeting-rate", type=float, default=10, help="percent of connects that book a meeting")
        command.add_argument("--meeting-value", type=float, default=0, help="pipeline from one meeting")
        command.set_defaults(**defaults)

    run = commands.add_parser("score", help="check the numbers and write a ranked call list")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv")
    source.add_argument("--sqlite", metavar="FILE")
    source.add_argument("--postgres", action="store_true", help="reads DATABASE_URL")
    source.add_argument("--snowflake", metavar="CONNECTION", help="a name from your connections.toml")
    source.add_argument("--hubspot", action="store_true", help="reads HUBSPOT_TOKEN")
    source.add_argument("--salesforce", action="store_true", help="reads SALESFORCE_URL and SALESFORCE_TOKEN")
    run.add_argument("--sql", help="the SELECT for a database, or SOQL for Salesforce")
    run.add_argument("--phone-column", help="one or more column names, best first, separated by commas")
    run.add_argument("--country-code", default="1", help="for numbers saved without one (default 1)")
    run.add_argument("--limit", type=int, help="only use the first N contacts")
    run.add_argument("--out", default=str(HERE / "data" / "call_list.csv"))
    run.add_argument("--run", action="store_true", help="spend the credits")
    add_forecast(run)
    run.set_defaults(action=score)

    after = commands.add_parser("measure", help="compare connect rates by bucket")
    after.add_argument("--dials", required=True, help="a CSV of calls with a phone column and an outcome column")
    after.add_argument("--list", default=str(HERE / "data" / "call_list.csv"))
    after.add_argument("--phone-column")
    after.add_argument("--country-code", default="1")
    after.add_argument("--outcome-column", default="outcome")
    after.add_argument("--connected", default=CONNECTED, help="outcomes that count as a connect")
    after.set_defaults(action=measure)

    show = commands.add_parser("demo", help="see it work on a sample list")
    add_forecast(show, connect_rate=5, meeting_value=5000)
    show.set_defaults(action=demo)

    args = parser.parse_args(argv)
    try:
        args.action(args)
    except KeyboardInterrupt:
        sys.exit("Stopped. Run the same command again to pick up where it left off.")
    except (ValueError, OSError, sources.SourceError, databar.DatabarError) as error:
        sys.exit(f"Stopped: {error}")


if __name__ == "__main__":
    main()
