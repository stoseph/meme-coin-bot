"""
storage.py — SQLite persistence layer.

Provides:
  - init_db()          create tables on first run
  - already_alerted()  24-hour deduplication check
  - record_alert()     persist a sent alert
  - record_scan()      log a completed scan run
  - recent_alerts()    fetch alerts within a rolling window
  - recent_scans()     fetch scan records within a rolling window
"""

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Generator

import config

logger = logging.getLogger(__name__)


@contextmanager
def _conn() -> Generator[sqlite3.Connection, None, None]:
    """Yield a WAL-mode connection with row_factory set; auto-commit or rollback."""
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create tables and indexes if they do not exist."""
    with _conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                chain         TEXT    NOT NULL,
                token_address TEXT    NOT NULL,
                symbol        TEXT,
                strategy      TEXT,
                score         REAL,
                price_usd     REAL,
                liquidity_usd REAL,
                market_cap    REAL,
                alerted_at    TEXT    NOT NULL,
                payload_json  TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_alerts_lookup
                ON alerts (chain, token_address, alerted_at);

            CREATE TABLE IF NOT EXISTS scans (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                run_at     TEXT NOT NULL,
                mode       TEXT,
                num_alerts INTEGER DEFAULT 0,
                notes      TEXT
            );
            """
        )
    logger.debug("Database ready at %s", config.DB_PATH)


def already_alerted(chain: str, token_address: str) -> bool:
    """Return True if this token was alerted within DEDUPE_WINDOW_HOURS."""
    cutoff = (
        datetime.now(timezone.utc) - timedelta(hours=config.DEDUPE_WINDOW_HOURS)
    ).isoformat()
    with _conn() as conn:
        row = conn.execute(
            """
            SELECT 1 FROM alerts
            WHERE lower(chain)         = lower(?)
              AND lower(token_address) = lower(?)
              AND alerted_at           > ?
            LIMIT 1
            """,
            (chain, token_address, cutoff),
        ).fetchone()
    return row is not None


def record_alert(alert: dict) -> None:
    """Persist a successfully sent alert."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            """
            INSERT INTO alerts
              (chain, token_address, symbol, strategy, score,
               price_usd, liquidity_usd, market_cap, alerted_at, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                alert.get("chain"),
                alert.get("token_address"),
                alert.get("symbol"),
                alert.get("strategy"),
                alert.get("score"),
                alert.get("price_usd"),
                alert.get("liquidity_usd"),
                alert.get("market_cap"),
                now,
                json.dumps(alert),
            ),
        )
    logger.debug("Alert recorded: %s/%s", alert.get("chain"), alert.get("symbol"))


def record_scan(mode: str, num_alerts: int, notes: str = "") -> None:
    """Log that a scan run completed."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO scans (run_at, mode, num_alerts, notes) VALUES (?, ?, ?, ?)",
            (now, mode, num_alerts, notes),
        )
    logger.info("Scan logged: mode=%s alerts=%d", mode, num_alerts)


def recent_alerts(hours: int = 24) -> list[dict]:
    """Return all alerts from the last *hours*, sorted by score descending."""
    cutoff = (
        datetime.now(timezone.utc) - timedelta(hours=hours)
    ).isoformat()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM alerts WHERE alerted_at > ? ORDER BY score DESC",
            (cutoff,),
        ).fetchall()
    return [dict(r) for r in rows]


def recent_scans(hours: int = 24) -> list[dict]:
    """Return scan records from the last *hours*, oldest first."""
    cutoff = (
        datetime.now(timezone.utc) - timedelta(hours=hours)
    ).isoformat()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM scans WHERE run_at > ? ORDER BY run_at",
            (cutoff,),
        ).fetchall()
    return [dict(r) for r in rows]
