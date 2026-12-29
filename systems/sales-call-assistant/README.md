# Sales call assistant

Researches the prospect before a call, ticks off your checklist while you talk, and scores the call afterwards. It runs on your own computer.

![The assistant during a made-up call](screenshot.png)

## Problem

You can know MEDDIC well and still hang up without asking who signs off. It's hard to listen, answer, and remember what's missing at the same time. The research before the call gets rushed, and the notes after it depend on memory.

## Approach

**You set it up once.** The playbook holds what you sell, your ideal customer, your voice, proof you can quote, common objections with your answers, and your call script.

**Before the call.** Add a company and a contact. If you've set a Parallel key, a deep research run starts by itself through the [Parallel Task API](https://docs.parallel.ai/task-api/task-quickstart), on `ultra8x`, its highest processor. You get a brief with sources: recent events, likely problems, objections to expect, and a question for each part of your checklist.

**During the call.** The assistant follows the transcript and shows:

- which criteria are covered, with the prospect's own words as proof
- what's still missing, with the biggest gap highlighted
- a question to ask next
- your prepared answer when an objection comes up
- your script as checkboxes

**After the call.** You get a score out of 100, your talk share, the open gaps, and notes to download. With an AI connected, you also get a summary, coaching and a follow-up email.

**You can change it at any point.** Tick a box yourself and the assistant leaves it alone. Switch from MEDDIC to MEDDPICC, BANT or SPICED mid-call, or add, remove and reweight criteria. Scores stay with any criterion you keep.

### Rules it follows

- **No quote, no tick.** The AI has to copy the prospect's exact words to score a criterion. The code checks that quote against the transcript and throws the score out if it isn't there.
- **Research doesn't score.** It's a guess until the prospect says it.
- **The code does the maths.** Each criterion scores 0 to 3, times its weight. The same ticks always give the same score.
- **Unknown numbers are flagged.** If a suggested line has a number that isn't in your playbook, the research or the call, you get a warning before you say it.
- **Private notes stay private.** They show on your screen and are never sent to the AI or to research.

## Result

One page to work from before, during and after a call, and a score you can trace back to what the prospect said. It has been tested on made-up calls, so there are no sales results to share yet.

## How to run

You need Python 3.10 or newer. The demo installs nothing and needs no account:

```bash
python3 app.py --demo
```

It opens a made-up call. Try ticking a box, pressing **Adjust**, or adding the line `Our CFO signs off on that. It sounds expensive.`

To use your own data, run `python3 app.py` and start with the playbook. Everything is saved in `data/`, which git ignores.

### Connect an AI (optional)

Without one, the assistant matches phrases you can edit. That's enough for the demo, but it can't judge how good an answer was. Pick one in Settings:

| Option | Cost | Where your transcript goes |
| --- | --- | --- |
| Phrase matching | Free | Nowhere |
| [Ollama](https://ollama.com), or another OpenAI-compatible server | Free on your own computer | Nowhere, if the server is on your computer |
| [Claude Code](https://code.claude.com/docs) | Uses the plan you're signed in with | Anthropic |

If the server you choose needs a key, set `OPENAI_COMPATIBLE_KEY`.

### Turn on research (optional)

```bash
export PARALLEL_API_KEY="your key"
python3 app.py
```

This is the one part that can cost money. In December 2026 an `ultra8x` run was [$2.40](https://docs.parallel.ai/getting-started/pricing) and could take up to two hours, so add the call the day before. Parallel lists [$5 of free credit a month](https://parallel.ai/pricing) with a card on file. Settings has cheaper processors and a switch to stop runs starting by themselves.

Research sends Parallel the company, the contact's name and title, your goal, your offer, your ideal customer and your checklist.

### Listen to the call (optional)

```bash
pip install -r requirements-audio.txt
```

Open the app in Chrome or Edge and join the call from another tab. Press **Start listening**, pick the call's tab, and turn on tab audio. The assistant hears your microphone and the call separately, so it knows who said what. Speech to text runs on your computer with [faster-whisper](https://github.com/SYSTRAN/faster-whisper), which downloads a model the first time. Audio is never saved.

**Pop out** keeps the checklist on top of your other windows.

Tell everyone on the call that you're transcribing it. In many places the law requires it. The app won't start listening until you confirm that you have.

You can also type lines as you go, or paste a transcript that uses `Me:` and `Them:`.

### Tests

```bash
python3 -m unittest discover -s tests
```

## What's in here

| Path | What it does |
| --- | --- |
| `app.py` | Starts the app and handles requests from the page |
| `assistant/research.py` | Starts Parallel runs, waits for them, and picks them up after a restart |
| `assistant/live.py` | Reads the transcript, finds objections, writes the review |
| `assistant/scoring.py` | The score, and the check on every quote |
| `assistant/ai.py` | Talks to the AI you picked |
| `frameworks/` | MEDDIC, MEDDPICC, BANT and SPICED as files you can edit |
| `sample_data/` | A made-up seller, prospect and call |
| `web/` | The page |
