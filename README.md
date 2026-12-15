# AI Trading Bots Sandbox (Azure + AWS)

**An experimental, Always-Free multi-cloud AI trading sandbox comparing 14 autonomous LLM agents across strategies, models, and live market data feeds.**

All 14 bots write trades and portfolio snapshots to a unified **Azure Cosmos DB** database, exposed by a cached HTTP API and a real-time dashboard.

---

## Architecture

```mermaid
flowchart TD
    subgraph azure["Azure — Open & Close Strategists + Core Data"]
        DT["Daily Timer<br/>NYSE holiday guard<br/>10:00 AM & 3:30 PM ET"] --> EG["Event Grid"]
        EG --> AZ_OPEN["Open Bots (3)<br/>open_gemini · open_gptoss · open_qwen"]
        EG --> AZ_CLOSE["Close Strategists (3)<br/>close_gemini · close_gptoss · close_qwen"]
        AR["Daily Analysis Report<br/>Asymmetry scan + thesis"] --> COSMOS
    end

    subgraph aws["AWS — Scrapers & Signal Bots"]
        EB_FED["EventBridge ET<br/>06:50, 09:50, 12:50, 15:20"] --> FED["fed-scraper<br/>Fed RSS · FinancialJuice · Tavily"]
        EB_FLOW["EventBridge ET<br/>Every 15m, 09:00–16:45"] --> FLOW["flow-scraper<br/>Whale Score · Alarms · GEX & Walls"]
        FED --> S3[("S3 Signals Bucket<br/>30-day lifecycle")]
        FLOW --> S3
        FLOW --> COSMOS
        EB_BOTS["EventBridge ET<br/>09:40 / 10:00+ / 12:48 / 15:30+ / 15:50"] --> AWS_BOTS["Signal Bots (8)<br/>Fed (2) · Flow (3) · Confluence (3)"]
        S3 --> AWS_BOTS
    end

    AZ_OPEN --> COSMOS[("Azure Cosmos DB<br/>Trades · PortfolioHistory · Analyses · FlowSignals")]
    AZ_CLOSE --> COSMOS
    AWS_BOTS --> COSMOS

    COSMOS --> API["Azure API Function<br/>In-memory TTL + HTTP Cache-Control"]
    API --> FE["Next.js Dashboard on Vercel<br/>/, /analysis, /flow, /schedule"]
```

---

## The 14 Trading Bots

Every bot starts with **$100,000** simulated cash, can go **long, short, or flat**, and chooses leverage from **1.0x (spot) up to 10.0x (margin)** (capped by each strategy's rules).

### Azure Functions (6 Bots — Event Grid)

| Bot | Session (ET) | Provider / Model | Strategy |
| :--- | :--- | :--- | :--- |
| `open_gemini` | Open (`10:00 AM`) | Gemini (`gemini-2.5-flash`) | Autonomous open-ended trader |
| `open_gptoss` | Open (`10:00 AM`) | Groq (`openai/gpt-oss-120b`) | Autonomous open-ended trader |
| `open_qwen` | Open (`10:00 AM`) | Groq (`qwen/qwen3.8-27b`) | Autonomous open-ended trader |
| `close_gemini` | Close (`3:30 PM`) | Gemini (`gemini-2.5-flash`) | Post-Earnings Announcement Drift (PEAD) & EOD catalyst accumulation |
| `close_gptoss` | Close (`3:30 PM`) | Groq (`openai/gpt-oss-120b`) | Macro regime & institutional sector rotation |
| `close_qwen` | Close (`3:30 PM`) | Groq (`qwen/qwen3.8-27b`) | EOD panic overreaction & sentiment reversal |

### AWS Lambda (8 Bots — DST-Aware EventBridge `America/New_York`)

| Bot | Schedules (ET) | Provider / Model | Strategy |
| :--- | :--- | :--- | :--- |
| `fed_gemini` | `10:00 AM` · `3:30 PM` | Gemini (`gemini-3.8-flash`) | Forward-looking Fed surprise vs. priced-in rates & QE/QT |
| `fed_gptoss` | `10:00 AM` · `3:30 PM` | Groq (`openai/gpt-oss-120b`) | Forward-looking Fed surprise vs. priced-in rates & QE/QT |
| `flow_gemini` | `10:06 AM` · `3:36 PM` | Gemini (`gemini-3.8-flash`) | Composite Whale Score (`0–10`), all DTEs, `[ASK]` sweeps vs overwrites |
| `flow_qwen` | `10:00 AM` · `3:30 PM` | Groq (`qwen/qwen3.8-27b`) | Composite Whale Score (`0–10`), all DTEs, `[ASK]` sweeps vs overwrites |
| `flow_short_gptoss` | `9:40 AM` · `12:48 PM` · `3:50 PM` | Groq (`openai/gpt-oss-120b`) | Short-DTE (`0–7d`) tactical flow & weekly gamma/wall momentum (3×/day) |
| `conf_gemini` | `10:12 AM` · `3:42 PM` | Gemini (`gemini-3.8-flash`) | High-conviction confluence (forward Fed surprise + directional whale flow) |
| `conf_gptoss` | `10:02 AM` · `3:32 PM` | Groq (`openai/gpt-oss-120b`) | High-conviction confluence (forward Fed surprise + directional whale flow) |
| `conf_qwen` | `10:06 AM` · `3:36 PM` | Groq (`qwen/qwen3.8-27b`) | High-conviction confluence (forward Fed surprise + directional whale flow) |

---

## Pre-Scraped Signal Pipelines (AWS)

To keep free-tier LLM and Tavily usage minimal, two dedicated AWS Lambda scrapers build daily JSON context files in S3 using DST-aware `America/New_York` EventBridge rules:

1. **`fed-scraper`** (`06:50`, `09:50` T-10m pre-open, `12:50`, and `15:20` T-10m pre-close ET Mon–Fri):
   - Official Federal Reserve RSS feeds (`speeches.xml`, `press_monetary.xml`) with parsed speech text excerpts
   - Real-time FinancialJuice RSS (`Fed's <Member>:` quotes) matched across FOMC participants
   - Fresh Tavily market-pricing & QE/QT balance-sheet queries (`topic="news"`, `days=3`)
   - Merges and deduplicates runs across the day into S3 right ahead of both Fed & Confluence bot windows.
2. **`flow-scraper`** (every 15 min across `09:00–16:45 ET` Mon–Fri, deployed locally):
   - Scans the liquid equity/ETF universe for unusual options contracts (`≤ 5%` ITM, `Vol/OI ≥ 2.0x`), extracting individual single-leg `SWEEP`/`BLOCK` prints (`0–7d` and `7–60d`), excluding multi-leg spreads from directional scoring
   - Ranks every print using a normalized **Composite Whale Score (`0–10`)** weighting relative `tkPrem%` (% of ticker daily option $), `print/OI`, `dayVol%`, execution urgency (`SWEEP`/`ASK`), and raw `$`, flagging high-conviction directional triggers symmetrically across calls and puts with **`unusual_alarm`** (`W ≥ 6.3`)
   - Enriches with full-chain put/call ratios, `IV30`, `NetGEX`, Call/Put Walls, `[ASK]/[BID]/[MID]` lean, market-wide ratios, and short sale volume %, writing to S3 and Azure Cosmos DB (`FlowSignals`) for `/api/flow`.

---

## Multi-Market Execution, API & Caching

- **Multi-Market Routing**: Each LLM decision outputs a `"type"` (`"stock"`, `"etf"`, `"crypto"`, `"forex"`, `"brazil"`), routing directly to **Finnhub** (US equities/ETFs), **Coinbase / Binance** (24/7 crypto), or **Yahoo Finance** (B3 `.SA`, forex `=X`, and fallback) to prevent cross-market ticker collisions.
- **Execution Quote Boundary**: Trades only execute if the symbol resolves to a valid live quote. Holding is implicit; near-duplicate target notionals (within 2%) are ignored.
- **API Caching (`functions/api`)**:
  - **In-memory worker TTL cache**: `60s` for live ticker prices (`15s` negative cache for failed lookups), `300s` for candle histories, and `60s–300s` for pre-serialized endpoint JSON (`/leaderboard`, `/trades`, `/portfolio-history`, `/analysis`, `/analysis/dates`, `/analysis/outcomes`, `/flow`, `/flow/dates`).
  - **HTTP `Cache-Control`**: Responses include `public, max-age=..., stale-while-revalidate=...` and `X-Cache: HIT|MISS` headers so browser refreshes don't hammer Finnhub, Yahoo, Coinbase, or Cosmos DB. Append `?fresh=1` to bypass the endpoint cache. `/api/negotiate` remains uncached for Web PubSub tokens.

---

## Repository Structure

```text
terraform/               # Azure infra (Functions, Event Grid, Cosmos DB, Web PubSub)
terraform-aws/           # AWS infra (Lambdas, S3 signal bucket, EventBridge Scheduler)
functions/
  daily-timer/           # Azure timer trigger with NYSE holiday guard → Event Grid
  bot/                   # Azure bot handler (6 open/close bots)
  analysis-report/       # Daily market asymmetry report generator
  api/                   # Cached REST API + Web PubSub negotiate
functions-aws/
  fed-scraper/           # Fed speeches, FinancialJuice RSS & Tavily news → S3
  flow-scraper/          # Local-only options flow scraper → S3 & Cosmos DB
  bot-aws/               # AWS Lambda bot handler (8 Fed/Flow/Short-DTE/Confluence bots)
scripts/
  backtest.py            # Local multi-session backtester & analysis tester
  publish_aws_bots.sh    # Package & deploy AWS Lambda code updates
frontend/                # Reference Next.js/TypeScript dashboard
```

---

## Reliability & Resilience

- **NYSE Holiday Guard**: Both Azure `daily-timer` and AWS `bot-aws` skip runs on US market holidays using built-in observed-day & Easter/Good Friday calendar rules.
- **Staggered Gemini Scheduling & Consistent Flash Fallback**: AWS Gemini bots are staggered (`10:00/06/12` open and `3:30/36/42 PM` close ET) to avoid simultaneous RPM spikes, retry `503` demand spikes with `10s → 20s → 40s` backoff (4 attempts per model; fast-bail on permanent daily quota), and cascade across full `flash` models only (`gemini-3.8-flash` → `gemini-3.6-flash` → `gemini-3.5-flash`) while logging the exact `usedModel`.
- **Token-Aware Context & On-Demand History Tool**: Turn 1 includes open position `entryReasoning` inline when under Groq token budget (`< 2,600` tokens) and compacts automatically when larger, while exposing a `get_trade_history` tool for on-demand inspection of past trades/entry theses.
- **Adaptive Signal Diversification**: Flow prompts enforce `<= 2` prints per ticker only on broad days (`>= 6` distinct strong tickers) and lift the cap to `4` on concentrated days.
- **Fresh News Filtering**: All Tavily searches enforce `topic="news"`, `days=5`, and social/profile domain exclusions (`tavily.com`, `linkedin.com`, `x.com`, `reddit.com`, etc.).
- **Backoff & JSON Recovery**: Automatic exponential backoff on transient rate limits and tolerant JSON extraction if an LLM wraps its decision in markdown or preamble.

---

## Always Free Resource Audit

### Azure
| Resource | Always Free? | Notes |
| :--- | :--- | :--- |
| Resource Group | Yes | No charge |
| Azure Functions (all apps) | Yes | 1M requests + 400,000 GB-s/month standing grant |
| Event Grid | Yes | 100,000 ops/month free (~200/month used) |
| Cosmos DB (`TradingBots`) | Yes | 1,000 RU/s + 25 GB standing free tier |
| Web PubSub (`Free_F1`) | Yes | Standing free SKU |
| Log Analytics / App Insights | Mostly | 5 GB ingestion/month free |
| Storage Account | No | Pay-as-you-go backing store (a few cents/month) |

### AWS
| Resource | Always Free? | Notes |
| :--- | :--- | :--- |
| AWS Lambda (10 functions) | Yes | 1M requests + 400,000 GB-s/month always free |
| EventBridge Scheduler | Yes | 14M invocations/month always free |
| S3 (`trading-bots-signals-*`) | Minimal | Tiny daily JSONs with 30-day expiration lifecycle |

---

## Deployment & Local Testing

### Deploy Changes
- **Azure Functions**: Push to `main` to trigger GitHub Actions CI/CD (or update infra in `terraform/`).
- **AWS Lambdas (code-only)**: Run from Git Bash:
  ```bash
  ./scripts/publish_aws_bots.sh        # all 10 Lambdas (or: bot | fed | flow)
  ```
- **AWS Infra / Prompts / Schedules**:
  ```bash
  terraform -chdir=terraform-aws apply
  ```

### Local Backtesting & Simulation
API keys are auto-discovered from `terraform/terraform.tfvars`, `functions/bot/local.settings.json`, or environment variables:

```bash
# Test a single bot
python scripts/backtest.py --bot open_gemini --sessions 4

# Resume from saved state in scripts/backtest_state/
python scripts/backtest.py --bot open_gptoss --sessions 6 --resume

# Run all bots side-by-side
python scripts/backtest.py --bot all --sessions 4

# Test Daily Market Analysis report
python scripts/backtest.py --test-analysis
```
