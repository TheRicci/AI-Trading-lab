# AI Trading Bots Sandbox (Azure + AWS)

**An experimental, Always-Free multi-cloud AI trading sandbox comparing 13 autonomous LLM agents across strategies, models, and live market data feeds.**

All 13 bots write trades and portfolio snapshots to a unified **Azure Cosmos DB** database, exposed by a cached HTTP API and a real-time dashboard.

---

## Architecture

```mermaid
flowchart TD
    subgraph azure["Azure — Open & Close Strategists + Core Data"]
        DT["Daily Timer<br/>NYSE holiday guard<br/>13:30 & 19:30 UTC"] --> EG["Event Grid"]
        EG --> AZ_OPEN["Open Bots (3)<br/>open_gemini · open_gptoss · open_qwen"]
        EG --> AZ_CLOSE["Close Strategists (3)<br/>close_gemini · close_gptoss · close_qwen"]
        AR["Daily Analysis Report<br/>Asymmetry scan + thesis"] --> COSMOS
    end

    subgraph aws["AWS — Scrapers & Signal Bots"]
        EB_FED["EventBridge (11,13,15,17,19 UTC)"] --> FED["fed-scraper<br/>Fed RSS · FinancialJuice · Tavily"]
        EB_FLOW["EventBridge (every 15m, 13–21 UTC)"] --> FLOW["flow-scraper<br/>Alpaca OPRA (15m) · CBOE & FINRA (60m cache)"]
        FED --> S3[("S3 Signals Bucket<br/>30-day lifecycle")]
        FLOW --> S3
        FLOW --> COSMOS
        EB_BOTS["EventBridge (15:20 & 19:30 UTC+)<br/>Staggered open & close schedules"] --> AWS_BOTS["Signal Bots (7)<br/>Fed (2) · Flow (2) · Confluence (3)"]
        S3 --> AWS_BOTS
    end

    AZ_OPEN --> COSMOS[("Azure Cosmos DB<br/>Trades · PortfolioHistory · Analyses · FlowSignals")]
    AZ_CLOSE --> COSMOS
    AWS_BOTS --> COSMOS

    COSMOS --> API["Azure API Function<br/>In-memory TTL + HTTP Cache-Control"]
    API --> FE["Next.js Dashboard on Vercel<br/>/ and /analysis"]
```

---

## The 13 Trading Bots

Every bot starts with **$100,000** simulated cash, can go **long, short, or flat**, and chooses leverage from **1.0x (spot) up to 10.0x (margin)** (capped by each strategy's rules).

### Azure Functions (6 Bots — Event Grid)

| Bot | Session (UTC) | Provider / Model | Strategy |
| :--- | :--- | :--- | :--- |
| `open_gemini` | Open (`13:30`) | Gemini (`gemini-2.5-flash`) | Autonomous open-ended trader |
| `open_gptoss` | Open (`13:30`) | Groq (`openai/gpt-oss-120b`) | Autonomous open-ended trader |
| `open_qwen` | Open (`13:30`) | Groq (`qwen/qwen3.8-27b`) | Autonomous open-ended trader |
| `close_gemini` | Close (`19:30`) | Gemini (`gemini-2.5-flash`) | Post-Earnings Announcement Drift (PEAD) & EOD catalyst accumulation |
| `close_gptoss` | Close (`19:30`) | Groq (`openai/gpt-oss-120b`) | Macro regime & institutional sector rotation |
| `close_qwen` | Close (`19:30`) | Groq (`qwen/qwen3.8-27b`) | EOD panic overreaction & sentiment reversal |

### AWS Lambda (7 Bots — EventBridge Scheduler)

| Bot | Schedules (UTC) | Provider / Model | Strategy |
| :--- | :--- | :--- | :--- |
| `fed_gemini` | `15:20` · `19:30` | Gemini (`gemini-3.8-flash`) | Federal Reserve & FOMC sentiment (pre-scraped Fed context) |
| `fed_gptoss` | `15:20` · `19:30` | Groq (`openai/gpt-oss-120b`) | Federal Reserve & FOMC sentiment |
| `flow_gemini` | `15:26` · `19:36` | Gemini (`gemini-3.8-flash`) | Institutional options flow, Vol/OI anomalies, GEX & P/C ratios |
| `flow_qwen` | `15:20` · `19:30` | Groq (`qwen/qwen3.8-27b`) | Institutional options flow |
| `conf_gemini` | `15:32` · `19:42` | Gemini (`gemini-3.8-flash`) | High-conviction confluence (trades only when Fed + Flow agree) |
| `conf_gptoss` | `15:22` · `19:32` | Groq (`openai/gpt-oss-120b`) | High-conviction confluence (Fed + Flow) |
| `conf_qwen` | `15:22` · `19:32` | Groq (`qwen/qwen3.8-27b`) | High-conviction confluence (Fed + Flow) |

---

## Pre-Scraped Signal Pipelines (AWS)

To keep free-tier LLM and Tavily usage minimal, two dedicated AWS Lambda scrapers build daily JSON context files in S3 during US market hours:

1. **`fed-scraper`** (`11, 13, 15, 17, 19 UTC` Mon–Fri):
   - Official Federal Reserve RSS feeds (`speeches.xml`, `press_monetary.xml`)
   - Real-time FinancialJuice RSS (`Fed's <Member>:` quotes) matched across all 19 FOMC participants
   - Fresh Tavily news queries (`topic="news"`, `days=5`, social/profile domains excluded)
   - Merges and deduplicates runs across the day into S3.
2. **`flow-scraper`** (every 15 min across `13:00–21:45 UTC` Mon–Fri):
   - **Alpaca Basic (Primary, every 15 min)**: Scans the 20-ticker watchlist (`10` single stocks + `10` index/macro ETFs) for time-value unusual contracts (`≤5%` ITM, `Vol/OI ≥ 2.0x`), fetches individual OPRA delayed trades (`largest_trade_usd` + NY timestamp), detects same-second `SPREAD?` multi-legs, separates `<=2` trading DTE near-expiry from `3–90` DTE swing bets, and merges intraday prints into a chronological `flow_feed` tape
   - **CBOE + FINRA Overlay (cached 55 min in S3)**: Adds full-chain P/C ratios, `IV30` (+ change %), `NetGEX`, Call/Put Walls, `[ASK]/[BID]/[MID]` contract lean, CBOE Market Ratios, and FINRA RegSHO short %
   - Writes to S3 and upserts the live daily document into Azure Cosmos DB (`FlowSignals`) for `/api/flow`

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
  flow-scraper/          # Alpaca OPRA + 60m-cached CBOE/FINRA flow → S3 & Cosmos DB
  bot-aws/               # AWS Lambda bot handler (7 Fed/Flow/Confluence bots)
scripts/
  backtest.py            # Local multi-session backtester & analysis tester
  publish_aws_bots.sh    # Package & deploy AWS Lambda code updates
frontend/                # Reference Next.js/TypeScript dashboard
```

---

## Reliability & Resilience

- **NYSE Holiday Guard**: Both Azure `daily-timer` and AWS `bot-aws` skip runs on US market holidays using built-in observed-day & Easter/Good Friday calendar rules.
- **Staggered Gemini Scheduling & 6-Model Fallback**: AWS Gemini bots are staggered (`19:30`, `19:36`, `19:42 UTC`) to avoid simultaneous RPM spikes, retry `503` demand spikes with `10s → 20s → 40s` backoff (4 attempts per model; fast-bail on permanent daily quota), and cascade across `gemini-3.8-flash` → `gemini-3.7-flash` → `gemini-3.6-flash` → `gemini-3.5-flash` → `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite`.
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
| AWS Lambda (9 functions) | Yes | 1M requests + 400,000 GB-s/month always free |
| EventBridge Scheduler | Yes | 14M invocations/month always free |
| S3 (`trading-bots-signals-*`) | Minimal | Tiny daily JSONs with 30-day expiration lifecycle |

---

## Deployment & Local Testing

### Deploy Changes
- **Azure Functions**: Push to `main` to trigger GitHub Actions CI/CD (or update infra in `terraform/`).
- **AWS Lambdas (code-only)**: Run from Git Bash:
  ```bash
  ./scripts/publish_aws_bots.sh        # all 9 Lambdas (or: bot | fed | flow)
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
