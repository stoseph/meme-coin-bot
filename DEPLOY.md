# Railway Deployment Guide

Railway runs each cron schedule as a separate **Service**.  Three services
share one repository but use different start commands and environment variables.

## One-time setup

### 1. Push your repo to GitHub

```bash
git init && git add . && git commit -m "init"
git remote add origin https://github.com/YOU/memecoin-bot.git
git push -u origin main
```

### 2. Create a Railway project

- Go to [railway.app](https://railway.app) → **New Project** → **Empty Project**.
- Add a **Volume** named `scanner-data` — this persists the SQLite database
  across restarts.  Mount path: `/app/data`.

### 3. Create the three cron services

Repeat the steps below **three times**, once per schedule.

**Steps for each service:**

1. In your Railway project → **+ New** → **GitHub Repo** → select your repo.
2. Go to the service **Settings** tab:
   - **Start Command**: see table below
   - **Cron Schedule**: see table below
   - **Root Directory**: `/` (default)
3. Go to the **Variables** tab and add:

| Variable | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | your bot token |
| `TELEGRAM_CHAT_ID` | your chat ID |
| `DB_PATH` | `/app/data/scanner.db` |
| `BIRDEYE_API_KEY` | *(optional)* |
| `ETHERSCAN_API_KEY` | *(optional)* |

4. Under **Mounts**, attach the `scanner-data` volume at `/app/data`.

### Cron schedules

All times are **UTC**.  EST = UTC−5 (shifts to UTC−4 during EDT / summer).

| Run | Local (ET) | UTC cron | Start command |
|---|---|---|---|
| Morning | 9:00 AM ET | `0 14 * * *` | `python scanner.py` |
| Afternoon | 2:00 PM ET | `0 19 * * *` | `python scanner.py` |
| Evening | 8:00 PM ET | `0 1 * * *`* | `python scanner.py` |

\* 8 PM ET = 01:00 UTC next calendar day, so `0 1 * * *` fires at 1 AM UTC daily,
which is 8 PM ET (9 PM EDT in summer).  Adjust to `0 0 * * *` during EDT if you
want strict 8 PM EDT.

**Evening service** gets one extra environment variable:

| Variable | Value |
|---|---|
| `SUMMARY_MODE` | `1` |

This tells the 8 PM run to send a daily digest even when no fresh alerts fired.

## Verifying deploys

Each service execution appears under **Deployments** in the Railway dashboard.
Click a deployment to see logs.  A successful run ends with:

```
=== Scan complete | alerts_sent=N ===
```

## Shared volume — important

All three services must mount **the same volume** at `/app/data`.  This ensures:

- The SQLite database is not recreated fresh each run.
- The 24-hour deduplication window works correctly across all three daily runs.
- The evening summary can query alerts from the morning and afternoon runs.

If services write to different volumes (or no volume), the database resets on
each container start and duplicate alerts will be sent.

## DST note

Railway cron does not automatically adjust for daylight saving time.
EST is UTC−5; EDT is UTC−4.  If you want alerts at exactly 9 AM / 2 PM / 8 PM
local time year-round, you will need to update the cron expressions when clocks
change (second Sunday in March → +1 h; first Sunday in November → −1 h).
