"""
notifier.py — Telegram MarkdownV2 formatting and message dispatch.

Key rules for MarkdownV2:
  • Special chars _*[]()~`>#+=|{}.!\\- must be escaped with a backslash
    in user-supplied text.
  • URL portions inside [text](url) links are NOT escaped.
  • Structural chars for bold (*text*), italic (_text_), code (`text`),
    and links ([t](u)) are NOT escaped — they are the formatting.
"""

import logging
import re
import time
from typing import Optional

import requests

import config

logger = logging.getLogger(__name__)

_EMOJI: dict[str, str] = {
    "early": "🟢",
    "momentum": "🟡",
    "smart_money": "🔥",
}
_LABEL: dict[str, str] = {
    "early": "EARLY GEM",
    "momentum": "MOMENTUM",
    "smart_money": "SMART MONEY",
}

# All MarkdownV2 special characters that must be escaped in plain text
_MV2_RE = re.compile(r"([_*\[\]()~`>#+=|{}.!\\-])")


def _esc(text: str) -> str:
    """Escape user-supplied text for safe use in a MarkdownV2 message."""
    return _MV2_RE.sub(r"\\\1", str(text))


def _format_usd(n: Optional[float]) -> str:
    """Format a dollar amount with compact suffix."""
    if n is None:
        return "N/A"
    if n >= 1_000_000:
        return f"${n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"${n / 1_000:.0f}k"
    if n >= 1:
        return f"${n:.2f}"
    # Sub-dollar: up to 6 significant decimals, trailing zeros trimmed
    return f"${n:.6f}".rstrip("0").rstrip(".")


def _format_pct(v: Optional[float]) -> str:
    """Format a percentage change with explicit sign."""
    if v is None:
        return "N/A"
    sign = "+" if v >= 0 else ""
    return f"{sign}{v:.1f}%"


def _action_links(chain: str, token_address: str, pair_url: str) -> str:
    """Build the four MarkdownV2 inline action links for a token."""
    addr = token_address
    chain_lc = chain.lower()
    chart = pair_url or f"https://dexscreener.com/{chain_lc}/{addr}"

    if chain_lc == "solana":
        buy = f"https://jup.ag/swap/SOL-{addr}"
        rugcheck = f"https://rugcheck.xyz/tokens/{addr}"
        holders = f"https://solscan.io/token/{addr}#holders"
    elif chain_lc == "ethereum":
        buy = f"https://app.uniswap.org/#/swap?outputCurrency={addr}"
        rugcheck = f"https://tokensniffer.com/token/eth/{addr}"
        holders = f"https://etherscan.io/token/{addr}#balances"
    else:  # base
        buy = f"https://app.uniswap.org/#/swap?outputCurrency={addr}&chain=base"
        rugcheck = f"https://tokensniffer.com/token/base/{addr}"
        holders = f"https://basescan.org/token/{addr}#balances"

    # URLs inside [text](url) are not MarkdownV2-escaped
    return (
        f"[Chart]({chart}) "
        f"[Buy]({buy}) "
        f"[RugCheck]({rugcheck}) "
        f"[Holders]({holders})"
    )


def format_alert(alert: dict) -> str:
    """
    Render a single scored coin as a MarkdownV2 Telegram message.

    Template (MarkdownV2 special chars shown escaped as they appear in output)::

      {emoji} *{LABEL}* — `${symbol}` \\({Chain}\\)
      Price: {price} \\| Liq: {liq} \\| Mcap: {mcap}
      Age: {age}h \\| 6h: {+N}% \\| 24h: {+N}%
      Score: *{score}/100*
      [Wallets: label1, label2]   <- only when smart_money
      _{reason1} • {reason2} • ..._
      [Chart](...) [Buy](...) [RugCheck](...) [Holders](...)
    """
    strategy = alert.get("strategy", "early")
    emoji = _EMOJI.get(strategy, "🔔")
    label = _LABEL.get(strategy, strategy.upper())

    symbol = _esc(alert.get("symbol") or "???")
    chain_display = _esc((alert.get("chain") or "").capitalize())

    price = _esc(_format_usd(alert.get("price_usd")))
    liq = _esc(_format_usd(alert.get("liquidity_usd")))
    mcap = _esc(_format_usd(alert.get("market_cap")))
    age = _esc(f"{alert.get('age_hours', 0):.1f}")
    pc6 = _esc(_format_pct(alert.get("price_change_6h")))
    pc24 = _esc(_format_pct(alert.get("price_change_24h")))
    score = round(alert.get("score", 0))

    lines: list[str] = [
        f"{emoji} *{label}* — `${symbol}` \\({chain_display}\\)",
        f"Price: {price} \\| Liq: {liq} \\| Mcap: {mcap}",
        f"Age: {age}h \\| 6h: {pc6} \\| 24h: {pc24}",
        f"Score: *{score}/100*",
    ]

    wallets: list[str] = alert.get("smart_wallet_labels") or []
    if wallets:
        wallet_str = ", ".join(_esc(w) for w in wallets)
        lines.append(f"Wallets: {wallet_str}")

    reasons: list[str] = alert.get("reasons") or []
    if reasons:
        reason_text = " • ".join(_esc(r) for r in reasons[:4])
        lines.append(f"_{reason_text}_")

    lines.append(
        _action_links(
            alert.get("chain", ""),
            alert.get("token_address", ""),
            alert.get("url", ""),
        )
    )

    return "\n".join(lines)


def format_summary(alerts_today: list[dict], scans_run: int) -> str:
    """
    Render the evening digest.

    Empty day  → brief "nothing found" notice.
    Alerts day → grouped by strategy, top 5 each.
    """
    scans_str = _esc(str(scans_run))

    if not alerts_today:
        return (
            f"📭 *Evening Summary*\n"
            f"Scanned {scans_str}x today — no alerts crossed threshold\\."
        )

    count = _esc(str(len(alerts_today)))
    lines: list[str] = [f"📊 *Evening Summary* — {count} alert\\(s\\) today\n"]

    groups: dict[str, list[dict]] = {}
    for a in alerts_today:
        groups.setdefault(a.get("strategy", "early"), []).append(a)

    for strategy, items in groups.items():
        emoji = _EMOJI.get(strategy, "🔔")
        label = _LABEL.get(strategy, strategy.upper())
        lines.append(f"{emoji} *{label}* — {len(items)} alert\\(s\\)")
        for item in items[:5]:
            sym = _esc(item.get("symbol") or "???")
            chain = _esc((item.get("chain") or "").capitalize())
            sc = round(item.get("score", 0))
            lines.append(f"  • `${sym}` \\({chain}\\) — {sc}/100")
        lines.append("")

    return "\n".join(lines).rstrip()


def send_telegram(text: str, dry_run: bool = False) -> bool:
    """
    Send *text* via the Telegram Bot API.

    - Splits messages longer than 3900 chars on blank-line boundaries.
    - Falls back to plain text if MarkdownV2 parse fails.
    - Returns True when every chunk was delivered successfully.
    """
    if dry_run:
        print("── Telegram message (dry-run) " + "─" * 40)
        print(text)
        print("─" * 70)
        return True

    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        logger.error("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not configured")
        return False

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    chunks = _split_message(text, max_len=3900)

    success = True
    for idx, chunk in enumerate(chunks):
        ok = _send_chunk(url, chunk)
        if not ok:
            success = False
        if idx < len(chunks) - 1:
            time.sleep(0.5)

    return success


def _send_chunk(url: str, text: str) -> bool:
    """Send one chunk as MarkdownV2; retry as plain text on parse error."""
    payload = {
        "chat_id": config.TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "MarkdownV2",
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=config.HTTP_TIMEOUT)
        data = resp.json()
        if not data.get("ok"):
            err = data.get("description", "")
            if "can't parse entities" in err.lower():
                logger.warning("MarkdownV2 parse error — retrying as plain text: %s", err)
                return _send_plain(url, text)
            logger.error("Telegram API error: %s", err)
            return False
        return True
    except requests.RequestException as exc:
        logger.error("Telegram request failed: %s", exc)
        return False


def _send_plain(url: str, text: str) -> bool:
    """Fallback: unescape backslash sequences and strip markdown punctuation."""
    plain = re.sub(r"\\(.)", r"\1", text)
    plain = re.sub(r"[*_`]", "", plain)
    payload = {
        "chat_id": config.TELEGRAM_CHAT_ID,
        "text": plain,
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=config.HTTP_TIMEOUT)
        return resp.json().get("ok", False)
    except requests.RequestException as exc:
        logger.error("Telegram plain-text fallback failed: %s", exc)
        return False


def _split_message(text: str, max_len: int = 3900) -> list[str]:
    """Split a long message into chunks, preferring blank-line break points."""
    if len(text) <= max_len:
        return [text]

    chunks: list[str] = []
    current_parts: list[str] = []
    current_len = 0

    for para in text.split("\n\n"):
        block = para + "\n\n"
        if current_len + len(block) > max_len and current_parts:
            chunks.append("".join(current_parts).rstrip())
            current_parts = []
            current_len = 0
        current_parts.append(block)
        current_len += len(block)

    if current_parts:
        chunks.append("".join(current_parts).rstrip())

    return chunks or [text[:max_len]]
