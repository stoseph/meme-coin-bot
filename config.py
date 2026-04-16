"""
config.py — all tunable thresholds, chain settings, API keys, and wallet seeds.

Edit SMART_WALLETS with real addresses before deploying; the smart-money
strategy is silently skipped if the list is empty or API keys are absent.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# ── Chains ─────────────────────────────────────────────────────────────────────
CHAINS = ["solana", "ethereum", "base"]

MIN_LIQUIDITY_USD: dict[str, float] = {
    "solana": 25_000,
    "ethereum": 50_000,
    "base": 25_000,
}
MAX_MARKET_CAP_USD: float = 50_000_000
MIN_VOLUME_24H_USD: float = 50_000
MAX_VOL_LIQ_RATIO: float = 15.0
MIN_VOL_LIQ_RATIO: float = 0.3

# ── Strategy thresholds ────────────────────────────────────────────────────────
EARLY: dict = {
    "min_age_hours": 2,
    "max_age_hours": 72,
    "min_liquidity": 30_000,
    "min_holders_estimate": 100,   # used as a proxy; txns act as a substitute
    "min_txns_24h": 200,
    "min_buys_to_sells_ratio": 1.2,
    "alert_threshold": 60,
}

MOMENTUM: dict = {
    "min_price_change_6h_pct": 20,
    "max_price_change_6h_pct": 300,
    "min_liquidity": 50_000,
    "min_volume_24h": 200_000,
    "min_age_hours": 12,
    "alert_threshold": 65,
}

SMART_MONEY: dict = {
    "min_smart_wallets_buying": 2,
    "min_combined_buy_usd": 10_000,
    "lookback_hours": 12,
    "alert_threshold": 70,
}

# ── Deduplication ──────────────────────────────────────────────────────────────
DEDUPE_WINDOW_HOURS: int = 24

# ── HTTP ───────────────────────────────────────────────────────────────────────
HTTP_TIMEOUT: int = 15
USER_AGENT: str = "memecoin-scanner/1.0"

# ── Telegram ───────────────────────────────────────────────────────────────────
TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")

# ── Storage ────────────────────────────────────────────────────────────────────
_db_default = Path("./data/scanner.db")
DB_PATH: Path = Path(os.getenv("DB_PATH", str(_db_default)))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# ── Optional API keys (strategies degrade gracefully when absent) ──────────────
BIRDEYE_API_KEY: str = os.getenv("BIRDEYE_API_KEY", "")
ETHERSCAN_API_KEY: str = os.getenv("ETHERSCAN_API_KEY", "")

# ── Debug ──────────────────────────────────────────────────────────────────────
DEBUG: bool = os.getenv("DEBUG", "").lower() in ("1", "true", "yes")

# ── Smart wallets ──────────────────────────────────────────────────────────────
# Replace placeholder comments with real addresses sourced from Lookonchain,
# Nansen, or your own on-chain research.  Format: (label, chain, address).
# The smart-money strategy produces no results until at least
# SMART_MONEY["min_smart_wallets_buying"] real entries are populated AND the
# relevant API keys (BIRDEYE_API_KEY / ETHERSCAN_API_KEY) are set.
SMART_WALLETS: list[tuple[str, str, str]] = [
    # ("lookonchain_sol_1",  "solana",   "REPLACE_WITH_REAL_SOLANA_ADDRESS"),
    # ("lookonchain_sol_2",  "solana",   "REPLACE_WITH_REAL_SOLANA_ADDRESS"),
    # ("nansen_eth_1",       "ethereum", "REPLACE_WITH_REAL_ETH_ADDRESS"),
    # ("nansen_base_1",      "base",     "REPLACE_WITH_REAL_BASE_ADDRESS"),
]
