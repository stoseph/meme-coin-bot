"""
scanner.py — main entry point; orchestrates one complete scan run.

Flow:
  1. gather_candidates()  DexScreener boosted → hydrate → baseline filter
                          + GeckoTerminal discovery → hydrate new addresses
  2. find_tokens_with_smart_money() → hydrate any tokens not already known
  3. score_coin() for each candidate
  4. Deduplicate against recent 24h alerts (skipped in --dry-run)
  5. Sort by score, cap at MAX_ALERTS_PER_RUN
  6a. Alerts exist  → send each, persist each
  6b. No alerts AND --summary mode → send evening digest
  7. record_scan() always (unless --dry-run)

CLI:
  python scanner.py [--dry-run] [--summary]

Environment override for cron:
  SUMMARY_MODE=1  behaves like --summary
"""

import argparse
import logging
import os
import sys
import time

import config
import notifier
import scorer
import storage
from sources import dexscreener, geckoterminal, smart_wallets

# ── Logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.DEBUG if config.DEBUG else logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("scanner")

MAX_ALERTS_PER_RUN = 8


# ── Candidate gathering ────────────────────────────────────────────────────────

def gather_candidates() -> list[dict]:
    """
    Build the full candidate list for this run.

    Primary:   DexScreener boosted tokens (both latest and top).
    Secondary: GeckoTerminal trending + new pools used for discovery;
               any new addresses hydrated via DexScreener for metrics.
    """
    # --- Primary: DexScreener ---
    ds_candidates = dexscreener.fetch_candidates(config.CHAINS)
    known: set[tuple[str, str]] = {
        (c["chain"], c["token_address"]) for c in ds_candidates
    }
    logger.info("Primary (DexScreener): %d candidates", len(ds_candidates))

    # --- Secondary: GeckoTerminal discovery ---
    gt_addresses = geckoterminal.fetch_trending_token_addresses(config.CHAINS)
    logger.info("Discovery (GeckoTerminal): %d addresses", len(gt_addresses))

    extra: list[dict] = []
    new_addresses = [(ch, addr) for ch, addr in gt_addresses if (ch, addr) not in known]

    for idx, (chain, addr) in enumerate(new_addresses):
        pairs = dexscreener.fetch_pairs_for_token(chain, addr)
        if not pairs:
            continue
        liquid = [p for p in pairs if p.get("liquidity_usd")]
        best = max(liquid, key=lambda p: p["liquidity_usd"]) if liquid else pairs[0]
        if dexscreener.passes_baseline_filters(best):
            extra.append(best)
            known.add((chain, addr))
        if idx < len(new_addresses) - 1:
            time.sleep(0.25)

    logger.info("Discovery contributed %d additional candidates", len(extra))
    return ds_candidates + extra


# ── Main scan logic ────────────────────────────────────────────────────────────

def run_scan(dry_run: bool = False, summary_mode: bool = False) -> int:
    """
    Execute one full scan run.  Returns the number of alerts dispatched.
    Never raises — all exceptions are caught and logged.
    """
    logger.info(
        "=== Scan start | dry_run=%s summary_mode=%s ===",
        dry_run,
        summary_mode,
    )
    mode = "summary" if summary_mode else "standard"

    storage.init_db()

    # 1. Gather candidates
    try:
        candidates = gather_candidates()
    except Exception as exc:
        logger.exception("gather_candidates failed: %s", exc)
        candidates = []
    logger.info("Total candidates before scoring: %d", len(candidates))

    # 2. Smart-money signals
    try:
        smart_money_map = smart_wallets.find_tokens_with_smart_money()
    except Exception as exc:
        logger.exception("find_tokens_with_smart_money failed: %s", exc)
        smart_money_map = {}

    # Hydrate smart-money tokens not already in the candidate set
    existing_keys: set[tuple[str, str]] = {
        (c["chain"], c["token_address"]) for c in candidates
    }
    for (chain, addr), labels in smart_money_map.items():
        if (chain, addr) in existing_keys:
            continue
        try:
            pairs = dexscreener.fetch_pairs_for_token(chain, addr)
        except Exception as exc:
            logger.warning("Could not hydrate smart-money token %s/%s: %s", chain, addr, exc)
            continue
        if not pairs:
            continue
        liquid = [p for p in pairs if p.get("liquidity_usd")]
        best = max(liquid, key=lambda p: p["liquidity_usd"]) if liquid else pairs[0]
        candidates.append(best)
        existing_keys.add((chain, addr))
        time.sleep(0.25)

    # 3. Score each candidate
    scored: list[dict] = []
    for pair in candidates:
        try:
            chain = pair.get("chain", "")
            token_addr = pair.get("token_address", "")
            wallet_labels = smart_money_map.get((chain, token_addr), [])
            result = scorer.score_coin(pair, wallet_labels)
            if result is not None:
                scored.append(result)
        except Exception as exc:
            logger.warning(
                "Scoring failed for %s/%s: %s",
                pair.get("chain"),
                pair.get("symbol"),
                exc,
            )

    logger.info("%d candidate(s) scored above threshold", len(scored))

    # 4. Deduplication (skipped during dry-run so we can always see results)
    fresh: list[dict] = []
    for coin in scored:
        chain = coin.get("chain", "")
        token_addr = coin.get("token_address", "")
        if not dry_run and storage.already_alerted(chain, token_addr):
            logger.debug("Deduped %s/%s", chain, coin.get("symbol"))
            continue
        fresh.append(coin)

    logger.info("%d candidate(s) after deduplication", len(fresh))

    # 5. Sort by score descending, cap at MAX_ALERTS_PER_RUN
    fresh.sort(key=lambda c: c.get("score", 0), reverse=True)
    to_alert = fresh[:MAX_ALERTS_PER_RUN]

    # 6. Send alerts or summary
    num_sent = 0

    if to_alert:
        # 6a. Alerts found — send each individually
        for coin in to_alert:
            try:
                text = notifier.format_alert(coin)
                sent = notifier.send_telegram(text, dry_run=dry_run)
            except Exception as exc:
                logger.error(
                    "Failed to send alert for %s/%s: %s",
                    coin.get("chain"),
                    coin.get("symbol"),
                    exc,
                )
                sent = False

            if sent:
                num_sent += 1
                if not dry_run:
                    try:
                        storage.record_alert(coin)
                    except Exception as exc:
                        logger.error("record_alert failed: %s", exc)

            logger.info(
                "Alert [%s] %s/%s score=%d sent=%s",
                coin.get("strategy", "?"),
                coin.get("chain", "?"),
                coin.get("symbol", "?"),
                round(coin.get("score", 0)),
                sent,
            )

    elif summary_mode:
        # 6b. Evening mode with no fresh alerts — send digest of the day's hits
        try:
            recent = storage.recent_alerts(24) if not dry_run else []
            scan_count = len(storage.recent_scans(24)) if not dry_run else 0
            text = notifier.format_summary(recent, scan_count)
            notifier.send_telegram(text, dry_run=dry_run)
            logger.info(
                "Evening summary sent: %d historical alert(s), %d scan(s) today",
                len(recent),
                scan_count,
            )
        except Exception as exc:
            logger.exception("Failed to send summary: %s", exc)

    else:
        logger.info("No qualifying alerts this run; not in summary mode")

    # 7. Persist scan record
    if not dry_run:
        try:
            storage.record_scan(mode, num_sent)
        except Exception as exc:
            logger.error("record_scan failed: %s", exc)

    logger.info("=== Scan complete | alerts_sent=%d ===", num_sent)
    return num_sent


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Memecoin scanner — runs one scan and exits.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python scanner.py                  # standard run\n"
            "  python scanner.py --dry-run        # print only, no DB / Telegram\n"
            "  python scanner.py --summary        # 8pm mode (sends digest if quiet)\n"
            "  SUMMARY_MODE=1 python scanner.py   # same via env var (for cron)\n"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print alerts to stdout; skip Telegram and DB writes",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="8pm mode: send evening digest when no new alerts are found",
    )
    args = parser.parse_args()

    # Allow Railway cron to set SUMMARY_MODE=1 in the environment
    summary_mode = args.summary or os.getenv("SUMMARY_MODE", "").lower() in (
        "1",
        "true",
        "yes",
    )

    try:
        run_scan(dry_run=args.dry_run, summary_mode=summary_mode)
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
    except Exception as exc:
        logger.exception("Unhandled exception in run_scan: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
