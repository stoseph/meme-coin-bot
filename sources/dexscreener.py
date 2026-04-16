"""
sources/dexscreener.py — primary data source.

Endpoints used (no API key required):
  GET /token-boosts/latest/v1       recently boosted tokens
  GET /token-boosts/top/v1          most-boosted tokens
  GET /token-pairs/v1/{chain}/{addr} full pair data for one token

Strategy:
  1. Pull both boost lists, dedupe by (chain, tokenAddress).
  2. For each unique token, hydrate via /token-pairs; keep most-liquid pair.
  3. Apply baseline filters (chain allow-list, min liq, min vol).
"""

import logging
import time
from typing import Optional

import requests

import config

logger = logging.getLogger(__name__)

BASE_URL = "https://api.dexscreener.com"

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": config.USER_AGENT})


# ── HTTP helpers ───────────────────────────────────────────────────────────────

def _get(path: str, params: dict | None = None) -> Optional[dict | list]:
    """GET with one 429-retry; returns parsed JSON or None on any error."""
    url = BASE_URL + path
    for attempt in range(2):
        try:
            resp = _SESSION.get(url, params=params, timeout=config.HTTP_TIMEOUT)
            if resp.status_code == 429:
                logger.warning("DexScreener 429 on %s — sleeping 5s (attempt %d)", path, attempt + 1)
                time.sleep(5)
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as exc:
            logger.error("DexScreener request error (%s): %s", path, exc)
            return None
    logger.error("DexScreener gave up after retries: %s", path)
    return None


# ── Normalisation ──────────────────────────────────────────────────────────────

def _safe_float(v) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def normalize_pair(pair: dict) -> dict:
    """
    Flatten a raw DexScreener pair object into the canonical schema used
    throughout the codebase.

    All numeric fields default to None when absent; callers should use
    `or 0` / `or 0.0` for arithmetic.
    """
    base = pair.get("baseToken") or {}
    price_changes = pair.get("priceChange") or {}
    volume = pair.get("volume") or {}
    liquidity = pair.get("liquidity") or {}
    txns = pair.get("txns") or {}

    h24 = txns.get("h24") or {}
    h1 = txns.get("h1") or {}
    buys_24h: int = int(h24.get("buys") or 0)
    sells_24h: int = int(h24.get("sells") or 0)
    txns_1h: int = int((h1.get("buys") or 0)) + int((h1.get("sells") or 0))

    created_ms = pair.get("pairCreatedAt")
    age_hours: Optional[float] = None
    if created_ms:
        age_hours = (time.time() * 1_000 - float(created_ms)) / 3_600_000

    chain_id = (pair.get("chainId") or "").lower()

    return {
        "chain": chain_id,
        "dex": pair.get("dexId", ""),
        "pair_address": (pair.get("pairAddress") or "").lower(),
        "token_address": (base.get("address") or "").lower(),
        "symbol": base.get("symbol", ""),
        "name": base.get("name", ""),
        "price_usd": _safe_float(pair.get("priceUsd")),
        "price_change_5m": _safe_float(price_changes.get("m5")),
        "price_change_1h": _safe_float(price_changes.get("h1")),
        "price_change_6h": _safe_float(price_changes.get("h6")),
        "price_change_24h": _safe_float(price_changes.get("h24")),
        "volume_1h": _safe_float(volume.get("h1")),
        "volume_6h": _safe_float(volume.get("h6")),
        "volume_24h": _safe_float(volume.get("h24")),
        "liquidity_usd": _safe_float(liquidity.get("usd")),
        "market_cap": _safe_float(pair.get("marketCap")),
        "fdv": _safe_float(pair.get("fdv")),
        "buys_24h": buys_24h,
        "sells_24h": sells_24h,
        "txns_24h": buys_24h + sells_24h,
        "txns_1h": txns_1h,
        "age_hours": age_hours,
        "url": pair.get("url", ""),
    }


# ── Filters ────────────────────────────────────────────────────────────────────

def passes_baseline_filters(p: dict) -> bool:
    """
    Quick sanity checks before expensive scoring:
      - chain in allowed set
      - liquidity ≥ per-chain minimum
      - 24h volume ≥ global minimum
    """
    chain = p.get("chain", "")
    if chain not in config.CHAINS:
        return False
    min_liq = config.MIN_LIQUIDITY_USD.get(chain, 25_000)
    if (p.get("liquidity_usd") or 0) < min_liq:
        return False
    if (p.get("volume_24h") or 0) < config.MIN_VOLUME_24H_USD:
        return False
    return True


# ── Public API ─────────────────────────────────────────────────────────────────

def fetch_pairs_for_token(chain: str, token_address: str) -> list[dict]:
    """Return a list of normalized pairs for a token address, or []."""
    data = _get(f"/token-pairs/v1/{chain}/{token_address}")
    if data is None:
        return []
    if isinstance(data, list):
        raw_pairs = data
    elif isinstance(data, dict):
        raw_pairs = data.get("pairs") or []
    else:
        return []
    return [normalize_pair(p) for p in raw_pairs if p]


def _best_pair(pairs: list[dict]) -> Optional[dict]:
    """Return the pair with the highest liquidity, or the first if none have it."""
    liquid = [p for p in pairs if p.get("liquidity_usd")]
    if liquid:
        return max(liquid, key=lambda p: p["liquidity_usd"])
    return pairs[0] if pairs else None


def fetch_candidates(chains: list[str] | None = None) -> list[dict]:
    """
    Pull the DexScreener boost lists, hydrate each token via /token-pairs,
    apply baseline filters, and return one (most-liquid) pair per token.

    Sleeps 0.25s between token hydrations to respect rate limits.
    """
    target_chains = set(chains or config.CHAINS)

    # Collect boosted token refs from both endpoints
    boosted_raw: list[dict] = []
    for path in ("/token-boosts/latest/v1", "/token-boosts/top/v1"):
        data = _get(path)
        if isinstance(data, list):
            boosted_raw.extend(data)
        elif isinstance(data, dict):
            boosted_raw.extend(data.get("tokens") or [])
        else:
            logger.warning("Unexpected response shape from %s", path)

    # Deduplicate by (chain, tokenAddress)
    seen: set[tuple[str, str]] = set()
    unique_tokens: list[tuple[str, str]] = []
    for item in boosted_raw:
        chain = (item.get("chainId") or "").lower()
        addr = (item.get("tokenAddress") or "").lower()
        if not chain or not addr or chain not in target_chains:
            continue
        key = (chain, addr)
        if key not in seen:
            seen.add(key)
            unique_tokens.append(key)

    logger.info("DexScreener: %d unique boosted tokens to hydrate across %s", len(unique_tokens), sorted(target_chains))

    candidates: list[dict] = []
    for idx, (chain, addr) in enumerate(unique_tokens):
        pairs = fetch_pairs_for_token(chain, addr)
        best = _best_pair(pairs)
        if best and passes_baseline_filters(best):
            candidates.append(best)
            logger.debug("Candidate accepted: %s/%s liq=$%.0f", chain, best.get("symbol"), best.get("liquidity_usd") or 0)
        if idx < len(unique_tokens) - 1:
            time.sleep(0.25)

    logger.info("DexScreener: %d candidates pass baseline filters", len(candidates))
    return candidates
