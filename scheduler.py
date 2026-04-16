"""
scheduler.py — always-on entry point for Railway deployment.

Runs three scans daily (America/New_York):
  09:00  standard scan
  14:00  standard scan
  20:00  summary scan (sends evening digest if no fresh alerts)

Usage:
  python scheduler.py          # production / Railway
  python scanner.py [--dry-run] [--summary]   # one-off / testing

On startup a Telegram message is sent so you know the deploy is live
without having to wait for the first scheduled scan.
"""

import logging
import os
import signal
import sys
from datetime import datetime

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from dotenv import load_dotenv

load_dotenv()

# ── Logging ────────────────────────────────────────────────────────────────────
# Import config first so DB_PATH.parent is created before anything else runs
import config  # noqa: E402

logging.basicConfig(
    level=logging.DEBUG if config.DEBUG else logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("scheduler")

import notifier  # noqa: E402
import scanner   # noqa: E402
import storage   # noqa: E402

TZ = "America/New_York"


# ── Job wrappers ───────────────────────────────────────────────────────────────

def _run_standard() -> None:
    """9 AM and 2 PM job — standard scan, no summary."""
    logger.info("⏰ Scheduled trigger: standard scan")
    try:
        scanner.run_scan(summary_mode=False)
    except Exception as exc:
        logger.exception("Standard scan crashed (scheduler continues): %s", exc)


def _run_summary() -> None:
    """8 PM job — summary scan; always sends something."""
    logger.info("⏰ Scheduled trigger: evening summary scan")
    try:
        scanner.run_scan(summary_mode=True)
    except Exception as exc:
        logger.exception("Summary scan crashed (scheduler continues): %s", exc)


# ── Startup notification ───────────────────────────────────────────────────────

def _next_scan_label() -> str:
    """
    Return a human-readable string for the next scheduled scan time
    by asking each CronTrigger directly (works before scheduler.start()).
    """
    import pytz
    tz = pytz.timezone(TZ)
    now = datetime.now(tz)
    candidates = []
    for hour in (9, 14, 20):
        trigger = CronTrigger(hour=hour, minute=0, timezone=TZ)
        fire = trigger.get_next_fire_time(None, now)
        if fire:
            candidates.append(fire)
    if not candidates:
        return "unknown"
    soonest = min(candidates)
    return soonest.strftime("%-I:%M %p ET, %b %-d")


def _send_startup_message() -> None:
    """
    Fire a one-time Telegram message on startup so you know the deploy
    is live without waiting for the first scheduled scan.
    Silently skips if Telegram creds are not configured.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        logger.info("Telegram creds not set — skipping startup notification")
        return

    next_run = _next_scan_label()
    text = f"🤖 Scheduler online — next scan at {next_run}"
    logger.info("Sending startup notification: %s", text)
    try:
        notifier.send_telegram(text)
    except Exception as exc:
        logger.warning("Startup notification failed (non-fatal): %s", exc)


# ── SIGTERM handler ────────────────────────────────────────────────────────────

def _make_sigterm_handler(scheduler: BlockingScheduler):
    def _handle(signum, frame):
        logger.info("SIGTERM received — shutting down scheduler gracefully")
        scheduler.shutdown(wait=False)
        sys.exit(0)
    return _handle


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    logger.info("=== Memecoin scheduler starting (tz=%s) ===", TZ)

    storage.init_db()

    scheduler = BlockingScheduler(timezone=TZ)

    scheduler.add_job(
        _run_standard,
        CronTrigger(hour=9, minute=0, timezone=TZ),
        id="morning_scan",
        name="Morning scan (9:00 AM ET)",
        max_instances=1,
        coalesce=True,   # skip missed runs rather than stacking them
    )
    scheduler.add_job(
        _run_standard,
        CronTrigger(hour=14, minute=0, timezone=TZ),
        id="afternoon_scan",
        name="Afternoon scan (2:00 PM ET)",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _run_summary,
        CronTrigger(hour=20, minute=0, timezone=TZ),
        id="evening_scan",
        name="Evening summary scan (8:00 PM ET)",
        max_instances=1,
        coalesce=True,
    )

    # Log the full schedule so the startup log is self-documenting
    for job in scheduler.get_jobs():
        logger.info("Scheduled: %s", job.name)

    # Graceful shutdown on Railway redeploy
    signal.signal(signal.SIGTERM, _make_sigterm_handler(scheduler))

    _send_startup_message()

    logger.info("Scheduler running — waiting for next trigger. Ctrl+C to stop.")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped")


if __name__ == "__main__":
    main()
