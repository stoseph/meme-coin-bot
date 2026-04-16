"""
sources/geckoterminal.py — discovery-only data source.

Used to surface trending and newly-listed tokens that may not yet
appear in DexScreener's boost lists.  Metrics are NOT taken from
GeckoTerminal — discovered addresses are hydrated via DexScreener.

Rate limit: 30 req/min free tier → 2.1s sleep between calls.

Chain mapping (our name → GeckoTerminal network slug):
  solana   → solana
  ethereum → eth
  base     → base
"""

import logging
import time
from typing import Optional

import requests

import config

logger = logging.getLogger(__name__)

BASE_URL = "https://api.geckoterminal.com/api/v2"

_CHAIN_MAP: dict[str, str] = {
    "solana": "solana",
    "ethereum": "eth",
    "base": "base",
}

_RATE_SLEEP = 2.1  # seconds between requests to stay under 30/min

_SESSION = requests.Session()
_SESSION.headers.update(
    {
        "Accept": "application/json;version=20230302",
        "User-Agent": config.USER_AGENT,
    }
)


def _get(path: str) -> Optional[dict]:
    """GET a GeckoTerminal endpoint; return parsed JSON or None on error."""
    url = BASE_URL + path
    try:
        resp = _SESSION.get(url, timeout=config.HTTP_TIMEOUT)
        if resp.status_code == 429:
            logger.warning("GeckoTerminal 429 on %s — sleeping 10s", path)
            time.sleep(10)
            return None
        if resp.status_code == 404:
            logger.debug("GeckoTerminal 404: %s", path)
            return None
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as exc:
        logger.error("GeckoTerminal request error (%s): %s", path, exc)
        return None


def _extract_base_token_address(pool: dict) -> Optional[str]:
    """
    Extract the base token address from a pool's relationship data.

    GeckoTerminal encodes token IDs as "{network}_{address}", e.g.
    "solana_So11111111111111111111111111111111111111112".
    We split on the first underscore and return the address portion.
    """
    rels = pool.get("relationships") or {}
    base_token_rel = rels.get("base_token") or {}
    token_data = base_token_rel.get("data") or {}
    token_id: str = token_data.get("id", "")
    if "_" not in token_id:
        return None
    _, addr = token_id.split("_", 1)
    return addr.lower() if addr else None


def fetch_trending_token_addresses(
    chains: list[str] | None = None,
) -> list[tuple[str, str]]:
    """
    Fetch token addresses from trending_pools and new_pools for each chain.

    Returns a deduplicated list of (our_chain, token_address) tuples.
    The caller is responsible for hydrating metrics via DexScreener.
    """
    target_chains = chains or config.CHAINS
    seen: set[tuple[str, str]] = set()
    results: list[tuple[str, str]] = []

    for our_chain in target_chains:
        net = _CHAIN_MAP.get(our_chain)
        if not net:
            logger.warning("No GeckoTerminal network mapping for chain: %s", our_chain)
            continue

        for endpoint in ("trending_pools", "new_pools"):
            path = f"/networks/{net}/{endpoint}"
            data = _get(path)
            time.sleep(_RATE_SLEEP)  # always sleep, even on error, to honour rate limit

            if not data:
                continue

            pools: list[dict] = data.get("data") or []
            for pool in pools:
                addr = _extract_base_token_address(pool)
                if not addr:
                    continue
                key = (our_chain, addr)
                if key not in seen:
                    seen.add(key)
                    results.append(key)

            logger.debug(
                "GeckoTerminal %s/%s → %d pools parsed",
                our_chain,
                endpoint,
                len(pools),
            )

    logger.info("GeckoTerminal: %d unique token addresses discovered", len(results))
    return results
