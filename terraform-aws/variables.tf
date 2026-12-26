variable "aws_region" {
  description = "AWS region to deploy into"
  type        = string
  default     = "us-east-1"
}

variable "gemini_api_key" {
  description = "Primary Gemini API key (grandfathered GCP project supporting 2.5-flash + 3.x-flash recommended)"
  type        = string
  sensitive   = true
}

variable "gemini_backup_api_key" {
  description = "Optional secondary Gemini API key from a separate GCP project for automatic 429/503 failover"
  type        = string
  sensitive   = true
  default     = ""
}

variable "groq_api_key" {
  description = "Groq API key — SEPARATE from Azure's key (create a new account at console.groq.com)"
  type        = string
  sensitive   = true
}

variable "finnhub_api_key" {
  description = "Finnhub API key (can be the same as Azure's — rate limits are per-minute not per-IP)"
  type        = string
  sensitive   = true
}

variable "tavily_open_api_key" {
  description = "Tavily API key for open-session searches (app.tavily.com)"
  type        = string
  sensitive   = true
}

variable "tavily_close_api_key" {
  description = "Tavily API key for close-session searches (app.tavily.com)"
  type        = string
  sensitive   = true
}

variable "tavily_research_api_key" {
  description = "Tavily API key for pre-bot research scrapers (app.tavily.com)"
  type        = string
  sensitive   = true
}

variable "cosmos_endpoint" {
  description = "Azure Cosmos DB endpoint — same database as the Azure bots for a unified dashboard"
  type        = string
  sensitive   = true
}

variable "cosmos_key" {
  description = "Azure Cosmos DB primary key"
  type        = string
  sensitive   = true
}

variable "alpaca_api_key_id" {
  description = "Alpaca Paper API Key ID for options flow scanner (optional; falls back to CBOE-only if empty)"
  type        = string
  sensitive   = true
  default     = ""
}

variable "alpaca_api_secret_key" {
  description = "Alpaca Paper API Secret Key for options flow scanner"
  type        = string
  sensitive   = true
  default     = ""
}

# ---------------------------------------------------------------------------
# Bot definitions — one entry per independent bot. Each becomes its own
# Lambda function and EventBridge schedule. Same pattern as Azure's bots.tf.
# ---------------------------------------------------------------------------
variable "bots" {
  description = <<-EOT
    One entry per independent bot. Each becomes its own Lambda and EventBridge
    schedule. llm_provider is gemini or groq_tavily; llm_model is the
    provider-specific model string.
  EOT
  type = map(object({
    strategy_prompt          = string
    starting_cash            = number
    llm_provider             = string
    llm_model                = string
    allowed_sessions         = list(string)
    schedule_offset_minutes  = optional(number, 0)
    open_cron_et             = optional(string, null)
    mid_cron_et              = optional(string, null)
    close_cron_et            = optional(string, null)
    flow_dte_max             = optional(number, null)
    max_leverage             = optional(number, 3.0)
    max_positions            = optional(number, 4)
    use_specialist_brief     = optional(bool, false)
  }))

  default = {
    # ── Fed Sentiment Bots (2) ─────────────────────────────────────────
    fed_gemini = {
      strategy_prompt = <<-EOT
        ROLE & HORIZON: Forward-looking Fed policy trader (medium-term, ~3-14 trading days).

        DATA: Pre-scraped `MACRO & VOLATILITY REGIME` (yields, DXY, VIX/VIX3M, TLT/SHY/SPY/QQQ trends), Fed speeches, FOMC releases, FinancialJuice remarks, and Tavily pricing baseline.

        DECISION CHECKLIST (follow in order):
        1. MANAGE OPEN: Check `daysHeld` & thesis for each held position. Close only if invalidated, reversed, or target/horizon reached.
        2. SCORE SURPRISE (-5 to +5 vs CURRENT PRICING): Separate *new* shifts in future rate path or QE/QT liquidity from repeated rhetoric already priced into yields/DXY. Weight Chair/Vice-Chair/permanent voters highest.
        3. CONFIRM WITH MACRO/RATES: Check whether 3M/5Y/10Y bps, DXY, and TLT/SHY confirm the surprise (avoid fighting a strong counter-move).
        4. SIZE OR HOLD: Act on clear surprise (>= +3 or <= -3), otherwise return [].

        ENTRY BAR:
        - +3 to +5 (fresh hawkish surprise): Short TLT/SHY, Short QQQ/XLK, Long UUP or XLF (1.0-1.5x).
        - -3 to -5 (fresh dovish/liquidity surprise): Long TLT, Long QQQ/XLK, or Long GLD (1.0-1.5x).
        - -2 to +2 (already priced in or mixed): Return [] for new entries; keep valid held positions.

        LIMITS: Max 3 positions | 20-40% free cash per trade | 1.0-1.5x leverage.
      EOT
      starting_cash            = 100000
      llm_provider             = "gemini"
      llm_model                = "gemini-3.8-flash"
      allowed_sessions         = ["open", "close"]
      schedule_offset_minutes  = 0  # fed_gemini fires first at 10:10 / 15:36 ET
      max_leverage             = 1.5
      max_positions            = 3
      use_specialist_brief     = true
    }
    fed_gptoss = {
      strategy_prompt = <<-EOT
        ROLE & HORIZON: Forward-looking Fed policy trader (medium-term, ~3-14 trading days).

        DATA: Pre-scraped `MACRO & VOLATILITY REGIME` (yields, DXY, VIX/VIX3M, TLT/SHY/SPY/QQQ trends), Fed speeches, FOMC releases, FinancialJuice remarks, and Tavily pricing baseline.

        DECISION CHECKLIST (follow in order):
        1. MANAGE OPEN: Check `daysHeld` & thesis for each held position. Close only if invalidated, reversed, or target/horizon reached.
        2. SCORE SURPRISE (-5 to +5 vs CURRENT PRICING): Separate *new* shifts in future rate path or QE/QT liquidity from repeated rhetoric already priced into yields/DXY. Weight Chair/Vice-Chair/permanent voters highest.
        3. CONFIRM WITH MACRO/RATES: Check whether 3M/5Y/10Y bps, DXY, and TLT/SHY confirm the surprise (avoid fighting a strong counter-move).
        4. SIZE OR HOLD: Act on clear surprise (>= +3 or <= -3), otherwise return [].

        ENTRY BAR:
        - +3 to +5 (fresh hawkish surprise): Short TLT/SHY, Short QQQ/XLK, Long UUP or XLF (1.0-1.5x).
        - -3 to -5 (fresh dovish/liquidity surprise): Long TLT, Long QQQ/XLK, or Long GLD (1.0-1.5x).
        - -2 to +2 (already priced in or mixed): Return [] for new entries; keep valid held positions.

        LIMITS: Max 3 positions | 20-40% free cash per trade | 1.0-1.5x leverage.
      EOT
      starting_cash            = 100000
      llm_provider             = "groq_tavily"
      llm_model                = "openai/gpt-oss-120b"
      allowed_sessions         = ["open", "close"]
      schedule_offset_minutes  = 0
      max_leverage             = 1.5
      max_positions            = 3
    }

    # ── Options Flow Bots (2 + Short-DTE specialist) ───────────────────
    flow_gemini = {
      strategy_prompt = <<-EOT
        ROLE & HORIZON: Institutional options flow trader following directional whales (medium-term, ~3-14 trading days).

        DATA: `MACRO & VOLATILITY REGIME` (incl. `Watchlist Trend`), `Flow Digest` (grouped structures & hedge risk), `Top Ticker Structure` (walls/GEX/IV/earnings), and `Top Directional Single-Leg Leads` (clean ASK prints ranked by Whale Score W=0..10).

        DECISION CHECKLIST (follow in order):
        1. MANAGE OPEN: Check `daysHeld`, thesis, and whether opposing flow appeared. Keep valid winners across quiet sessions.
        2. CHECK FRESHNESS: If flow is `DATA UNAVAILABLE` or `STALE`, manage existing positions only (no new entries).
        3. RANK LEADS: Prefer clean 8-45 DTE `[ASK_SWEEP]`/`[ASK_BLOCK]` with `side_conf=high/medium`, low `hedge_risk`, strong `tkPrem%`/`print/OI`/`dayVol%`, and `[ALARM]` or `NEW`. Treat `risk_reversal`/synthetic as one position; ignore overwrites, hedges, and vol structures as standalone direction.
        4. CONFIRM TREND/LEVELS: Check `Watchlist Trend` (`vsSMA20`, `RSI`, `rVol`), `Call/Put Walls`, `NetGEX` (negative amplifies, positive pins), and `EARNINGS` proximity.

        ENTRY BAR: Enter LONG (call leads) or SHORT (put leads) when a clean high-W lead aligns with ticker structure and isn't invalidated by stale data or conflicting signals. Prefer 8-45 DTE over 0-2 DTE; treat 46d+ as slower positioning.

        LIMITS: Max 4 positions | 15-30% free cash per trade | 1.0-1.5x leverage.
      EOT
      starting_cash            = 100000
      llm_provider             = "gemini"
      llm_model                = "gemini-3.8-flash"
      allowed_sessions         = ["open", "close"]
      schedule_offset_minutes  = 6  # flow_gemini fires at 10:16 / 15:42 ET (6 min after fed_gemini)
      max_leverage             = 1.5
      max_positions            = 4
      use_specialist_brief     = true
    }
    flow_qwen = {
      strategy_prompt = <<-EOT
        ROLE & HORIZON: Institutional options flow trader following directional whales (medium-term, ~3-14 trading days).

        DATA: `MACRO & VOLATILITY REGIME` (incl. `Watchlist Trend`), `Flow Digest` (grouped structures & hedge risk), `Top Ticker Structure` (walls/GEX/IV/earnings), and `Top Directional Single-Leg Leads` (clean ASK prints ranked by Whale Score W=0..10).

        DECISION CHECKLIST (follow in order):
        1. MANAGE OPEN: Check `daysHeld`, thesis, and whether opposing flow appeared. Keep valid winners across quiet sessions.
        2. CHECK FRESHNESS: If flow is `DATA UNAVAILABLE` or `STALE`, manage existing positions only (no new entries).
        3. RANK LEADS: Prefer clean 8-45 DTE `[ASK_SWEEP]`/`[ASK_BLOCK]` with `side_conf=high/medium`, low `hedge_risk`, strong `tkPrem%`/`print/OI`/`dayVol%`, and `[ALARM]` or `NEW`. Treat `risk_reversal`/synthetic as one position; ignore overwrites, hedges, and vol structures as standalone direction.
        4. CONFIRM TREND/LEVELS: Check `Watchlist Trend` (`vsSMA20`, `RSI`, `rVol`), `Call/Put Walls`, `NetGEX` (negative amplifies, positive pins), and `EARNINGS` proximity.

        ENTRY BAR: Enter LONG (call leads) or SHORT (put leads) when a clean high-W lead aligns with ticker structure and isn't invalidated by stale data or conflicting signals. Prefer 8-45 DTE over 0-2 DTE; treat 46d+ as slower positioning.

        LIMITS: Max 4 positions | 15-30% free cash per trade | 1.0-1.5x leverage.
      EOT
      starting_cash            = 100000
      llm_provider             = "groq_tavily"
      llm_model                = "qwen/qwen3.8-27b"
      allowed_sessions         = ["open", "close"]
      schedule_offset_minutes  = 0
      max_leverage             = 1.5
      max_positions            = 4
    }
    flow_short_gptoss = {
      strategy_prompt = <<-EOT
        ROLE & HORIZON: Short-DTE (0-7d) tactical options flow trader reviewing 3x/day (horizon ~0-3 trading days).

        DATA: `MACRO & VOLATILITY REGIME` (incl. `Watchlist Trend`), `Flow Digest`, ticker structure (walls/GEX/IV/earnings), and 0-7 DTE directional ASK-side leads ranked by W=0..10.

        DECISION CHECKLIST (follow in order):
        1. MANAGE OPEN: Check `daysHeld` & intraday momentum; cut stale/losing weekly theses fast or lock gains across your 3 checks.
        2. CHECK FRESHNESS: If `DATA UNAVAILABLE` or `STALE`, manage existing positions only.
        3. FILTER FOR URGENCY: Target fresh (`NEW` / low `age_min`) 1-7 DTE `[ALARM]`, `[ASK_SWEEP]`, or `[ASK_BLOCK]` with `side_conf=high/medium` and low `hedge_risk`. Be extra selective on 0 DTE (16m+ feed lag).
        4. CHECK GAMMA & TREND: Favor negative NetGEX + aligned momentum (`vsSMA20`, `rVol`) toward a nearby strike; skip chasing pinned strikes at strong positive NetGEX walls.

        ENTRY BAR: Act only on sharp, clean weekly flow aligned with gamma/momentum. Return [] when flow is noisy or mixed.

        LIMITS: Max 3 positions | 15-25% free cash per trade | 1.0-1.5x leverage.
      EOT
      starting_cash            = 100000
      llm_provider             = "groq_tavily"
      llm_model                = "openai/gpt-oss-120b"
      allowed_sessions         = ["open", "mid", "close"]
      open_cron_et             = "cron(12 10 ? * MON-FRI *)"   # after first live 09:50 flow scrape
      mid_cron_et              = "cron(48 12 ? * MON-FRI *)"   # after 12:35 scrape, before 12:50 scrape
      close_cron_et            = "cron(48 15 ? * MON-FRI *)"   # after 15:35 scrape, before 15:50 scrape
      flow_dte_max             = 7
      max_leverage             = 1.5
      max_positions            = 3
    }

    # ── Confluence Bots (3) ────────────────────────────────────────────
    conf_gemini = {
      strategy_prompt = <<-EOT
        ROLE & HORIZON: High-conviction Confluence trader requiring aligned Fed surprise + directional options flow + macro trend (medium-long, ~5-30+ trading days).

        DATA: `MACRO & VOLATILITY REGIME`, Fed forward policy/speeches, and options `Flow Digest` + clean ASK directional leads.

        DECISION CHECKLIST (follow in order):
        1. MANAGE OPEN: Check `daysHeld` & thesis; keep valid positions unless invalidated or reversed.
        2. CHECK FED LEG: Score incremental forward surprise vs current pricing (-5 to +5). Priced-in/mixed = 0 (no new entry).
        3. CHECK FLOW LEG: Require fresh, clean 3-45 DTE ASK-side directional leads (`side_conf=high/medium`, low `hedge_risk`). Ignore overwrites, hedges, and vol structures; if flow is unavailable/stale, no new entry.
        4. CONFIRM ALIGNMENT & MACRO: Enter only when BOTH legs agree and macro/trend supports it.

        ENTRY BAR:
        1. Fresh hawkish surprise (>= +3) + bearish tech flow -> Short QQQ/XLK (1.5-2.0x, 25-40%).
        2. Fresh dovish/liquidity surprise (<= -3) + bullish tech flow -> Long QQQ/XLK/top ASK-sweep tech (1.5-2.0x, 25-40%).
        3. Fresh hawkish surprise + bullish XLF/XLE flow -> Long XLF/XLE (1.0-1.5x, 20-30%).
        4. Fresh dovish surprise + bullish GLD/TLT flow -> Long GLD/TLT (1.0-1.5x, 20-30%).
        Otherwise return [].

        LIMITS: Max 2 positions | 20-40% free cash | 1.0-2.0x leverage.
      EOT
      starting_cash            = 100000
      llm_provider             = "gemini"
      llm_model                = "gemini-3.8-flash"
      allowed_sessions         = ["open", "close"]
      schedule_offset_minutes  = 12  # conf_gemini fires at 10:22 / 15:48 ET (12 min after fed_gemini)
      max_leverage             = 2.0
      max_positions            = 2
      use_specialist_brief     = true
    }
    conf_gptoss = {
      strategy_prompt = <<-EOT
        ROLE & HORIZON: High-conviction Confluence trader requiring aligned Fed surprise + directional options flow + macro trend (medium-long, ~5-30+ trading days).

        DATA: `MACRO & VOLATILITY REGIME`, Fed forward policy/speeches, and options `Flow Digest` + clean ASK directional leads.

        DECISION CHECKLIST (follow in order):
        1. MANAGE OPEN: Check `daysHeld` & thesis; keep valid positions unless invalidated or reversed.
        2. CHECK FED LEG: Score incremental forward surprise vs current pricing (-5 to +5). Priced-in/mixed = 0 (no new entry).
        3. CHECK FLOW LEG: Require fresh, clean 3-45 DTE ASK-side directional leads (`side_conf=high/medium`, low `hedge_risk`). Ignore overwrites, hedges, and vol structures; if flow is unavailable/stale, no new entry.
        4. CONFIRM ALIGNMENT & MACRO: Enter only when BOTH legs agree and macro/trend supports it.

        ENTRY BAR:
        1. Fresh hawkish surprise (>= +3) + bearish tech flow -> Short QQQ/XLK (1.5-2.0x, 25-40%).
        2. Fresh dovish/liquidity surprise (<= -3) + bullish tech flow -> Long QQQ/XLK/top ASK-sweep tech (1.5-2.0x, 25-40%).
        3. Fresh hawkish surprise + bullish XLF/XLE flow -> Long XLF/XLE (1.0-1.5x, 20-30%).
        4. Fresh dovish surprise + bullish GLD/TLT flow -> Long GLD/TLT (1.0-1.5x, 20-30%).
        Otherwise return [].

        LIMITS: Max 2 positions | 20-40% free cash | 1.0-2.0x leverage.
      EOT
      starting_cash            = 100000
      llm_provider             = "groq_tavily"
      llm_model                = "openai/gpt-oss-120b"
      allowed_sessions         = ["open", "close"]
      schedule_offset_minutes  = 2  # conf_gptoss fires at 10:12 / 15:38 ET (2 min after fed_gptoss)
      max_leverage             = 2.0
      max_positions            = 2
    }
    conf_qwen = {
      strategy_prompt = <<-EOT
        ROLE & HORIZON: High-conviction Confluence trader requiring aligned Fed surprise + directional options flow + macro trend (medium-long, ~5-30+ trading days).

        DATA: `MACRO & VOLATILITY REGIME`, Fed forward policy/speeches, and options `Flow Digest` + clean ASK directional leads.

        DECISION CHECKLIST (follow in order):
        1. MANAGE OPEN: Check `daysHeld` & thesis; keep valid positions unless invalidated or reversed.
        2. CHECK FED LEG: Score incremental forward surprise vs current pricing (-5 to +5). Priced-in/mixed = 0 (no new entry).
        3. CHECK FLOW LEG: Require fresh, clean 3-45 DTE ASK-side directional leads (`side_conf=high/medium`, low `hedge_risk`). Ignore overwrites, hedges, and vol structures; if flow is unavailable/stale, no new entry.
        4. CONFIRM ALIGNMENT & MACRO: Enter only when BOTH legs agree and macro/trend supports it.

        ENTRY BAR:
        1. Fresh hawkish surprise (>= +3) + bearish tech flow -> Short QQQ/XLK (1.5-2.0x, 25-40%).
        2. Fresh dovish/liquidity surprise (<= -3) + bullish tech flow -> Long QQQ/XLK/top ASK-sweep tech (1.5-2.0x, 25-40%).
        3. Fresh hawkish surprise + bullish XLF/XLE flow -> Long XLF/XLE (1.0-1.5x, 20-30%).
        4. Fresh dovish surprise + bullish GLD/TLT flow -> Long GLD/TLT (1.0-1.5x, 20-30%).
        Otherwise return [].

        LIMITS: Max 2 positions | 20-40% free cash | 1.0-2.0x leverage.
      EOT
      starting_cash            = 100000
      llm_provider             = "groq_tavily"
      llm_model                = "qwen/qwen3.8-27b"
      allowed_sessions         = ["open", "close"]
      schedule_offset_minutes  = 6  # conf_qwen fires at 10:16 / 15:42 ET (6 min after flow_qwen)
      max_leverage             = 2.0
      max_positions            = 2
    }
  }
}
