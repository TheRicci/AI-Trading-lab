export type LlmProvider = "gemini" | "github_models" | "groq" | "groq_tavily" | string;

export interface Bot {
  botName: string;
  cash: number;                  // raw signed cash (may be negative under leverage)
  availableMargin: number;       // max(0, cash) — undeployed equity
  marginUsed: number;            // abs(min(0, cash)) — equity posted as margin
  positions: Record<string, Position>;  // rich per-position data with live P&L
  totalValue?: number;
  startingCash: number;          // baseline for P&L calculations
  strategyPrompt: string;
  llmProvider: LlmProvider;
  llmModel: string;
}

export type AssetType = "stock" | "etf" | "crypto" | "forex" | "brazil" | string;

export interface Position {
  direction: "long" | "short";
  shares: number;                // signed (positive = long, negative = short)
  entryPrice: number;
  leverage: number;
  notional: number;              // abs(shares) × entryPrice
  marginUsed: number;            // notional / leverage
  assetType?: AssetType;         // declared by LLM at open time
  currentPrice?: number;         // enriched by API at read time
  unrealizedPnl?: number;        // direction × notional × (current/entry − 1)
  unrealizedPct?: number;        // unrealizedPnl as % of startingCash
}

export type TradeAction   = "buy" | "sell" | "hold";
export type TradePosition = "long" | "short" | "flat" | "none";

export interface Trade {
  id: string;
  botName: string;
  llmProvider: LlmProvider;
  llmModel?: string;
  ticker: string;
  assetType?: AssetType;         // declared by LLM: "stock" | "etf" | "crypto" | "forex" | "brazil"
  action: TradeAction;
  position: TradePosition;       // bot's intent (long/short/flat/none)
  leverage: number;              // 1.0–10.0
  shares: number;                // unsigned delta traded
  price: number;
  reasoning: string;
  trigger: string;               // "session-open" | "session-close"
  timestamp: string;
  totalValue?: number;           // NAV after this trade
  // Close-specific: set when position === "flat" to describe what was closed
  closedDirection?: "long" | "short";
  closedLeverage?:  number;
  realizedPnl?:     number;
  partial?:         boolean;
}

export interface PortfolioHistoryPoint {
  timestamp: string;
  totalValue: number;
}

export type PortfolioHistoryByBot = Record<string, PortfolioHistoryPoint[]>;

export type AnalysisDirection = "long" | "short" | "watch" | "avoid" | string;

export interface AnalysisIdea {
  ticker_or_asset: string;
  company_or_asset_name?: string;  // full company/asset name (e.g. "Nvidia Corp")
  thesis: string;            // 1-2 sentence executive summary
  detailed_report?: string;  // full markdown investment case (deep ~400-700 words for single pick)
  suggested_direction: AnalysisDirection;
  price_context?: string;
  price_at_analysis?: number;
}

export interface AnalysisOutcomePoint {
  date: string;
  price: number;
}

export interface AnalysisOutcome {
  ticker_or_asset: string;
  initialPrice?: number;
  currentPrice?: number;
  returnPct?: number;
  history: AnalysisOutcomePoint[];
  asOf?: string;
}

export interface AnalysisReport {
  id: string;
  reportDate: string;
  model?: string;
  provider?: string;
  overview: string;
  ideas: AnalysisIdea[];
  generatedAt: string;
  notFound?: boolean; // backwards compat for ungenerated days
}

export interface FlowSentimentSummary {
  put_call_ratio: number | null;
  overall_direction: string;
  total_call_volume: number;
  total_put_volume: number;
  total_call_premium_usd: number;
  total_put_premium_usd: number;
}

export type FlowCategory =
  | "directional_long"
  | "directional_short"
  | "hedge_or_macro"
  | "overwrite"
  | "support"
  | "vol_structure"
  | "unclear"
  | "multi_leg"
  | string;

export type FlowHedgeRisk = "low" | "medium" | "high" | string;

export interface FlowSpikeItem {
  ticker?: string;
  category?: "single_stock" | "index_etf" | string;
  type: "call" | "put" | string;
  strike: number;
  expiry: string;
  dte?: number | null;
  trading_dte?: number | null;
  near_expiry?: boolean;
  expiry_bucket?: string;
  stock_price?: number;
  itm_pct?: number;
  volume: number;
  open_interest: number;
  vol_oi_ratio: number;
  time_value_usd?: number;
  notional_usd?: number;
  last_price?: number;
  contract?: string;
  side?: "ASK" | "BID" | "MID" | string | null;
  side_confidence?: "high" | "medium" | "low" | "unknown" | string | null;
  side_as_of?: string | null;
  quote_bid?: number | null;
  quote_ask?: number | null;
  print_id?: string;
  time_ny?: string;
  exec_type?: "SWEEP" | "BLOCK" | "MULTI-LEG" | string;
  exch_count?: number;
  trade_contracts?: number;
  trade_usd?: number;
  trade_price?: number;
  pct_of_day_vol?: number;
  print_oi_ratio?: number;
  pct_ticker_prem?: number;
  whale_score?: number;
  unusual_alarm?: boolean;
  det_tag?: string;
  flow_category?: FlowCategory;
  structure_guess?: string;
  hedge_risk?: FlowHedgeRisk;
  directional_lead?: boolean;
  lead_rank?: number | null;
  day_rank?: number | null;
  opening_proxy?: "high" | "medium" | "low" | string | null;
  age_min?: number | null;
  is_new_this_scrape?: boolean;
  earnings_date?: string | null;
  earnings_days_until?: number | null;
  earnings_near?: boolean;
  ai_intent?: "DIR_BULL" | "DIR_BEAR" | "LIKELY_HEDGE" | "OVERWRITE" | string;
  ai_note?: string;
  largest_trade_contracts?: number;
  largest_trade_usd?: number;
  largest_trade_time_ny?: string;
  largest_trade_price?: number;
  multi_leg?: string;
  iv30?: number | null;
  net_gex_millions?: number | null;
}

export interface FlowTickerSummary {
  ticker: string;
  category?: "single_stock" | "index_etf" | string;
  source?: string;
  spot_price?: number | null;
  iv30?: number | null;
  iv30_change_pct?: number | null;
  total_call_volume: number;
  total_put_volume: number;
  ticker_pc_ratio: number;
  call_premium_usd: number;
  put_premium_usd: number;
  flow_premium_usd?: number;
  flow_print_count?: number;
  net_gex_millions?: number | null;
  call_wall?: number | null;
  put_wall?: number | null;
  finra_short_pct?: number | null;
  short_vol_pct?: number | null;
  finra_short_date?: string | null;
  earnings_date?: string | null;
  earnings_days_until?: number | null;
  earnings_near?: boolean;
  volume_spikes: FlowSpikeItem[];
}

export interface FlowDigestStructure {
  ticker: string;
  expiry: string;
  dte?: number | null;
  expiry_bucket?: string;
  structure_guess: string;
  hedge_risk: FlowHedgeRisk;
  total_usd: number;
  directional_long_usd: number;
  directional_short_usd: number;
  hedge_or_macro_usd: number;
  overwrite_usd: number;
  support_usd: number;
  vol_structure_usd: number;
  unclear_usd: number;
  ask_call_usd: number;
  ask_put_usd: number;
  bid_call_usd: number;
  bid_put_usd: number;
  order_count: number;
  ask_order_count: number;
}

export interface FlowDigestEntry {
  ticker: string;
  category?: "single_stock" | "index_etf" | string;
  spot_price?: number | null;
  earnings_date?: string | null;
  earnings_days_until?: number | null;
  earnings_near?: boolean;
  total_premium_usd: number;
  directional_long_premium_usd: number;
  directional_short_premium_usd: number;
  hedge_or_macro_premium_usd: number;
  overwrite_premium_usd: number;
  support_premium_usd: number;
  vol_structure_premium_usd: number;
  unclear_premium_usd: number;
  net_directional_premium_usd: number;
  ask_call_premium_usd: number;
  ask_put_premium_usd: number;
  bid_call_premium_usd: number;
  bid_put_premium_usd: number;
  order_count: number;
  ask_order_count: number;
  expiry_count: number;
  structure_guess: string;
  structure_confidence: string;
  hedge_risk: FlowHedgeRisk;
  expiry_buckets?: Record<string, number>;
  structures?: FlowDigestStructure[];
  notes?: string[];
}

export interface FlowStats {
  total_feed_prints: number;
  single_leg_prints: number;
  multi_leg_prints: number;
  directional_leads: number;
  alarm_count: number;
  directional_long_prints: number;
  directional_short_prints: number;
  overwrite_prints: number;
  hedge_or_macro_prints: number;
  support_prints: number;
  vol_structure_prints: number;
  unclear_prints: number;
  ticker_count: number;
}

export interface FlowSignalDocument {
  id?: string;
  date: string;
  s3Date?: string;
  scraped_at?: string;
  data_as_of_ny?: string | null;
  cboe_scraped_at?: string | null;
  ratios_updated_at?: string | null;
  aggregate_put_call_ratio?: number | null;
  cboe_market_ratios?: Record<string, number>;
  market_ratios?: Record<string, number>;
  market_sentiment?: {
    overall_direction: string;
    total_call_volume: number;
    total_put_volume: number;
    total_call_premium_usd: number;
    total_put_premium_usd: number;
  };
  single_stock_sentiment?: FlowSentimentSummary;
  index_etf_sentiment?: FlowSentimentSummary;
  flow_stats?: FlowStats;
  flow_digest?: FlowDigestEntry[];
  ticker_flow: FlowTickerSummary[];
  flow_feed: FlowSpikeItem[];
  notFound?: boolean;
}

export const BOT_COLORS = [
  "#818cf8", // indigo
  "#a855f7", // purple
  "#38bdf8", // sky blue
  "#2dd4bf", // teal
  "#f59e0b", // amber
  "#f43f5e", // rose
  "#facc15", // yellow
  "#fb923c", // orange
  "#22d3ee", // cyan
  "#10b981", // emerald
  "#e879f9", // fuchsia
  "#a3e635", // lime
  "#f472b6", // pink
];

export const BOT_SPECIFIC_COLORS: Record<string, string> = {
  open_gemini:  "#818cf8", // indigo
  open_gptoss:  "#a855f7", // purple
  open_qwen:    "#38bdf8", // sky blue
  close_gemini: "#2dd4bf", // teal
  close_gptoss: "#f59e0b", // amber
  close_qwen:   "#f43f5e", // rose
  fed_gemini:   "#facc15", // yellow
  fed_gptoss:   "#fb923c", // orange
  flow_gemini:       "#22d3ee", // cyan
  flow_qwen:         "#10b981", // emerald
  flow_short_gptoss: "#facc15", // yellow
  conf_gemini:       "#e879f9", // fuchsia
  conf_gptoss:       "#a3e635", // lime
  conf_qwen:         "#f472b6", // pink
};

/** A stable color per bot, independent of its model provider. */
export function botColorFor(name: string): string {
  if (BOT_SPECIFIC_COLORS[name]) return BOT_SPECIFIC_COLORS[name];
  let hash = 0;
  for (let i = 0; i < name.length; i += 1) hash = (hash * 31 + name.charCodeAt(i)) >>> 0;
  return BOT_COLORS[hash % BOT_COLORS.length];
}

const BOT_DISPLAY_NAMES: Record<string, string> = {
  open_gemini:  "Open Gemini",
  open_gptoss:  "Open GPT-OSS",
  open_qwen:    "Open Qwen",
  close_gemini: "Close Gemini",
  close_gptoss: "Close GPT-OSS",
  close_qwen:   "Close Qwen",
  fed_gemini:   "Fed Gemini",
  fed_gptoss:   "Fed GPT-OSS",
  flow_gemini:       "Flow Gemini",
  flow_qwen:         "Flow Qwen",
  flow_short_gptoss: "Short-DTE GPT-OSS",
  conf_gemini:       "Conf Gemini",
  conf_gptoss:       "Conf GPT-OSS",
  conf_qwen:         "Conf Qwen",
};

/** Format clean display name for all bots. */
export function botDisplayName(name: string): string {
  if (BOT_DISPLAY_NAMES[name]) return BOT_DISPLAY_NAMES[name];
  const parts = name.split("_");
  if (parts.length === 2) {
    const prefix = parts[0].charAt(0).toUpperCase() + parts[0].slice(1);
    const model = parts[1].toUpperCase() === "GPTOSS" ? "GPT-OSS" : parts[1].charAt(0).toUpperCase() + parts[1].slice(1);
    return `${prefix} ${model}`;
  }
  return name.replace(/_/g, " ");
}

/** Feed display name: strips Open/Close prefix since trigger ("at open" / "before close") is shown next to it. */
export function feedBotDisplayName(name: string): string {
  return botDisplayName(name).replace(/^(Open|Close)\s+/i, "");
}

export interface LiveTradeMessage extends Trade {
  type: "trade";
  totalValue: number;
}

export const PROVIDER_LABELS: Record<string, string> = {
  gemini:      "Gemini",
  groq:        "Groq",
  groq_tavily: "Groq + Tavily",
};

export const PROVIDER_HEX: Record<string, string> = {
  gemini:      "#818cf8",
  groq:        "#fb923c",
  groq_tavily: "#38bdf8",
};

export const MODEL_LABELS: Record<string, string> = {
  "gemini-3.8-flash":            "Gemini 3.8 Flash",
  "gemini-3.6-flash":            "Gemini 3.6 Flash",
  "gemini-2.5-pro":              "Gemini 3.6 Flash",
  "gemini-2.5-flash":            "Gemini 2.5 Flash",
  "gemini-3.1-flash-lite":       "Gemini 3.1 Flash-Lite",
  "openai/gpt-oss-120b":         "GPT-OSS 120B (Groq + Tavily)",
  "qwen/qwen3.8-27b":            "Qwen 3.8 27B (Groq + Tavily)",
  "qwen/qwen3.6-27b":            "Qwen 3.6 27B (Groq + Tavily)",
  "llama-3.3-70b-versatile":     "Llama 3.3 70B (Groq + Tavily)",
  "groq/compound-mini":          "Groq Compound Mini",
  "groq/compound":               "Groq Compound",
};

/** Short model name without the provider suffix — for the card headline. */
export const MODEL_SHORT: Record<string, string> = {
  "gemini-3.8-flash":        "Gemini 3.8 Flash",
  "gemini-3.6-flash":        "Gemini 3.6 Flash",
  "gemini-2.5-pro":          "Gemini 3.6 Flash",
  "gemini-2.5-flash":        "Gemini 2.5 Flash",
  "gemini-3.1-flash-lite":   "Gemini 3.1 Flash-Lite",
  "openai/gpt-oss-120b":     "GPT-OSS 120B",
  "qwen/qwen3.8-27b":        "Qwen 3.8 27B",
  "qwen/qwen3.6-27b":        "Qwen 3.6 27B",
  "llama-3.3-70b-versatile": "Llama 3.3 70B",
  "groq/compound-mini":      "Groq Compound Mini",
  "groq/compound":           "Groq Compound",
};

/** Provider sub-label shown below the model name, e.g. "Groq + Tavily". */
export const MODEL_PROVIDER_LABEL: Record<string, string> = {
  "gemini-3.8-flash":        "Google Gemini",
  "gemini-3.6-flash":        "Google Gemini",
  "gemini-2.5-pro":          "Google Gemini",
  "gemini-2.5-flash":        "Google Gemini",
  "gemini-3.1-flash-lite":   "Google Gemini",
  "openai/gpt-oss-120b":     "Groq + Tavily",
  "qwen/qwen3.8-27b":        "Groq + Tavily",
  "qwen/qwen3.6-27b":        "Groq + Tavily",
  "llama-3.3-70b-versatile": "Groq + Tavily",
  "groq/compound-mini":      "Groq",
  "groq/compound":           "Groq",
};

export const MODEL_HEX: Record<string, string> = {
  "gemini-3.8-flash":            "#818cf8",
  "gemini-3.6-flash":            "#818cf8",
  "gemini-2.5-flash":            "#818cf8",
  "gemini-3.1-flash-lite":       "#818cf8",
  "openai/gpt-oss-120b":         "#38bdf8",
  "qwen/qwen3.8-27b":            "#34d399",
  "qwen/qwen3.6-27b":            "#34d399",
  "llama-3.3-70b-versatile":     "#a78bfa",
  "groq/compound-mini":          "#fb923c",
  "groq/compound":               "#fb923c",
};

export const STRATEGY_LABELS: Record<string, string> = {
  open:         "Open · General",
  close_gemini: "Close · Catalyst Drift",
  close_gptoss: "Close · Macro Rotation",
  close_qwen:   "Close · Panic Reversal",
  fed:          "Fed Sentiment",
  flow:         "Options Flow",
  conf:         "Fed + Flow Confluence",
};

/** Formats human-readable strategy badge for all bots. */
export function strategyFromBotName(name: string): string {
  if (name === "close_gemini") return "Catalyst Drift";
  if (name === "close_gptoss") return "Macro Rotation";
  if (name === "close_qwen")   return "Panic Reversal";
  if (name.startsWith("close_")) return "Close Strategy";
  if (name.startsWith("open_"))  return "General";
  if (name.startsWith("fed_"))   return "Fed Sentiment";
  if (name === "flow_short_gptoss") return "Short-DTE Flow (0-7d)";
  if (name.startsWith("flow_"))  return "Options Flow";
  if (name.startsWith("conf_"))  return "Confluence";
  return "General";
}

/** Session tag for single-session bots; null for bots that run in both open and close. */
export function botSessionTag(name: string): "open" | "close" | null {
  if (name.startsWith("fed_") || name.startsWith("flow_") || name.startsWith("conf_")) {
    return null;
  }
  if (name.startsWith("close_")) return "close";
  if (name.startsWith("open_"))  return "open";
  return null;
}
