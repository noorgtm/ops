# Connect Rate Optimizer

Scores how active each phone number has been, then tells your reps who's most likely to answer. The goal is 2-3x the connect rate, from fewer dials.

It's a skill that's ready to use in Claude Code. You can also run it from the command line.

## Problem

Most cold calls never reach a person. Some of the numbers are dead. Some are desk lines listed as mobiles. Some work fine, but nobody uses them much. They all look the same in a CRM, so reps find that out one dial at a time, and you pay for every one of those hours.

The usual fix is more dials, a parallel dialer or another rep. All three push more calls into the same bad list.

## Approach

**Pull the contacts.** From a CSV, HubSpot, Salesforce, Snowflake, Postgres or SQLite. Anything else works through a CSV export.

**Clean before paying.** Numbers are put into one format. Duplicates and numbers that can't be real are taken out first, so you don't pay to check them.

**Score each number.** [Trestle](https://trestleiq.com/phone-validation-api/) does more than find dead numbers. It looks at the last 12 months of activity on each phone and gives it a score from 0 to 100. A high score means the phone is connected and in regular use, so a call has a better chance of being answered. A low one means it's disconnected or nobody picks up. It also returns the line type, so you know which numbers are really mobiles.

**Skip the Trestle setup.** The numbers go through [Databar](https://databar.ai), which has Trestle built in. Going to Trestle directly means opening an account and [verifying your business](https://trestleiq.com/knowledge-base/business-verification-failed-heres-what-documents-you-need-to-submit/), with company documents to send in if the automatic check fails. With Databar's own Trestle key you skip that and pay in Databar credits.

**Rank the list.**

| Bucket | Who's in it |
| --- | --- |
| Call first | Mobiles that score 70 or more |
| Call next | Active desk lines, and mobiles that more than one contact shares |
| Call last | Scores from 31 to 69, internet numbers that aren't tied to an address, and numbers that came back with no result |
| Don't call | Invalid numbers, scores of 30 or less, and toll-free, premium or voicemail lines |

The cut-offs follow [Trestle's own guide](https://trestleiq.com/knowledge-base/everything-to-know-about-phone-activity-score/).

**Measure it.** Give it your dial log and it shows the connect rate for each bucket, so you find out if the ranking worked on your list.

### Rules it follows

- **You see the price first.** Nothing is checked until you say yes, and it stops if you don't have enough credits.
- **You don't pay twice.** Results are kept for 30 days. If a run gets cut off, the next one picks up what you already paid for.
- **It only reads.** It never changes your CRM or database.
- **It says when the data is thin.** If there aren't enough dials to trust the lift, it tells you.

## Result

My own results, compared with dialing straight ZoomInfo exports:

- **3x connect rate** on lists that mix direct and mobile numbers
- **2x connect rate** on mobile numbers

Companies that score numbers before dialing report similar results for their customers:

| Source | Typical result |
| --- | --- |
| [TitanX](https://titanx.io/proof/results) | 3x more conversations from 50% fewer dials |
| [SureConnect](https://sureconnect.ai/) | Connect rate from 6% to 19% |
| [Trestle](https://trestleiq.com/outboundless-case-study/) | Connect rate from under 5% to over 20% |

### What 2-3x is worth

Say a team connects on 5% of dials, makes 20 dials an hour, pays $40 an hour for calling time, and books a meeting from 1 in 10 connects:

| Connect rate | Dials for 100 connects | Hours | Calling cost | Meetings per 1,000 dials |
| --- | --- | --- | --- | --- |
| 5% (today) | 2,000 | 100 | $4,000 | 5 |
| 10% (2x) | 1,000 | 50 | $2,000 | 10 |
| 15% (3x) | 667 | 33 | $1,333 | 15 |

- **Lower cost.** The same conversations take half to a third of the dials.
- **More revenue.** The same hours book two to three times the meetings, if your reps convert at the same rate.
- **Less headcount.** You can grow meetings before you hire another BDR.

Put in your own numbers with `--connect-rate`, `--dials-per-hour`, `--cost-per-hour`, `--meeting-rate` and `--meeting-value`.

## Where it falls short

- **Cutting dead numbers won't get you to 2x alone.** If 30% of your list is dead, removing it gets you 1.4x at best. The rest has to come from calling the best numbers first.
- **An active number isn't a willing buyer.** The score says the phone is in use. It doesn't say who owns it, or if they'll pick up for a stranger.
- **You can run out of good numbers.** Once the first bucket is used up, the rate drops. You still need new contacts coming in.
- **It isn't a legal check.** It doesn't look at do-not-call lists or consent. Do that before you dial.

## How to run

You need Python 3.10 or newer, and a [Databar](https://databar.ai) account on a paid plan, which is what their API requires.

### In Claude Code

Add the skill to [Claude Code](https://code.claude.com/docs/en/skills):

```bash
git clone https://github.com/noorgtm/ops
mkdir -p ~/.claude/skills
cp -r ops/systems/connect-rate-optimizer ~/.claude/skills/
export DATABAR_API_KEY="your key"
claude
```

Then ask for what you want:

```
/connect-rate-optimizer rank the contacts in zoominfo-export.csv
```

It tells you how many numbers it will check and what they cost, and waits for your yes.

### From the command line

```bash
python3 connect_rate.py score --csv contacts.csv
```

That shows the count and the price. Add `--run` to go ahead, and `--limit 10` to try a few numbers first. The call list is saved in `data/`, which git ignores.

After you've made the calls:

```bash
python3 connect_rate.py measure --dials dials.csv
```

For a fair test, call the whole list once in its old order, then measure. If you only call the first bucket, you have nothing to compare it with.

### Other sources

| Source | Command | Set up first |
| --- | --- | --- |
| HubSpot | `score --hubspot` | `HUBSPOT_TOKEN`, with read access to contacts |
| Salesforce | `score --salesforce` | `SALESFORCE_URL` and `SALESFORCE_TOKEN` |
| Snowflake | `score --snowflake my_connection --sql "SELECT ..."` | `pip install snowflake-connector-python` and a [saved connection](https://docs.snowflake.com/en/developer-guide/python-connector/python-connector-connect) |
| Postgres | `score --postgres --sql "SELECT ..."` | `pip install "psycopg[binary]"` and `DATABASE_URL` |
| SQLite | `score --sqlite file.db --sql "SELECT ..."` | Nothing |

Use a database login that can only read.

### Tests

```bash
python3 -m unittest discover -s tests
```

## What's in here

| Path | What it does |
| --- | --- |
| `SKILL.md` | The instructions Claude Code follows |
| `connect_rate.py` | The commands |
| `optimizer/sources.py` | Reads contacts from each source |
| `optimizer/phones.py` | Cleans the numbers |
| `optimizer/databar.py` | Runs the check, keeps results, and picks up a run that was cut off |
| `optimizer/ranking.py` | The buckets, the forecast and the measuring |
| `sample_data/` | A sample list, so you can see the output with `python3 connect_rate.py demo` |
