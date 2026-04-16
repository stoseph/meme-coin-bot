"""
sources/smart_wallets.py — wallet-activity tracking for the smart-money strategy.

Solana:  Birdeye public API (requires BIRDEYE_API_KEY env var)
EVM:     Etherscan v2 (requires ETHERSCAN_API_KEY env var)

If the relevant key is absent the chain is silently skipped.
1-second sleep between wallet calls to be gentle with free tiers.
"""

import logging
import time
from typing import Optional

import requests

import config

logger = logging.getLogger(__name__)

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": config.USER_AGENT})

# Etherscan v2 chainid values
_ETHERSCAN_CHAIN_IDS: dict[str, int] = {
    "ethereum": 1,
    "base": 8453,
}


# ── Solana / Birdeye ───────────────────────────────────────────────────────────

def _birdeye_wallet_tokens(address: str, lookback_hours: int) -> list[str]:
    """
    Return a list of token addresses (lowercase) bought by *address*
    within the last *lookback_hours* using Birdeye's swap-transaction API.

    Returns [] when BIRDEYE_API_KEY is not set or on any error.
    """
    if not config.BIRDEYE_API_KEY:
        return []

    url = "https://public-api.birdeye.so/defi/txs/wallet"
    headers = {
        "X-API-KEY": config.BIRDEYE_API_KEY,
        "x-chain": "solana",
    }
    params = {
        "wallet": address,
        "tx_type": "swap",
        "limit": 100,
    }
    try:
        resp = _SESSION.get(url, headers=headers, params=params, timeout=config.HTTP_TIMEOUT)
        if resp.status_code == 429:
            logger.warning("Birdeye 429 for wallet %.8s", address)
            return []
        if not resp.ok:
            logger.debug("Birdeye HTTP %d for wallet %.8s", resp.status_code, address)
            return []
        data = resp.json()
        items: list[dict] = (data.get("data") or {}).get("items") or []
        cutoff_ts = time.time() - lookback_hours * 3_600
        tokens: list[str] = []
        for item in items:
            if (item.get("blockUnixTime") or 0) < cutoff_ts:
                continue
            to_info = item.get("to") or {}
            addr = (to_info.get("address") or "").lower()
            if addr:
                tokens.append(addr)
        logger.debug("Birdeye %.8s: %d recent token(s) found", address, len(tokens))
        return tokens
    except requests.RequestException as exc:
        logger.error("Birdeye request error for %.8s: %s", address, exc)
        return []


# ── EVM / Etherscan v2 ─────────────────────────────────────────────────────────

def _etherscan_wallet_tokens(chain: str, address: str, lookback_hours: int) -> list[str]:
    """
    Return a list of ERC-20 contract addresses (lowercase) received by
    *address* within the last *lookback_hours* via Etherscan v2 tokentx.

    Only transfers where `to == address` are counted (incoming = buys).
    Returns [] when ETHERSCAN_API_KEY is not set or on any error.
    """
    if not config.ETHERSCAN_API_KEY:
        return []

    chain_id = _ETHERSCAN_CHAIN_IDS.get(chain)
    if chain_id is None:
        logger.warning("No Etherscan chainid mapping for chain: %s", chain)
        return []

    url = "https://api.etherscan.io/v2/api"
    cutoff_ts = int(time.time() - lookback_hours * 3_600)
    params = {
        "chainid": chain_id,
        "module": "account",
        "action": "tokentx",
        "address": address,
        "sort": "desc",
        "apikey": config.ETHERSCAN_API_KEY,
    }
    try:
        resp = _SESSION.get(url, params=params, timeout=config.HTTP_TIMEOUT)
        if not resp.ok:
            logger.debug("Etherscan HTTP %d for wallet %.8s", resp.status_code, address)
            return []
        data = resp.json()
        txs = data.get("result") or []
        if not isinstance(txs, list):
            logger.debug("Etherscan unexpected result type for %.8s: %s", address, type(txs))
            return []
        tokens: list[str] = []
        for tx in txs:
            if int(tx.get("timeStamp") or 0) < cutoff_ts:
                continue
            # Only count transfers into the wallet (buys)
            if (tx.get("to") or "").lower() != address.lower():
                continue
            contract = (tx.get("contractAddress") or "").lower()
            if contract:
                tokens.append(contract)
        logger.debug("Etherscan %.8s (%s): %d recent token(s) found", address, chain, len(tokens))
        return tokens
    except requests.RequestException as exc:
        logger.error("Etherscan request error for %.8s: %s", address, exc)
        return []


# ── Public API ─────────────────────────────────────────────────────────────────

def find_tokens_with_smart_money(
    lookback_hours: Optional[int] = None,
) -> dict[tuple[str, str], list[str]]:
    """
    Iterate SMART_WALLETS, fetch recent buys for each, and aggregate.

    Returns a mapping of:
      {(chain, token_addr_lower): [sorted wallet labels]}

    Only tokens bought by ≥ SMART_MONEY["min_smart_wallets_buying"] distinct
    wallets are included.  Returns {} immediately when SMART_WALLETS is empty.
    """
    if not config.SMART_WALLETS:
        logger.debug("SMART_WALLETS list is empty — smart-money tracking skipped")
        return {}

    lb = lookback_hours if lookback_hours is not None else config.SMART_MONEY["lookback_hours"]
    min_wallets: int = config.SMART_MONEY["min_smart_wallets_buying"]

    # Accumulate: (chain, token_lower) → set of wallet labels that bought it
    raw: dict[tuple[str, str], set[str]] = {}

    for label, chain, address in config.SMART_WALLETS:
        chain_lc = chain.lower()
        tokens: list[str] = []

        if chain_lc == "solana":
            tokens = _birdeye_wallet_tokens(address, lb)
        elif chain_lc in _ETHERSCAN_CHAIN_IDS:
            tokens = _etherscan_wallet_tokens(chain_lc, address, lb)
        else:
            logger.warning("Unsupported chain '%s' for smart-wallet '%s'", chain, label)

        for token_addr in tokens:
            key = (chain_lc, token_addr)
            raw.setdefault(key, set()).add(label)

        time.sleep(1)  # free-tier courtesy delay between wallets

    # Filter to tokens that met the minimum-wallet threshold
    result: dict[tuple[str, str], list[str]] = {
        k: sorted(v)
        for k, v in raw.items()
        if len(v) >= min_wallets
    }

    if result:
        logger.info(
            "Smart money: %d token(s) bought by ≥%d tracked wallets",
            len(result),
            min_wallets,
        )
    else:
        logger.debug("Smart money: no tokens cleared the minimum wallet threshold (%d)", min_wallets)

    return result
