"""
scorer.py — three independent scoring strategies.

Each strategy function returns (score: float, reasons: list[str]).
score_coin() applies all three and returns the best result as a dict,
or None if no strategy clears its threshold.

Score ranges: 0–100 (can theoretically exceed 100 before capping, but
thresholds are generous enough that a raw value is fine).
"""

import logging
from typing import Optional

import config

logger = logging.getLogger(__name__)


# ── Internal helpers ───────────────────────────────────────────────────────────

def _g(pair: dict, key: str, default=None):
    """Safe getter: returns default when key is missing OR value is None."""
    v = pair.get(key)
    return v if v is not None else default


def _vol_liq_ratio(pair: dict) -> Optional[float]:
    vol = _g(pair, "volume_24h", 0.0)
    liq = _g(pair, "liquidity_usd", 0.0)
    if liq and liq > 0:
        return vol / liq
    return None


# ── EARLY DETECTION ────────────────────────────────────────────────────────────

def score_early(pair: dict) -> tuple[float, list[str]]:
    """
    Score a coin on the early-detection strategy.

    Gate conditions (any failure → score 0):
      - Age 2–72 h
      - Liquidity ≥ $30k
      - Buy/sell ratio ≥ 1.2×
      - 24h txns ≥ 200
    """
    cfg = config.EARLY
    reasons: list[str] = []
    score = 0.0

    age = _g(pair, "age_hours", 0.0)
    liq = _g(pair, "liquidity_usd", 0.0)
    txns = _g(pair, "txns_24h", 0)
    buys = _g(pair, "buys_24h", 0)
    sells = _g(pair, "sells_24h", 0)
    pc24 = _g(pair, "price_change_24h", 0.0)
    vlr = _vol_liq_ratio(pair)

    # ── Gate conditions ────────────────────────────────────────────────────────
    if age is None or not (cfg["min_age_hours"] <= age <= cfg["max_age_hours"]):
        return 0.0, []
    if liq < cfg["min_liquidity"]:
        return 0.0, []
    buys_to_sells = (buys / sells) if sells and sells > 0 else (float(buys) if buys else 0.0)
    if buys_to_sells < cfg["min_buys_to_sells_ratio"]:
        return 0.0, []
    if txns < cfg["min_txns_24h"]:
        return 0.0, []

    # ── Age sweet spot ─────────────────────────────────────────────────────────
    if 6 <= age <= 24:
        score += 25
        reasons.append(f"age sweet-spot ({age:.0f}h)")
    elif 2 <= age < 6:
        score += 15
        reasons.append(f"very fresh ({age:.1f}h)")
    else:
        # 24–72h: taper linearly 25 → 0
        taper = 25.0 * (1.0 - (age - 24.0) / 48.0)
        points = max(taper, 0.0)
        score += points
        if points >= 10:
            reasons.append(f"aging but eligible ({age:.0f}h)")

    # ── Liquidity ──────────────────────────────────────────────────────────────
    if 50_000 <= liq <= 500_000:
        score += 20
        reasons.append(f"healthy liq (${liq/1_000:.0f}k)")
    elif liq > 500_000:
        score += 15
        reasons.append(f"deep liq (${liq/1_000:.0f}k)")
    else:
        score += 10

    # ── Buy / sell ratio ───────────────────────────────────────────────────────
    if buys_to_sells >= 2.0:
        score += 20
        reasons.append(f"strong buy pressure ({buys_to_sells:.1f}x)")
    elif buys_to_sells >= 1.5:
        score += 15
        reasons.append(f"buy pressure ({buys_to_sells:.1f}x)")
    elif buys_to_sells >= 1.2:
        score += 10
        reasons.append(f"mild buy pressure ({buys_to_sells:.1f}x)")

    # ── Transaction activity ───────────────────────────────────────────────────
    if txns >= 1_000:
        score += 15
        reasons.append(f"high activity ({txns} txns)")
    elif txns >= 500:
        score += 10
        reasons.append(f"good activity ({txns} txns)")
    elif txns >= 200:
        score += 5

    # ── Vol / liq ratio ────────────────────────────────────────────────────────
    if vlr is not None:
        if config.MIN_VOL_LIQ_RATIO <= vlr <= 5.0:
            score += 10
            reasons.append(f"healthy vol/liq ({vlr:.1f}x)")
        elif vlr > config.MAX_VOL_LIQ_RATIO:
            score -= 20
            reasons.append(f"wash-trading risk (vol/liq {vlr:.1f}x)")

    # ── 24h price change ───────────────────────────────────────────────────────
    if 10 <= pc24 <= 100:
        score += 10
        reasons.append(f"+{pc24:.0f}% 24h")
    elif pc24 > 500:
        score -= 15
        reasons.append(f"parabolic {pc24:.0f}% — rug risk")

    return round(score, 1), reasons


# ── MOMENTUM ───────────────────────────────────────────────────────────────────

def score_momentum(pair: dict) -> tuple[float, list[str]]:
    """
    Score a coin on the momentum strategy.

    Hard rejects: mcap > $50M.
    Gate conditions: age ≥ 12h, liq ≥ $50k, vol ≥ $200k, 6h change 20–300%.
    """
    cfg = config.MOMENTUM
    reasons: list[str] = []
    score = 0.0

    age = _g(pair, "age_hours", 0.0)
    liq = _g(pair, "liquidity_usd", 0.0)
    vol = _g(pair, "volume_24h", 0.0)
    pc6 = _g(pair, "price_change_6h", 0.0)
    pc1 = _g(pair, "price_change_1h", 0.0)
    buys = _g(pair, "buys_24h", 0)
    sells = _g(pair, "sells_24h", 0)
    mcap = _g(pair, "market_cap")
    vlr = _vol_liq_ratio(pair)

    # ── Hard reject ────────────────────────────────────────────────────────────
    if mcap and mcap > config.MAX_MARKET_CAP_USD:
        return 0.0, []

    # ── Gate conditions ────────────────────────────────────────────────────────
    if age < cfg["min_age_hours"]:
        return 0.0, []
    if liq < cfg["min_liquidity"]:
        return 0.0, []
    if vol < cfg["min_volume_24h"]:
        return 0.0, []
    if not (cfg["min_price_change_6h_pct"] <= pc6 <= cfg["max_price_change_6h_pct"]):
        return 0.0, []

    # ── 6h change quality ──────────────────────────────────────────────────────
    if 20 <= pc6 <= 60:
        score += 30
        reasons.append(f"sustainable 6h move ({pc6:.0f}%)")
    elif 60 < pc6 <= 150:
        score += 25
        reasons.append(f"strong 6h move ({pc6:.0f}%)")
    else:
        score += 15
        reasons.append(f"extended 6h move ({pc6:.0f}%)")

    # ── 1h momentum confirmation ───────────────────────────────────────────────
    if pc1 > 0:
        score += 10
        reasons.append(f"1h still climbing ({pc1:.0f}%)")
    else:
        score -= 5

    # ── Volume ─────────────────────────────────────────────────────────────────
    if vol >= 1_000_000:
        score += 20
        reasons.append(f"high vol (${vol/1_000:.0f}k)")
    elif vol >= 500_000:
        score += 15
        reasons.append(f"solid vol (${vol/1_000:.0f}k)")
    elif vol >= 200_000:
        score += 10

    # ── Buyer dominance ────────────────────────────────────────────────────────
    total = (buys or 0) + (sells or 0)
    if total > 0:
        buy_pct = buys / total * 100
        if buy_pct > 65:
            score += 20
            reasons.append(f"strong buyer dominance ({buy_pct:.0f}%)")
        elif buy_pct > 55:
            score += 10
            reasons.append(f"buyer majority ({buy_pct:.0f}%)")

    # ── Wash-trading penalty ───────────────────────────────────────────────────
    if vlr is not None and vlr > config.MAX_VOL_LIQ_RATIO:
        score -= 30
        reasons.append(f"wash-trading risk (vol/liq {vlr:.1f}x)")

    return round(score, 1), reasons


# ── SMART MONEY ────────────────────────────────────────────────────────────────

def score_smart_money(
    pair: dict,
    wallet_labels: list[str],
) -> tuple[float, list[str]]:
    """
    Score a coin on the smart-money strategy.

    Requires ≥ min_smart_wallets_buying distinct tracked wallets
    to have bought within the lookback window (verified upstream).
    """
    cfg = config.SMART_MONEY
    reasons: list[str] = []
    score = 0.0

    if len(wallet_labels) < cfg["min_smart_wallets_buying"]:
        return 0.0, []

    liq = _g(pair, "liquidity_usd", 0.0)
    mcap = _g(pair, "market_cap")

    # ── Base signal ────────────────────────────────────────────────────────────
    score += 30
    reasons.append(f"{len(wallet_labels)} tracked wallet(s) buying")

    # ── Wallet count bonus (capped at +40) ─────────────────────────────────────
    score += min(len(wallet_labels) * 15, 40)

    # ── Liquidity confidence ───────────────────────────────────────────────────
    if liq >= 100_000:
        score += 15
        reasons.append(f"good liq (${liq/1_000:.0f}k)")
    elif liq >= 50_000:
        score += 8

    # ── Early market-cap bonus ─────────────────────────────────────────────────
    if mcap and mcap < 10_000_000:
        score += 15
        reasons.append(f"micro-cap (${mcap/1_000:.0f}k mcap)")
    elif mcap and mcap < 50_000_000:
        score += 5

    return round(score, 1), reasons


# ── Composite entry point ──────────────────────────────────────────────────────

def score_coin(
    pair: dict,
    smart_wallet_labels: list[str] | None = None,
) -> Optional[dict]:
    """
    Apply all three strategies; return the best result as an enriched dict,
    or None if no strategy clears its threshold.
    """
    wallet_labels = smart_wallet_labels or []

    candidates: list[tuple[str, float, list[str]]] = []

    e_score, e_reasons = score_early(pair)
    if e_score >= config.EARLY["alert_threshold"]:
        candidates.append(("early", e_score, e_reasons))

    m_score, m_reasons = score_momentum(pair)
    if m_score >= config.MOMENTUM["alert_threshold"]:
        candidates.append(("momentum", m_score, m_reasons))

    sm_score, sm_reasons = score_smart_money(pair, wallet_labels)
    if sm_score >= config.SMART_MONEY["alert_threshold"]:
        candidates.append(("smart_money", sm_score, sm_reasons))

    if not candidates:
        return None

    strategy, score, reasons = max(candidates, key=lambda x: x[1])
    logger.debug(
        "score_coin %s/%s → strategy=%s score=%.1f",
        pair.get("chain"),
        pair.get("symbol"),
        strategy,
        score,
    )

    return {
        **pair,
        "strategy": strategy,
        "score": score,
        "reasons": reasons,
        "smart_wallet_labels": wallet_labels if strategy == "smart_money" else [],
    }
