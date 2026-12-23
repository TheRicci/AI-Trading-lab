"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { getFlowDates, getFlowSignal } from "@/lib/api";
import type {
  FlowCategory,
  FlowDigestEntry,
  FlowSignalDocument,
  FlowSpikeItem,
  FlowStats,
  FlowTickerSummary,
} from "@/lib/types";

interface FlowBoardProps {
  initialData: FlowSignalDocument | null;
  dates: string[];
  selectedDate: string | null;
  isExplicitDate?: boolean;
}

type TapeSortKey =
  | "whale_score"
  | "lead_rank"
  | "trade_usd"
  | "time_ny"
  | "pct_ticker_prem"
  | "vol_oi_ratio"
  | "print_oi_ratio"
  | "dte";

type TickerSortKey =
  | "total_premium"
  | "dir_net"
  | "call_premium_usd"
  | "put_premium_usd"
  | "ticker_pc_ratio"
  | "iv30"
  | "net_gex_millions"
  | "short_vol_pct";

interface ScoredRow extends FlowSpikeItem {
  _w: number;
  _pctTk: number;
  _alarm: boolean;
  _tradeUsd: number;
  _timeNy: string;
  _lead: boolean;
  _category: FlowCategory;
  _structure: string;
  _hedgeRisk: string;
}

const FLOW_CATEGORY_LABEL: Record<string, string> = {
  directional_long: "DIR LONG",
  directional_short: "DIR SHORT",
  hedge_or_macro: "HEDGE / MACRO",
  overwrite: "OVERWRITE",
  support: "SUPPORT",
  vol_structure: "VOL STRUCT",
  unclear: "UNCLEAR",
  multi_leg: "MULTI-LEG",
};

const STRUCTURE_SHORT: Record<string, string> = {
  long_calls: "LONG CALLS",
  long_puts: "LONG PUTS",
  risk_reversal_or_synthetic_long: "RISK REV LONG",
  risk_reversal_or_synthetic_short: "RISK REV SHORT",
  mixed_risk_reversals: "MIXED RISK REV",
  call_spread_or_overwrite: "CALL SPREAD/OW",
  put_spread_or_hedge: "PUT SPREAD/HEDGE",
  long_straddle_or_strangle: "LONG VOL",
  short_vol_or_overwrite: "SHORT VOL",
  call_overwrite: "CALL OVERWRITE",
  put_sell_income: "PUT INCOME",
  index_put_hedge_or_macro: "INDEX PUT HEDGE",
  multi_leg: "MULTI-LEG",
  mixed_or_unclear: "MIXED",
};

const STRUCTURED_GUESSES = new Set([
  "risk_reversal_or_synthetic_long",
  "risk_reversal_or_synthetic_short",
  "call_spread_or_overwrite",
  "put_spread_or_hedge",
  "long_straddle_or_strangle",
  "short_vol_or_overwrite",
  "mixed_risk_reversals",
]);

const CATEGORY_PENALTY: Record<string, number> = {
  overwrite: -1.8,
  support: -1.2,
  hedge_or_macro: -1.4,
  vol_structure: -1.4,
  unclear: -0.9,
  multi_leg: -0.5,
  directional_long: 0,
  directional_short: 0,
};

const NON_LEAD_SCORE_CAP = 5.5;

function fmtUsd(val?: number | null): string {
  if (val == null || Number.isNaN(val)) return "—";
  const abs = Math.abs(val);
  const sign = val < 0 ? "-" : "";
  if (abs >= 1_000_000_000) return `${sign}$${(abs / 1_000_000_000).toFixed(2)}B`;
  if (abs >= 1_000_000) return `${sign}$${(abs / 1_000_000).toFixed(2)}M`;
  if (abs >= 1_000) return `${sign}$${(abs / 1_000).toFixed(0)}k`;
  return `${sign}$${abs.toLocaleString()}`;
}

function directionColor(dir?: string): string {
  if (!dir) return "text-secondary";
  if (dir.includes("bullish")) return "text-up";
  if (dir.includes("bearish")) return "text-down";
  return "text-amber";
}

function directionLabel(dir?: string): string {
  if (!dir) return "NEUTRAL";
  return dir.replace(/_/g, " ").toUpperCase();
}

function sideConfidenceNorm(row: FlowSpikeItem): string {
  const side = row.side ?? "";
  const raw = (row.side_confidence ?? "").toLowerCase();
  if (side === "MID" || !side) return "low";
  if (raw === "high" || raw === "medium" || raw === "low") return raw;
  return "medium";
}

function inferFlowCategory(row: FlowSpikeItem): FlowCategory {
  if (row.flow_category) return row.flow_category;
  const side = row.side ?? "";
  const optType = (row.type ?? "").toLowerCase();
  const conf = sideConfidenceNorm(row);
  if (row.exec_type === "MULTI-LEG" || row.multi_leg === "MULTI-LEG" || row.det_tag === "MULTI_LEG") {
    return "multi_leg";
  }
  if (side === "BID" && optType === "call") return "overwrite";
  if (side === "BID" && optType === "put") return "support";
  if (row.category === "index_etf" && optType === "put") return "hedge_or_macro";
  if (side === "ASK" && optType === "call") return conf === "low" ? "unclear" : "directional_long";
  if (side === "ASK" && optType === "put") return conf === "low" ? "unclear" : "directional_short";
  return "unclear";
}

function inferHedgeRisk(category: FlowCategory, row: FlowSpikeItem): string {
  if (row.hedge_risk) return row.hedge_risk;
  if (category === "hedge_or_macro") return "high";
  if (category === "vol_structure" || category === "unclear") return "medium";
  return "low";
}

function structureLabel(value: string): string {
  return STRUCTURE_SHORT[value] ?? value.replace(/_/g, " ").toUpperCase();
}

function categoryBadgeClass(category: FlowCategory): string {
  if (category === "directional_long") return "bg-up-dim text-up";
  if (category === "directional_short") return "bg-down-dim text-down";
  if (category === "hedge_or_macro" || category === "vol_structure") {
    return "border border-amber/40 bg-amber-dim text-amber";
  }
  if (category === "overwrite" || category === "support") {
    return "border border-border-hi bg-surface-hi text-secondary";
  }
  return "border border-border bg-bg text-dim";
}

function computeWhaleMetrics(
  row: FlowSpikeItem,
  tickerPremMap: Map<string, number>
): {
  whaleScore: number;
  pctTk: number;
  alarm: boolean;
  tradeUsd: number;
  lead: boolean;
  category: FlowCategory;
  structure: string;
  hedgeRisk: string;
} {
  const tradeUsd = row.trade_usd ?? row.largest_trade_usd ?? row.time_value_usd ?? row.notional_usd ?? 0;
  const tk = (row.ticker ?? "").toUpperCase();
  const tkPrem = Math.max(tickerPremMap.get(tk) ?? 0, 1);
  const pctTk =
    row.pct_ticker_prem != null
      ? row.pct_ticker_prem
      : tradeUsd > 0
      ? Math.round((tradeUsd / tkPrem) * 100 * 1000) / 1000
      : 0;

  const category = inferFlowCategory(row);
  const structure = row.structure_guess ?? "";
  const hedgeRisk = inferHedgeRisk(category, row);
  const isMulti =
    category === "multi_leg" ||
    row.exec_type === "MULTI-LEG" ||
    row.multi_leg === "MULTI-LEG";
  if (isMulti) {
    return {
      whaleScore: 0,
      pctTk,
      alarm: false,
      tradeUsd,
      lead: false,
      category: "multi_leg",
      structure,
      hedgeRisk,
    };
  }

  const optType = (row.type ?? "").toLowerCase();
  const side = row.side ?? "";
  const sideConf = sideConfidenceNorm(row);
  const execType = row.exec_type ?? "";
  let detTag = row.det_tag ?? "";
  if (!detTag) {
    if (side === "BID" && optType === "call" && row.itm_pct != null && row.itm_pct <= 1.0) {
      detTag = "CALL_SOLD_AT_BID";
    } else if (side === "BID" && optType === "put" && row.itm_pct != null && row.itm_pct <= 1.0) {
      detTag = "PUT_SOLD_AT_BID";
    } else if (row.category === "index_etf" && optType === "put" && row.dte != null && row.dte <= 14 && tradeUsd < 1_000_000) {
      detTag = "ETF_PUT_HEDGE?";
    }
  }

  const lead =
    row.directional_lead != null
      ? row.directional_lead
      : (category === "directional_long" || category === "directional_short") &&
        side === "ASK" &&
        (sideConf === "high" || sideConf === "medium");

  let whaleScore = row.whale_score ?? null;
  if (whaleScore == null) {
    const poi = row.print_oi_ratio ?? 0;
    const volOi = row.vol_oi_ratio ?? 0;
    const poiEff = poi > 0 ? poi : Math.min(volOi, 10) * 0.45;
    const dvolEff = row.pct_of_day_vol != null ? row.pct_of_day_vol : (tradeUsd >= 1_000_000 ? 22 : 0);

    const sRelTk = Math.min(2.7, pctTk * 5.4);
    const sRaw = Math.min(2.7, Math.max(0, Math.log10(Math.max(tradeUsd, 10_000) / 25_000) * 1.18));
    const sPoi = Math.min(2.3, Math.sqrt(Math.max(poiEff, 0)) * 1.2);
    const sDvol = Math.min(0.9, dvolEff / 44.4);
    let sExec = 0;
    if (side === "ASK") {
      const execBase = execType === "SWEEP" ? 0.9 : tradeUsd >= 750_000 ? 0.7 : 0.35;
      sExec = execBase + (sideConf === "high" || sideConf === "medium" ? 0.5 : 0);
    } else if (side === "BID") {
      sExec = execType === "SWEEP" || execType === "BLOCK" ? 0.1 : 0;
    }
    const catPen = CATEGORY_PENALTY[category] ?? -0.5;
    const structPen = STRUCTURED_GUESSES.has(structure) ? -0.4 : 0;
    const hedgePen = detTag === "ETF_PUT_HEDGE?" ? -0.4 : 0;
    whaleScore =
      Math.round(
        Math.min(10, Math.max(0, sRelTk + sRaw + sPoi + sDvol + sExec + catPen + structPen + hedgePen)) * 10
      ) / 10;
    if (!lead) whaleScore = Math.min(whaleScore, NON_LEAD_SCORE_CAP);
  }

  const alarm =
    row.unusual_alarm != null
      ? row.unusual_alarm
      : whaleScore >= 6.3 &&
        lead &&
        (execType === "SWEEP" || execType === "BLOCK") &&
        hedgeRisk === "low" &&
        detTag !== "ETF_PUT_HEDGE?" &&
        detTag !== "CALL_SOLD_AT_BID" &&
        detTag !== "PUT_SOLD_AT_BID" &&
        detTag !== "MULTI_LEG";

  return { whaleScore, pctTk, alarm, tradeUsd, lead, category, structure, hedgeRisk };
}

function SortIndicator({ active, dir }: { active: boolean; dir: "asc" | "desc" }) {
  if (!active) return <span className="ml-1 text-dim/40">↕</span>;
  return <span className="ml-1 text-amber">{dir === "desc" ? "▼" : "▲"}</span>;
}

export function FlowBoard({ initialData, dates, selectedDate, isExplicitDate = false }: FlowBoardProps) {
  const router = useRouter();
  const [data, setData] = useState<FlowSignalDocument | null>(initialData);
  const [dateOptions, setDateOptions] = useState<string[]>(dates);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    setData(initialData);
  }, [initialData]);

  useEffect(() => {
    setDateOptions(dates);
  }, [dates]);

  const [search, setSearch] = useState("");
  const [category, setCategory] = useState<"all" | "single_stock" | "index_etf">("all");
  const [optFilter, setOptFilter] = useState<"all" | "call" | "put" | "ASK" | "BID">("all");
  const [dteMode, setDteMode] = useState<"all" | "short7" | "swing" | "near">("all");
  const [minPremium, setMinPremium] = useState<number>(100_000);
  const [singleLegOnly, setSingleLegOnly] = useState(true);
  const [alarmsOnly, setAlarmsOnly] = useState(false);
  const [flowCatFilter, setFlowCatFilter] = useState<string>("all");

  const [tapeSort, setTapeSort] = useState<TapeSortKey>("time_ny");
  const [tapeDir, setTapeDir] = useState<"desc" | "asc">("desc");

  const [tickerSort, setTickerSort] = useState<TickerSortKey>("total_premium");
  const [tickerDir, setTickerDir] = useState<"desc" | "asc">("desc");

  async function handleRefresh() {
    setRefreshing(true);
    setErrorMsg(null);
    try {
      const targetDate = isExplicitDate ? (selectedDate ?? undefined) : undefined;
      const [freshDates, fresh] = await Promise.all([
        getFlowDates(true).catch(() => dateOptions),
        getFlowSignal(targetDate, true),
      ]);
      if (fresh) {
        setData(fresh);
        if (fresh.date && !freshDates.includes(fresh.date)) {
          setDateOptions([fresh.date, ...freshDates]);
        } else {
          setDateOptions(freshDates);
        }
      } else {
        setDateOptions(freshDates);
      }
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : "Failed to refresh flow data");
    } finally {
      setRefreshing(false);
    }
  }

  function toggleTapeSort(key: TapeSortKey) {
    if (tapeSort === key) {
      setTapeDir((d) => (d === "desc" ? "asc" : "desc"));
    } else {
      setTapeSort(key);
      setTapeDir(key === "dte" || key === "lead_rank" ? "asc" : "desc");
    }
  }

  function toggleTickerSort(key: TickerSortKey) {
    if (tickerSort === key) {
      setTickerDir((d) => (d === "desc" ? "asc" : "desc"));
    } else {
      setTickerSort(key);
      setTickerDir("desc");
    }
  }

  const tickerPremMap = useMemo(() => {
    const m = new Map<string, number>();
    for (const tf of data?.ticker_flow ?? []) {
      m.set(tf.ticker.toUpperCase(), (tf.call_premium_usd ?? 0) + (tf.put_premium_usd ?? 0));
    }
    return m;
  }, [data]);

  const rawFeedRows: ScoredRow[] = useMemo(() => {
    if (!data) return [];
    const base: FlowSpikeItem[] =
      data.flow_feed && data.flow_feed.length > 0
        ? data.flow_feed
        : (data.ticker_flow ?? []).flatMap((tf) =>
            (tf.volume_spikes ?? []).map((vs) => ({
              ...vs,
              ticker: vs.ticker ?? tf.ticker,
              category: vs.category ?? tf.category,
              stock_price: vs.stock_price ?? (tf.spot_price ?? undefined),
              iv30: vs.iv30 ?? tf.iv30,
              net_gex_millions: vs.net_gex_millions ?? tf.net_gex_millions,
            }))
          );

    return base.map((row) => {
      const { whaleScore, pctTk, alarm, tradeUsd, lead, category, structure, hedgeRisk } =
        computeWhaleMetrics(row, tickerPremMap);
      return {
        ...row,
        _w: whaleScore,
        _pctTk: pctTk,
        _alarm: alarm,
        _tradeUsd: tradeUsd,
        _timeNy: row.time_ny ?? row.largest_trade_time_ny ?? "-",
        _lead: lead,
        _category: category,
        _structure: structure,
        _hedgeRisk: hedgeRisk,
      };
    });
  }, [data, tickerPremMap]);

  const alarmCount = useMemo(
    () => rawFeedRows.filter((r) => r._alarm).length,
    [rawFeedRows]
  );

  const stats = useMemo<FlowStats>(() => {
    if (data?.flow_stats) return data.flow_stats;
    const s: FlowStats = {
      total_feed_prints: rawFeedRows.length,
      single_leg_prints: 0,
      multi_leg_prints: 0,
      directional_leads: 0,
      alarm_count: 0,
      directional_long_prints: 0,
      directional_short_prints: 0,
      overwrite_prints: 0,
      hedge_or_macro_prints: 0,
      support_prints: 0,
      vol_structure_prints: 0,
      unclear_prints: 0,
      ticker_count: (data?.ticker_flow ?? []).length,
    };
    for (const r of rawFeedRows) {
      if (r._category === "multi_leg") {
        s.multi_leg_prints += 1;
        continue;
      }
      s.single_leg_prints += 1;
      if (r._category === "directional_long") s.directional_long_prints += 1;
      else if (r._category === "directional_short") s.directional_short_prints += 1;
      else if (r._category === "overwrite") s.overwrite_prints += 1;
      else if (r._category === "hedge_or_macro") s.hedge_or_macro_prints += 1;
      else if (r._category === "support") s.support_prints += 1;
      else if (r._category === "vol_structure") s.vol_structure_prints += 1;
      else s.unclear_prints += 1;
      if (r._lead) s.directional_leads += 1;
      if (r._alarm) s.alarm_count += 1;
    }
    return s;
  }, [data, rawFeedRows]);

  const digestMap = useMemo(() => {
    const m = new Map<string, FlowDigestEntry>();
    for (const d of data?.flow_digest ?? []) {
      m.set(d.ticker.toUpperCase(), d);
    }
    return m;
  }, [data]);

  const filteredAndSortedRows = useMemo(() => {
    const q = search.trim().toUpperCase();
    const list = rawFeedRows.filter((row) => {
      const tk = (row.ticker ?? "").toUpperCase();
      if (q && !tk.includes(q)) return false;
      if (category !== "all" && row.category !== category) return false;
      if (optFilter === "call" && row.type?.toLowerCase() !== "call") return false;
      if (optFilter === "put" && row.type?.toLowerCase() !== "put") return false;
      if (optFilter === "ASK" && row.side !== "ASK") return false;
      if (optFilter === "BID" && row.side !== "BID") return false;
      if (dteMode === "short7" && (row.dte == null || row.dte > 7)) return false;
      if (dteMode === "swing" && row.near_expiry) return false;
      if (dteMode === "near" && !row.near_expiry) return false;
      if (minPremium > 0 && row._tradeUsd < minPremium) return false;
      const isMulti =
        row.exec_type === "MULTI-LEG" || row.multi_leg === "MULTI-LEG" || row.multi_leg === "SPREAD?";
      if (singleLegOnly && isMulti) return false;
      if (alarmsOnly && !row._alarm) return false;
      if (flowCatFilter === "leads" && !row._lead) return false;
      if (
        flowCatFilter !== "all" &&
        flowCatFilter !== "leads" &&
        row._category !== flowCatFilter
      ) {
        return false;
      }
      return true;
    });

    const mult = tapeDir === "desc" ? -1 : 1;
    list.sort((a, b) => {
      if (tapeSort === "time_ny") {
        const cmp = a._timeNy.localeCompare(b._timeNy);
        if (cmp !== 0) return cmp * mult;
        return (b._tradeUsd - a._tradeUsd);
      }
      const valA =
        tapeSort === "whale_score"
          ? a._w
          : tapeSort === "lead_rank"
          ? a.lead_rank ?? 9999
          : tapeSort === "trade_usd"
          ? a._tradeUsd
          : tapeSort === "pct_ticker_prem"
          ? a._pctTk
          : tapeSort === "vol_oi_ratio"
          ? a.vol_oi_ratio ?? 0
          : tapeSort === "print_oi_ratio"
          ? a.print_oi_ratio ?? 0
          : a.dte ?? 9999;
      const valB =
        tapeSort === "whale_score"
          ? b._w
          : tapeSort === "lead_rank"
          ? b.lead_rank ?? 9999
          : tapeSort === "trade_usd"
          ? b._tradeUsd
          : tapeSort === "pct_ticker_prem"
          ? b._pctTk
          : tapeSort === "vol_oi_ratio"
          ? b.vol_oi_ratio ?? 0
          : tapeSort === "print_oi_ratio"
          ? b.print_oi_ratio ?? 0
          : b.dte ?? 9999;
      if (valA !== valB) return (valA - valB) * mult;
      return b._tradeUsd - a._tradeUsd;
    });

    return list;
  }, [rawFeedRows, search, category, optFilter, dteMode, minPremium, singleLegOnly, alarmsOnly, flowCatFilter, tapeSort, tapeDir]);

  const filteredAndSortedTickers: FlowTickerSummary[] = useMemo(() => {
    const q = search.trim().toUpperCase();
    const list = (data?.ticker_flow ?? []).filter((t) => {
      if (q && !t.ticker.toUpperCase().includes(q)) return false;
      if (category !== "all" && t.category !== category) return false;
      return true;
    });

    const mult = tickerDir === "desc" ? -1 : 1;
    list.sort((a, b) => {
      const getVal = (t: FlowTickerSummary): number => {
        if (tickerSort === "total_premium") return (t.call_premium_usd ?? 0) + (t.put_premium_usd ?? 0);
        if (tickerSort === "dir_net") {
          return digestMap.get(t.ticker.toUpperCase())?.net_directional_premium_usd ?? 0;
        }
        if (tickerSort === "call_premium_usd") return t.call_premium_usd ?? 0;
        if (tickerSort === "put_premium_usd") return t.put_premium_usd ?? 0;
        if (tickerSort === "ticker_pc_ratio") return t.ticker_pc_ratio ?? 0;
        if (tickerSort === "iv30") return t.iv30 ?? -9999;
        if (tickerSort === "net_gex_millions") return t.net_gex_millions ?? -999999;
        return t.short_vol_pct ?? t.finra_short_pct ?? -9999;
      };
      return (getVal(a) - getVal(b)) * mult;
    });

    return list;
  }, [data, search, category, tickerSort, tickerDir, digestMap]);

  if (!data || data.notFound) {
    return (
      <div className="border border-border bg-surface p-10 text-center">
        <div className="font-mono text-[12px] uppercase tracking-widest text-dim">Options Flow Desk</div>
        <p className="mt-2 font-mono text-[13px] text-secondary">
          No options flow snapshot available yet. Wait for the next 15-minute market scan.
        </p>
      </div>
    );
  }

  const single = data.single_stock_sentiment;
  const idx = data.index_etf_sentiment;
  const cboe = data.market_ratios ?? data.cboe_market_ratios ?? {};
  const ratiosUpdated = data.ratios_updated_at ?? data.cboe_scraped_at;

  return (
    <div className="space-y-5">
      {/* ── Desk Header ───────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-4">
        <div>
          <div className="flex items-center gap-2.5 font-mono text-[11px] uppercase tracking-[0.14em] text-dim">
            <span>Options Flow Desk</span>
            <span className="text-border">/</span>
            <span>Directional &amp; Structural Flow</span>
            {alarmCount > 0 && (
              <>
                <span className="text-border">/</span>
                <button
                  type="button"
                  onClick={() => setAlarmsOnly((v) => !v)}
                  className={`border px-2 py-0.5 font-semibold transition-colors ${
                    alarmsOnly
                      ? "border-[#facc15] bg-[#facc15]/20 text-[#facc15]"
                      : "border-[#facc15]/60 bg-[#facc15]/10 text-[#facc15] hover:bg-[#facc15]/20"
                  }`}
                >
                  {alarmCount} UNUSUAL {alarmCount === 1 ? "ALARM" : "ALARMS"}
                </button>
              </>
            )}
          </div>
          <div className="mt-1.5 flex flex-wrap items-baseline gap-4">
            <h1 className="font-mono text-[22px] font-semibold tracking-tight text-ink">
              Institutional Flow Blotter
            </h1>
            <span className="font-mono text-[13px] text-dim">
              Session <span className="text-secondary">{data.date}</span>
              {data.data_as_of_ny ? (
                <>
                  {" "}
                  · Tape <span className="text-amber">{data.data_as_of_ny}</span>
                </>
              ) : null}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {dateOptions.length > 0 && (
            <select
              aria-label="Flow session date"
              value={data.date ?? selectedDate ?? dateOptions[0]}
              onChange={(e) => {
                const chosen = e.target.value;
                if (chosen === dateOptions[0]) {
                  router.push("/flow");
                } else {
                  router.push(`/flow?date=${encodeURIComponent(chosen)}`);
                }
              }}
              className="border border-border bg-surface px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-amber"
            >
              {dateOptions.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          )}
          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing}
            className="border border-border-hi bg-surface-hi px-3.5 py-2 font-mono text-[12px] uppercase tracking-wider text-amber transition-colors hover:border-amber disabled:opacity-50"
          >
            {refreshing ? "Refreshing…" : "Refresh Tape"}
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="border border-down/50 bg-down-dim px-4 py-3 font-mono text-[13px] text-down">
          {errorMsg}
        </div>
      )}

      {/* ── Architectural Market Ledger Strip ─────────────────────────────── */}
      <div className="grid grid-cols-1 divide-y divide-border border border-border bg-surface md:grid-cols-3 md:divide-x md:divide-y-0">
        {/* Single-Stock Flow */}
        <div className="p-4">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[11px] uppercase tracking-[0.1em] text-dim">
              Single-Stock Flow
            </span>
            <span className={`font-mono text-[11px] font-semibold ${directionColor(single?.overall_direction)}`}>
              {directionLabel(single?.overall_direction)}
            </span>
          </div>
          <div className="mt-2 flex items-baseline gap-2.5">
            <span className="num text-[26px] font-semibold leading-none text-ink">
              {single?.put_call_ratio != null ? single.put_call_ratio.toFixed(2) : "—"}
            </span>
            <span className="font-mono text-[12px] text-dim">P/C Ratio</span>
          </div>
          <div className="mt-2.5 flex items-center justify-between border-t border-border/60 pt-2 font-mono text-[12px]">
            <span className="text-up">Calls {fmtUsd(single?.total_call_premium_usd)}</span>
            <span className="text-down">Puts {fmtUsd(single?.total_put_premium_usd)}</span>
          </div>
        </div>

        {/* Index / Macro ETF Flow */}
        <div className="p-4">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[11px] uppercase tracking-[0.1em] text-dim">
              Index / ETF Flow
            </span>
            <span className={`font-mono text-[11px] font-semibold ${directionColor(idx?.overall_direction)}`}>
              {directionLabel(idx?.overall_direction)}
            </span>
          </div>
          <div className="mt-2 flex items-baseline gap-2.5">
            <span className="num text-[26px] font-semibold leading-none text-ink">
              {idx?.put_call_ratio != null ? idx.put_call_ratio.toFixed(2) : "—"}
            </span>
            <span className="font-mono text-[12px] text-dim">P/C (incl. hedges)</span>
          </div>
          <div className="mt-2.5 flex items-center justify-between border-t border-border/60 pt-2 font-mono text-[12px]">
            <span className="text-up">Calls {fmtUsd(idx?.total_call_premium_usd)}</span>
            <span className="text-down">Puts {fmtUsd(idx?.total_put_premium_usd)}</span>
          </div>
        </div>

        {/* Official Market Ratios */}
        <div className="p-4">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[11px] uppercase tracking-[0.1em] text-dim">
              Market Put / Call Benchmarks
            </span>
            <span className="font-mono text-[11px] text-dim">
              {ratiosUpdated ? ratiosUpdated.slice(11, 16) + "Z" : ""}
            </span>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 font-mono text-[13px]">
            <div className="flex items-baseline justify-between border-b border-border/40 pb-1">
              <span className="text-[11px] text-dim">EQUITY</span>
              <span className="num font-semibold text-ink">{cboe["EQUITY PUT/CALL RATIO"] ?? "—"}</span>
            </div>
            <div className="flex items-baseline justify-between border-b border-border/40 pb-1">
              <span className="text-[11px] text-dim">INDEX</span>
              <span className="num font-semibold text-ink">{cboe["INDEX PUT/CALL RATIO"] ?? "—"}</span>
            </div>
            <div className="flex items-baseline justify-between">
              <span className="text-[11px] text-dim">TOTAL</span>
              <span className="num font-semibold text-ink">{cboe["TOTAL PUT/CALL RATIO"] ?? "—"}</span>
            </div>
            <div className="flex items-baseline justify-between">
              <span className="text-[11px] text-dim">VIX</span>
              <span className="num font-semibold text-ink">{cboe["VIX PUT/CALL RATIO"] ?? "—"}</span>
            </div>
          </div>
        </div>
      </div>

      {/* ── Flow Quality Summary ──────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border border-border bg-surface px-4 py-2.5 font-mono text-[11px]">
        <span className="uppercase tracking-[0.1em] text-dim">Flow Quality</span>
        <span title="Directional ASK-side prints with medium/high side confidence">
          <span className="font-semibold text-up">{stats.directional_leads}</span>{" "}
          <span className="text-dim">leads</span>{" "}
          <span className="text-dim">
            ({stats.directional_long_prints} long / {stats.directional_short_prints} short)
          </span>
        </span>
        <span title="Unusual alarms require a directional ASK lead, sweep/block, low hedge risk, W ≥ 6.3">
          <span className="font-semibold text-[#facc15]">{stats.alarm_count}</span>{" "}
          <span className="text-dim">alarms</span>
        </span>
        <span title="Bid-side calls (overwrites/exits) - excluded from directional ranking">
          <span className="font-semibold text-secondary">{stats.overwrite_prints}</span>{" "}
          <span className="text-dim">overwrites</span>
        </span>
        <span title="Index/macro ETF calls/puts and hedge-like structures">
          <span className="font-semibold text-secondary">{stats.hedge_or_macro_prints}</span>{" "}
          <span className="text-dim">hedge/macro</span>
        </span>
        <span title="Bid-side put selling (income/support), not urgent directional buying">
          <span className="font-semibold text-secondary">{stats.support_prints}</span>{" "}
          <span className="text-dim">support</span>
        </span>
        <span title="Long-vol structures, low-confidence/MID sides, and complex spreads">
          <span className="font-semibold text-secondary">
            {stats.vol_structure_prints + stats.unclear_prints}
          </span>{" "}
          <span className="text-dim">vol/unclear</span>
        </span>
        <span className="ml-auto text-dim">
          {stats.single_leg_prints} single-leg / {stats.multi_leg_prints} multi-leg /{" "}
          {stats.total_feed_prints} prints
        </span>
      </div>

      {/* ── Quick Ticker Selector Strip ───────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={() => setSearch("")}
          className={`border px-2.5 py-1.5 font-mono text-[12px] transition-colors ${
            search === ""
              ? "border-amber bg-amber-dim font-semibold text-amber"
              : "border-border bg-surface text-secondary hover:border-border-hi"
          }`}
        >
          ALL ({rawFeedRows.length})
        </button>
        {(data.ticker_flow ?? []).slice(0, 14).map((tf) => {
          const active = search.toUpperCase() === tf.ticker;
          return (
            <button
              key={tf.ticker}
              type="button"
              onClick={() => setSearch(active ? "" : tf.ticker)}
              className={`border px-2.5 py-1.5 font-mono text-[12px] transition-colors ${
                active
                  ? "border-amber bg-amber-dim text-amber"
                  : "border-border bg-surface text-secondary hover:border-border-hi"
              }`}
            >
              <span className="font-semibold text-ink">{tf.ticker}</span>{" "}
              <span className={tf.ticker_pc_ratio < 0.7 ? "text-up" : tf.ticker_pc_ratio > 1.0 ? "text-down" : "text-dim"}>
                {tf.ticker_pc_ratio.toFixed(2)}
              </span>
            </button>
          );
        })}
      </div>

      {/* ── Filter & Sort Bar ─────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-2.5 border border-border bg-surface p-3">
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Ticker (e.g. NVDA)"
          className="w-36 border border-border bg-bg px-3 py-1.5 font-mono text-[12px] uppercase text-ink placeholder:text-dim outline-none focus:border-amber"
        />

        <div className="flex border border-border bg-bg p-0.5 font-mono text-[12px]">
          {([
            ["all", "All"],
            ["single_stock", "Stocks"],
            ["index_etf", "ETFs"],
          ] as const).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setCategory(val)}
              className={`px-2.5 py-1 ${category === val ? "bg-surface-hi font-semibold text-amber" : "text-dim hover:text-secondary"}`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex border border-border bg-bg p-0.5 font-mono text-[12px]">
          {([
            ["all", "All"],
            ["call", "Calls"],
            ["put", "Puts"],
            ["ASK", "ASK"],
            ["BID", "BID"],
          ] as const).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setOptFilter(val)}
              className={`px-2.5 py-1 ${optFilter === val ? "bg-surface-hi font-semibold text-amber" : "text-dim hover:text-secondary"}`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex border border-border bg-bg p-0.5 font-mono text-[12px]">
          {([
            ["all", "All DTE"],
            ["short7", "0–7d"],
            ["swing", ">2d"],
            ["near", "≤2d"],
          ] as const).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setDteMode(val)}
              className={`px-2.5 py-1 ${dteMode === val ? "bg-surface-hi font-semibold text-amber" : "text-dim hover:text-secondary"}`}
            >
              {label}
            </button>
          ))}
        </div>

        <select
          aria-label="Flow intent filter"
          value={flowCatFilter}
          onChange={(e) => setFlowCatFilter(e.target.value)}
          className="border border-border bg-bg px-2.5 py-1.5 font-mono text-[12px] text-secondary outline-none focus:border-amber"
        >
          <option value="all">Intent: All</option>
          <option value="leads">Intent: Directional Leads</option>
          <option value="directional_long">Intent: Dir Long (ASK calls)</option>
          <option value="directional_short">Intent: Dir Short (ASK puts)</option>
          <option value="hedge_or_macro">Intent: Hedge / Macro</option>
          <option value="overwrite">Intent: Overwrite</option>
          <option value="support">Intent: Support / Put Sales</option>
          <option value="vol_structure">Intent: Vol Structure</option>
          <option value="unclear">Intent: Unclear</option>
          <option value="multi_leg">Intent: Multi-Leg</option>
        </select>

        <select
          aria-label="Minimum whale print"
          value={minPremium}
          onChange={(e) => setMinPremium(Number(e.target.value))}
          className="border border-border bg-bg px-2.5 py-1.5 font-mono text-[12px] text-secondary outline-none focus:border-amber"
        >
          <option value={0}>Print $: All</option>
          <option value={50000}>Print ≥ $50k</option>
          <option value={100000}>Print ≥ $100k</option>
          <option value={250000}>Print ≥ $250k</option>
          <option value={500000}>Print ≥ $500k</option>
          <option value={1000000}>Print ≥ $1M</option>
        </select>

        <button
          type="button"
          onClick={() => setMinPremium((v) => (v === 0 ? 100_000 : 0))}
          className={`border px-2.5 py-1.5 font-mono text-[12px] transition-colors ${
            minPremium === 0
              ? "border-amber bg-amber-dim font-semibold text-amber"
              : "border-border bg-bg text-secondary hover:border-border-hi hover:text-ink"
          }`}
        >
          {minPremium === 0 ? "Showing All" : "Show All ($25k+)"}
        </button>

        {/* Quick Sort Toggle */}
        <div className="flex items-center gap-1 border border-border bg-bg p-0.5 font-mono text-[12px]">
          <span className="px-2 text-[11px] uppercase text-dim">Sort:</span>
          {([
            ["time_ny", "Latest NY"],
            ["whale_score", "Whale Score"],
            ["lead_rank", "Lead Rank"],
            ["trade_usd", "Trade $"],
            ["pct_ticker_prem", "Tk %"],
            ["print_oi_ratio", "Print/OI"],
            ["vol_oi_ratio", "Vol/OI"],
            ["dte", "DTE"],
          ] as const).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => toggleTapeSort(val)}
              className={`px-2.5 py-1 ${
                tapeSort === val ? "bg-surface-hi font-semibold text-amber" : "text-dim hover:text-secondary"
              }`}
            >
              {label}
              {tapeSort === val ? (tapeDir === "desc" ? " ↓" : " ↑") : ""}
            </button>
          ))}
        </div>

        <div className="ml-auto flex items-center gap-4 font-mono text-[12px]">
          <label className="flex cursor-pointer items-center gap-1.5 text-[#facc15]">
            <input
              type="checkbox"
              checked={alarmsOnly}
              onChange={(e) => setAlarmsOnly(e.target.checked)}
              className="accent-[#facc15]"
            />
            Alarms Only
          </label>
          <label className="flex cursor-pointer items-center gap-1.5 text-secondary">
            <input
              type="checkbox"
              checked={singleLegOnly}
              onChange={(e) => setSingleLegOnly(e.target.checked)}
              className="accent-amber"
            />
            Single-Leg Only
          </label>
        </div>
      </div>

      {/* ── Main Whale Prints Blotter ─────────────────────────────────────── */}
      <div className="border border-border bg-surface">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div className="flex items-center gap-3">
            <span className="font-mono text-[12px] font-semibold uppercase tracking-[0.1em] text-ink">
              Whale Prints Tape ({filteredAndSortedRows.length} shown)
            </span>
            <span className="font-mono text-[11px] text-dim">
              Yellow outline = Unusual Alarm (directional ASK lead, W ≥ 6.3). Hedge / overwrite / support /
              vol-structure prints are capped at 5.5 and cannot alarm.
            </span>
          </div>
          <span className="font-mono text-[11px] text-dim">
            15m+ delayed · Click any column header to sort
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left font-mono text-[13px]">
            <thead>
              <tr className="border-b border-border bg-surface-hi/70 text-[11px] uppercase tracking-wider text-dim">
                <th className="px-3.5 py-2.5">
                  <button type="button" onClick={() => toggleTapeSort("whale_score")} className="inline-flex items-center uppercase hover:text-ink">
                    Score <SortIndicator active={tapeSort === "whale_score"} dir={tapeDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5">
                  <button type="button" onClick={() => toggleTapeSort("time_ny")} className="inline-flex items-center uppercase hover:text-ink">
                    Time NY <SortIndicator active={tapeSort === "time_ny"} dir={tapeDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5">Ticker</th>
                <th className="px-3 py-2.5">C/P</th>
                <th className="px-3.5 py-2.5 text-right">Strike</th>
                <th className="px-3.5 py-2.5">
                  <button type="button" onClick={() => toggleTapeSort("dte")} className="inline-flex items-center uppercase hover:text-ink">
                    Expiry (DTE) <SortIndicator active={tapeSort === "dte"} dir={tapeDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5 text-right">Spot / ITM%</th>
                <th className="px-3 py-2.5">Exec</th>
                <th className="px-3 py-2.5">Lean</th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTapeSort("trade_usd")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    Trade $ (Qty) <SortIndicator active={tapeSort === "trade_usd"} dir={tapeDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTapeSort("pct_ticker_prem")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    Tk% <SortIndicator active={tapeSort === "pct_ticker_prem"} dir={tapeDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTapeSort("vol_oi_ratio")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    Vol / OI [p/OI] <SortIndicator active={tapeSort === "vol_oi_ratio"} dir={tapeDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5">Intent / Flags</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {filteredAndSortedRows.length === 0 ? (
                <tr>
                  <td colSpan={13} className="px-4 py-10 text-center text-[13px] text-dim">
                    No whale prints match your active filters.
                  </td>
                </tr>
              ) : (
                filteredAndSortedRows.map((row, i) => {
                  const isCall = row.type?.toLowerCase() === "call";
                  const tradeCts = row.trade_contracts ?? row.largest_trade_contracts ?? 0;
                  const tradePx = row.trade_price ?? row.largest_trade_price;
                  const execType = row.exec_type ?? (row.multi_leg ? "MULTI-LEG" : "BLOCK");
                  const sideConf = sideConfidenceNorm(row);
                  const sideTitle =
                    (row.side_confidence
                      ? `Side confidence: ${sideConf}`
                      : "Side confidence: inferred") +
                    (row.quote_bid != null && row.quote_ask != null
                      ? ` · quote ${row.quote_bid}/${row.quote_ask}`
                      : "");
                  const rowCls = row._alarm
                    ? "transition-colors hover:bg-surface-hi/55 [&>td]:border-y [&>td]:border-[#facc15]/85 [&>td:first-child]:border-l-[3px] [&>td:first-child]:border-l-[#facc15] [&>td:last-child]:border-r [&>td:last-child]:border-r-[#facc15]/85"
                    : "transition-colors hover:bg-surface-hi/55";

                  return (
                    <tr
                      key={`${row.print_id ?? row.contract ?? row.ticker}-${row._timeNy}-${i}`}
                      className={rowCls}
                    >
                      <td className="num whitespace-nowrap px-3.5 py-2.5">
                        <span
                          title={`Intent: ${row._category}${row._structure ? ` · structure: ${row._structure}` : ""} · hedge risk: ${row._hedgeRisk}`}
                          className={`inline-block min-w-[44px] border px-1.5 py-0.5 text-center text-[12px] font-semibold ${
                            row._alarm
                              ? "border-[#facc15] bg-bg text-[#facc15]"
                              : row._lead
                              ? "border-amber/50 bg-amber-dim text-amber"
                              : "border-border bg-bg text-dim"
                          }`}
                        >
                          {row._w.toFixed(1)}
                        </span>
                        {row._lead && row.lead_rank != null && (
                          <span
                            className="ml-1.5 text-[10px] font-semibold text-amber"
                            title="Directional lead rank"
                          >
                            #{row.lead_rank}
                          </span>
                        )}
                      </td>
                      <td className="num whitespace-nowrap px-3.5 py-2.5 text-secondary">
                        {row._timeNy && row._timeNy !== "-" ? row._timeNy : "—"}
                      </td>
                      <td className="px-3.5 py-2.5 font-semibold text-ink">
                        <button
                          type="button"
                          onClick={() => setSearch(row.ticker ?? "")}
                          className="hover:text-amber"
                        >
                          {row.ticker ?? "?"}
                        </button>
                      </td>
                      <td className="px-3 py-2.5">
                        <span
                          className={`px-2 py-0.5 text-[11px] font-semibold ${
                            isCall ? "bg-up-dim text-up" : "bg-down-dim text-down"
                          }`}
                        >
                          {isCall ? "CALL" : "PUT"}
                        </span>
                      </td>
                      <td className="num px-3.5 py-2.5 text-right font-medium text-ink">
                        ${row.strike}
                      </td>
                      <td className="num whitespace-nowrap px-3.5 py-2.5 text-secondary">
                        {row.expiry}{" "}
                        <span className={(row.dte ?? 99) <= 7 ? "font-semibold text-amber" : "text-dim"}>
                          ({row.dte ?? "?"}d)
                        </span>
                      </td>
                      <td className="num whitespace-nowrap px-3.5 py-2.5 text-right text-secondary">
                        {row.stock_price != null ? `$${row.stock_price}` : "—"}
                        {row.itm_pct != null ? (
                          <span className="ml-1.5 text-[11px] text-dim">({row.itm_pct}%)</span>
                        ) : null}
                      </td>
                      <td className="whitespace-nowrap px-3.5 py-2.5">
                        <span
                          className={`px-2 py-0.5 text-[11px] font-semibold ${
                            execType === "SWEEP"
                              ? "border border-amber/50 bg-amber-dim text-amber"
                              : execType === "MULTI-LEG"
                              ? "bg-surface-hi text-dim"
                              : "bg-surface-hi text-secondary"
                          }`}
                        >
                          {execType}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-3.5 py-2.5">
                        {row.side ? (
                          <span className="inline-flex items-center gap-1" title={sideTitle}>
                            <span
                              className={`px-2 py-0.5 text-[11px] font-semibold ${
                                row.side === "ASK"
                                  ? "bg-up-dim text-up"
                                  : row.side === "BID"
                                  ? "bg-down-dim text-down"
                                  : "bg-surface-hi text-secondary"
                              }`}
                            >
                              {row.side}
                            </span>
                            {row.side_confidence && (
                              <span
                                className={`text-[10px] font-semibold ${
                                  sideConf === "low"
                                    ? "text-amber"
                                    : sideConf === "medium"
                                    ? "text-secondary"
                                    : "text-dim"
                                }`}
                              >
                                {sideConf === "high" ? "H" : sideConf === "medium" ? "M" : sideConf === "low" ? "L" : "?"}
                              </span>
                            )}
                          </span>
                        ) : (
                          <span className="text-dim">—</span>
                        )}
                      </td>
                      <td className="num whitespace-nowrap px-3.5 py-2.5 text-right text-ink">
                        {row._tradeUsd > 0 ? (
                          <>
                            <span className="font-semibold text-amber">
                              {fmtUsd(row._tradeUsd)}
                            </span>
                            <span className="ml-1.5 text-[11px] text-dim">
                              ({tradeCts.toLocaleString()}
                              {tradePx != null ? ` @ $${tradePx}` : ""})
                            </span>
                          </>
                        ) : (
                          <span className="text-dim">—</span>
                        )}
                      </td>
                      <td className="num whitespace-nowrap px-3.5 py-2.5 text-right">
                        <span className={row._pctTk >= 0.35 ? "font-semibold text-amber" : "text-secondary"}>
                          {row._pctTk > 0 ? `${row._pctTk.toFixed(2)}%` : "—"}
                        </span>
                      </td>
                      <td className="num whitespace-nowrap px-3.5 py-2.5 text-right text-secondary">
                        {row.volume.toLocaleString()} / {row.open_interest.toLocaleString()}{" "}
                        <span className="text-amber">({row.vol_oi_ratio}x)</span>
                        {row.print_oi_ratio != null ? (
                          <span className="ml-1.5 text-[11px] text-ink">
                            [{row.print_oi_ratio}x]
                          </span>
                        ) : null}
                      </td>
                      <td className="whitespace-nowrap px-3.5 py-2.5">
                        <div className="flex flex-wrap gap-1.5">
                          {row._alarm && (
                            <span className="border border-[#facc15] bg-[#facc15]/15 px-1.5 py-0.5 text-[10px] font-semibold text-[#facc15]">
                              ALARM
                            </span>
                          )}
                          <span
                            title={
                              row._structure
                                ? `Structure: ${row._structure} · hedge risk: ${row._hedgeRisk}`
                                : `Intent: ${row._category}`
                            }
                            className={`px-1.5 py-0.5 text-[10px] font-semibold ${categoryBadgeClass(row._category)}`}
                          >
                            {FLOW_CATEGORY_LABEL[row._category] ?? row._category}
                          </span>
                          {row._structure && row._structure !== "mixed_or_unclear" && (
                            <span
                              title={`Structure guess: ${row._structure} · hedge risk: ${row._hedgeRisk}`}
                              className="border border-border-hi bg-surface-hi px-1.5 py-0.5 text-[10px] text-secondary"
                            >
                              {structureLabel(row._structure)}
                            </span>
                          )}
                          {row.opening_proxy === "high" && (
                            <span
                              title="Opening proxy: print size >= existing OI (proxy only, not confirmed OI delta)"
                              className="border border-border-hi bg-surface-hi px-1.5 py-0.5 text-[10px] text-secondary"
                            >
                              OPEN?
                            </span>
                          )}
                          {row.earnings_near && row.earnings_days_until != null && (
                            <span
                              title={`Earnings ${row.earnings_date ?? ""} (${row.earnings_days_until}d)`}
                              className="border border-amber/40 bg-amber-dim px-1.5 py-0.5 text-[10px] text-amber"
                            >
                              EARN {row.earnings_days_until}d
                            </span>
                          )}
                          {row.ai_intent && (
                            <span
                              title={row.ai_note ?? ""}
                              className={`px-1.5 py-0.5 text-[10px] font-semibold ${
                                row.ai_intent === "DIR_BULL"
                                  ? "bg-up-dim text-up"
                                  : row.ai_intent === "DIR_BEAR"
                                  ? "bg-down-dim text-down"
                                  : "border border-border-hi bg-surface-hi text-secondary"
                              }`}
                            >
                              {row.ai_intent.replace(/_/g, " ")}
                            </span>
                          )}
                          {(row.multi_leg === "MULTI-LEG" || row.multi_leg === "SPREAD?") && (
                            <span className="border border-amber/40 bg-amber-dim px-1.5 py-0.5 text-[10px] text-amber">
                              {row.multi_leg}
                            </span>
                          )}
                          {row.near_expiry && (
                            <span className="border border-border-hi bg-surface-hi px-1.5 py-0.5 text-[10px] text-secondary">
                              NEAR≤2d
                            </span>
                          )}
                          {row.is_new_this_scrape && (
                            <span
                              title="First seen in this scrape"
                              className="border border-up/40 bg-up-dim px-1.5 py-0.5 text-[10px] text-up"
                            >
                              NEW
                            </span>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* ── Per-Ticker Structure & Gamma Table ────────────────────────────── */}
      <div className="border border-border bg-surface">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <span className="font-mono text-[12px] font-semibold uppercase tracking-[0.1em] text-ink">
            Ticker Structure &amp; Gamma Positioning ({filteredAndSortedTickers.length} tickers)
          </span>
          <div className="flex items-center gap-1 font-mono text-[11px]">
            <span className="mr-1 uppercase text-dim">Sort:</span>
            {([
              ["total_premium", "Total $"],
              ["dir_net", "Dir Net"],
              ["call_premium_usd", "Call $"],
              ["put_premium_usd", "Put $"],
              ["ticker_pc_ratio", "P/C"],
              ["iv30", "IV30"],
              ["net_gex_millions", "NetGEX"],
              ["short_vol_pct", "Short Vol"],
            ] as const).map(([val, label]) => (
              <button
                key={val}
                type="button"
                onClick={() => toggleTickerSort(val)}
                className={`border px-2 py-0.5 ${
                  tickerSort === val
                    ? "border-amber bg-amber-dim font-semibold text-amber"
                    : "border-transparent text-dim hover:text-secondary"
                }`}
              >
                {label}
                {tickerSort === val ? (tickerDir === "desc" ? " ↓" : " ↑") : ""}
              </button>
            ))}
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left font-mono text-[13px]">
            <thead>
              <tr className="border-b border-border bg-surface-hi/70 text-[11px] uppercase tracking-wider text-dim">
                <th className="px-3.5 py-2.5">Ticker</th>
                <th className="px-3.5 py-2.5">Group</th>
                <th className="px-3.5 py-2.5 text-right">Spot</th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTickerSort("call_premium_usd")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    Call $ <SortIndicator active={tickerSort === "call_premium_usd"} dir={tickerDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTickerSort("put_premium_usd")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    Put $ <SortIndicator active={tickerSort === "put_premium_usd"} dir={tickerDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTickerSort("ticker_pc_ratio")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    P/C <SortIndicator active={tickerSort === "ticker_pc_ratio"} dir={tickerDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTickerSort("dir_net")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    Dir Net <SortIndicator active={tickerSort === "dir_net"} dir={tickerDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5">Structure / Risk</th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTickerSort("iv30")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    IV30 <SortIndicator active={tickerSort === "iv30"} dir={tickerDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTickerSort("net_gex_millions")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    NetGEX <SortIndicator active={tickerSort === "net_gex_millions"} dir={tickerDir} />
                  </button>
                </th>
                <th className="px-3.5 py-2.5 text-right">Walls (P / C)</th>
                <th className="px-3.5 py-2.5 text-right">
                  <button type="button" onClick={() => toggleTickerSort("short_vol_pct")} className="inline-flex items-center justify-end uppercase hover:text-ink">
                    Short Vol % <SortIndicator active={tickerSort === "short_vol_pct"} dir={tickerDir} />
                  </button>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {filteredAndSortedTickers.map((tf) => {
                const sv = tf.short_vol_pct ?? tf.finra_short_pct;
                const digest = digestMap.get(tf.ticker.toUpperCase());
                const earningsDays = tf.earnings_days_until ?? digest?.earnings_days_until;
                const earningsNear = tf.earnings_near ?? digest?.earnings_near;
                const digestStructure = digest?.structure_guess;
                const structureTitle = digest
                  ? [
                      digest.structure_guess,
                      `confidence: ${digest.structure_confidence}`,
                      `hedge risk: ${digest.hedge_risk}`,
                      `prints: ${digest.order_count} (ASK ${digest.ask_order_count})`,
                      ...(digest.structures ?? [])
                        .slice(0, 3)
                        .map((s) => `${s.expiry} ${s.structure_guess} ${fmtUsd(s.total_usd)}`),
                      ...(digest.notes ?? []),
                    ].join(" | ")
                  : "";
                const dirNetTitle = digest
                  ? `Long ${fmtUsd(digest.directional_long_premium_usd)} / Short ${fmtUsd(
                      digest.directional_short_premium_usd
                    )} / Hedge ${fmtUsd(digest.hedge_or_macro_premium_usd)} / Overwrite ${fmtUsd(
                      digest.overwrite_premium_usd
                    )} / Support ${fmtUsd(digest.support_premium_usd)}`
                  : "";
                return (
                  <tr key={tf.ticker} className="hover:bg-surface-hi/55">
                    <td className="px-3.5 py-2.5 font-semibold text-ink">
                      <button type="button" onClick={() => setSearch(tf.ticker)} className="hover:text-amber">
                        {tf.ticker}
                      </button>
                      {earningsNear && earningsDays != null && (
                        <span
                          title={`Earnings ${tf.earnings_date ?? digest?.earnings_date ?? ""} (${earningsDays}d)`}
                          className="ml-1.5 border border-amber/40 bg-amber-dim px-1 py-0.5 text-[9px] font-normal text-amber"
                        >
                          E-{earningsDays}d
                        </span>
                      )}
                    </td>
                    <td className="px-3.5 py-2.5 text-[11px] text-dim">
                      {tf.category === "index_etf" ? "ETF" : "STOCK"}
                    </td>
                    <td className="num px-3.5 py-2.5 text-right text-secondary">
                      {tf.spot_price != null ? `$${tf.spot_price}` : "—"}
                    </td>
                    <td className="num px-3.5 py-2.5 text-right text-up">{fmtUsd(tf.call_premium_usd)}</td>
                    <td className="num px-3.5 py-2.5 text-right text-down">{fmtUsd(tf.put_premium_usd)}</td>
                    <td
                      className={`num px-3.5 py-2.5 text-right font-semibold ${
                        tf.ticker_pc_ratio < 0.7 ? "text-up" : tf.ticker_pc_ratio > 1.0 ? "text-down" : "text-secondary"
                      }`}
                    >
                      {tf.ticker_pc_ratio.toFixed(2)}
                    </td>
                    <td
                      title={dirNetTitle || undefined}
                      className={`num whitespace-nowrap px-3.5 py-2.5 text-right font-semibold ${
                        digest == null
                          ? "text-dim"
                          : digest.net_directional_premium_usd > 0
                          ? "text-up"
                          : digest.net_directional_premium_usd < 0
                          ? "text-down"
                          : "text-secondary"
                      }`}
                    >
                      {digest != null ? fmtUsd(digest.net_directional_premium_usd) : "—"}
                    </td>
                    <td className="px-3.5 py-2.5">
                      {digest && digestStructure ? (
                        <span
                          title={structureTitle}
                          className={`inline-block px-1.5 py-0.5 text-[10px] font-semibold ${
                            digest.hedge_risk === "high"
                              ? "border border-down/40 bg-down-dim text-down"
                              : digest.hedge_risk === "medium"
                              ? "border border-amber/40 bg-amber-dim text-amber"
                              : "border border-border-hi bg-surface-hi text-secondary"
                          }`}
                        >
                          {structureLabel(digestStructure)}
                        </span>
                      ) : (
                        <span className="text-dim">—</span>
                      )}
                    </td>
                    <td className="num whitespace-nowrap px-3.5 py-2.5 text-right text-secondary">
                      {tf.iv30 != null ? `${tf.iv30}%` : "—"}
                      {tf.iv30_change_pct != null ? (
                        <span className={`ml-1.5 text-[11px] ${tf.iv30_change_pct >= 0 ? "text-down" : "text-up"}`}>
                          ({tf.iv30_change_pct > 0 ? "+" : ""}
                          {tf.iv30_change_pct}%)
                        </span>
                      ) : null}
                    </td>
                    <td
                      className={`num px-3.5 py-2.5 text-right ${
                        tf.net_gex_millions == null
                          ? "text-dim"
                          : tf.net_gex_millions >= 0
                          ? "text-up"
                          : "text-down"
                      }`}
                    >
                      {tf.net_gex_millions != null
                        ? `${tf.net_gex_millions >= 0 ? "+" : ""}$${tf.net_gex_millions}M`
                        : "—"}
                    </td>
                    <td className="num whitespace-nowrap px-3.5 py-2.5 text-right text-secondary">
                      {tf.put_wall || tf.call_wall ? `${tf.put_wall ?? "—"} / ${tf.call_wall ?? "—"}` : "—"}
                    </td>
                    <td className="num px-3.5 py-2.5 text-right text-dim">
                      {sv != null ? `${sv}%` : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
