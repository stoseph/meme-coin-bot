# Memecoin Scanner Bot

A Telegram bot that scans Solana, Ethereum, and Base for early memecoin
opportunities.  Runs 3× daily via an internal APScheduler (9 AM, 2 PM, 8 PM ET),
scores coins across three independent strategies, and sends alerts only when
signals cross a threshold.

## Architecture

```
                ┌─────────────────────────────────────────┐
                │             scheduler.py                 │
                │  BlockingScheduler (America/New_York)    │
                │    09:00  run_scan(summary=False)        │
                │    14:00  run_scan(summary=False)        │
                │    20:00  run_scan(summary=True)         │
                └──────────────┬──────────────────────────┘
                               │ calls
                ┌──────────────▼──────────────────────────┐
                │              scanner.py                  │
                │  gather_candidates()                     │
                │    ├─ DexScreener boosted lists          │
                │    │    └─ hydrate via /token-pairs      │
                │    └─ GeckoTerminal trending+new         │
                │         └─ hydrate new via DexScreener   │
                │  find_tokens_with_smart_money()          │
                │    ├─ Birdeye  (Solana wallets)          │
                │    └─ Etherscan v2 (EVM wallets)         │
                │  scorer.score_coin()  per candidate      │
                │    ├─ EARLY   threshold 60               │
                │    ├─ MOMENTUM threshold 65              │
                │    └─ SMART MONEY threshold 70           │
                │  dedupe → sort → cap 8 → send/persist   │
                └─────────────────────────────────────────┘
                               │
                    ┌──────────▼──────────┐
                    │   notifier.py        │
                    │  MarkdownV2 format   │
                    │  api.telegram.org    │
                    └─────────────────────┘
                               │
                    ┌──────────▼──────────┐
                    │   storage.py         │
                    │   SQLite (WAL)       │
                    │   ./data/scanner.db  │
                    └─────────────────────┘
```

## Quick start

**1. Clone and install**

```bash
git clone <your-repo>
cd memecoin-bot
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

**2. Create your bot**

- Message `@BotFather` on Telegram → `/newbot` → copy the token.
- Start a conversation with your new bot (or add it to a group).
- Find your chat ID:

```bash
curl "https://api.telegram.org/bot<TOKEN>/getUpdates" | python -m json.tool
# look for: result[0].message.chat.id
```

**3. Configure**

```bash
cp .env.example .env
# edit .env: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
```

**4. Test locally**

```bash
# Full dry-run: hits live APIs, prints formatted alerts, no DB/Telegram
python scanner.py --dry-run

# Dry-run in evening-summary mode
python scanner.py --dry-run --summary

# Real one-off run (writes DB, sends Telegram)
python scanner.py

# Start the scheduler (runs until Ctrl+C; use this for production)
python scheduler.py
```

## Entrypoints

| Command | Purpose |
|---|---|
| `python scheduler.py` | **Production** — always-on, fires scans at 9 AM / 2 PM / 8 PM ET |
| `python scanner.py` | **Manual / testing** — one-off scan and exit |
| `python scanner.py --dry-run` | Local testing, no Telegram / no DB writes |
| `python scanner.py --summary` | Force an evening-summary run |

## Strategies

| Strategy | Threshold | Key signal |
|---|---|---|
| 🟢 EARLY GEM | 60/100 | Age 2–72h, buy pressure, healthy liquidity |
| 🟡 MOMENTUM | 65/100 | 6h price +20–300%, volume confirmation |
| 🔥 SMART MONEY | 70/100 | ≥2 tracked wallets bought in last 12h |

## Smart-money setup

By default `SMART_WALLETS` in `config.py` is empty — the strategy produces
no results until you populate it with real addresses.

1. Find interesting wallets on [Lookonchain](https://lookonchain.com) or
   [Nansen](https://nansen.ai).
2. Add entries to `SMART_WALLETS` in `config.py`:
   ```python
   SMART_WALLETS = [
       ("whale_sol_1", "solana",   "ADDRESS..."),
       ("whale_eth_1", "ethereum", "0xADDRESS..."),
   ]
   ```
3. Set `BIRDEYE_API_KEY` (Solana) and/or `ETHERSCAN_API_KEY` (EVM) in `.env`.

## Tuning

All thresholds live in `config.py`.  Key levers:

- **Too many false positives**: raise `alert_threshold` values or increase
  `min_liquidity` / `min_volume_24h`.
- **Missing opportunities**: lower thresholds or expand `CHAINS`.
- **Spam from repeated tokens**: `DEDUPE_WINDOW_HOURS` defaults to 24h.
- **Wash-trading noise**: `MAX_VOL_LIQ_RATIO` penalises high vol/liq ratios.

## Caveats

- **Rugs will slip through.**  This surfaces candidates, not buy signals.
  Always do your own research.
- **Memecoins are negative-sum on average.**  Most tokens go to zero.
  Size any position you take accordingly — treat this as entertainment money.
- **Free APIs have rate limits.**  If you scale up scanned chains or wallet
  counts you may hit 429s; the bot backs off automatically but may skip tokens.
- **Smart money ≠ safe money.**  Even sophisticated wallets get rugged.

## Project structure

```
memecoin-bot/
├── scheduler.py        production entrypoint — always-on APScheduler
├── scanner.py          one-off scan entrypoint (CLI / testing)
├── scorer.py           three-strategy composite scoring
├── notifier.py         Telegram MarkdownV2 formatting + dispatch
├── storage.py          SQLite deduplication + alert history
├── config.py           all tunable thresholds + wallet list
├── sources/
│   ├── dexscreener.py  primary metrics source
│   ├── geckoterminal.py discovery-only (trending + new pools)
│   └── smart_wallets.py Birdeye + Etherscan wallet tracking
├── requirements.txt
├── railway.json        Nixpacks build config
├── .env.example
└── DEPLOY.md           Railway single-service setup guide
```
