# Railway Deployment Guide

The bot runs as a **single always-on Railway service** using an internal
APScheduler.  One service, one volume, no cron expressions to maintain.

## One-time setup

### 1. Push your repo to GitHub

```bash
git add . && git commit -m "your message"
git push origin main
```

### 2. Create / configure the Railway service

You only need **one service**.  If you already have a service with the volume
attached, skip to **Updating an existing service** below.

**New service:**

1. [railway.app](https://railway.app) → your project → **+ New** →
   **GitHub Repo** → select this repo.
2. **Settings** tab:
   - **Start Command**: `python scheduler.py`
   - **Root Directory**: `/` (default)
   - Remove any **Cron Schedule** field — the service runs continuously.
3. **Variables** tab — add:

| Variable | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | your bot token |
| `TELEGRAM_CHAT_ID` | your chat ID |
| `DB_PATH` | `/app/data/scanner.db` |
| `BIRDEYE_API_KEY` | *(optional — enables Solana smart-money)* |
| `ETHERSCAN_API_KEY` | *(optional — enables EVM smart-money)* |

4. **Mounts** tab → attach your volume at `/app/data`.

### 3. Verify the deploy

Watch **Deployments → Logs**.  A healthy startup looks like:

```
=== Memecoin scheduler starting (tz=America/New_York) ===
Scheduled: Morning scan (9:00 AM ET)      next=2026-04-16 09:00:00-04:00
Scheduled: Afternoon scan (2:00 PM ET)    next=2026-04-16 14:00:00-04:00
Scheduled: Evening summary scan (8:00 PM ET) next=2026-04-16 20:00:00-04:00
Sending startup notification: 🤖 Scheduler online — next scan at 09:00 AM ET, Apr 16
Scheduler running — waiting for next trigger. Ctrl+C to stop.
```

You should also receive the "Scheduler online" Telegram message within
~30 seconds of the deploy completing.

## Updating an existing service

If you already have a service (e.g. "morning-scan") with the volume attached:

1. **Settings → Start Command** → change to `python scheduler.py`
2. **Settings → Cron Schedule** → clear / delete the cron expression
3. Rename the service to `scanner` (Settings → Service Name) to reflect its
   new always-on role
4. Redeploy — Railway will pick up the new start command automatically on the
   next `git push`, or trigger manually via **Redeploy**.

## Schedule summary

All times are **America/New_York** — APScheduler handles DST automatically,
so no UTC offset arithmetic is needed.

| Time (ET) | Mode | What it sends |
|---|---|---|
| 9:00 AM | Standard | Alerts if any coins crossed threshold |
| 2:00 PM | Standard | Alerts if any coins crossed threshold |
| 8:00 PM | Summary | Alerts OR evening digest — always sends something |

## Volume — important

Keep the volume mounted at `/app/data`.  It stores `scanner.db` which holds:

- The 24-hour deduplication window (prevents re-alerting the same token)
- Alert history used to build the 8 PM evening summary
- Scan records for debugging

**Do not detach or delete the volume** — you will lose deduplication state
and the evening summary will show 0 historical alerts.

## Local testing

```bash
# One-off dry-run (no Telegram, no DB writes)
python scanner.py --dry-run

# One-off real run
python scanner.py

# Start the scheduler locally (Ctrl+C to stop)
python scheduler.py
```

## Redeployment

Every `git push origin main` triggers a Railway redeploy.  Railway sends
SIGTERM to the running scheduler; `scheduler.py` catches it and exits cleanly
before the new container starts.
