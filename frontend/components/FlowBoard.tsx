"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { getFlowSignal } from "@/lib/api";
import type { FlowSignalDocument, FlowSpikeItem, FlowTickerSummary } from "@/lib/types";

interface FlowBoardProps {
  initialData: FlowSignalDocument | null;
  dates: string[];
  selectedDate: string | null;
}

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

export function FlowBoard({ initialData, dates, selectedDate }: FlowBoardProps) {
  const router = useRouter();
  const [data, setData] = useState<FlowSignalDocument | null>(initialData);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const [category, setCategory] = useState<"all" | "single_stock" | "index_etf">("all");
  const [optFilter, setOptFilter] = useState<"all" | "call" | "put" | "ASK" | "BID">("all");
  const [dteMode, setDteMode] = useState<"swing" | "all" | "near">("swing");
  const [minPremium, setMinPremium] = useState<number>(0);
  const [sortBy, setSortBy] = useState<"size" | "time">("size");
  const [singleLegOnly, setSingleLegOnly] = useState(true);

  async function handleRefresh() {
    setRefreshing(true);
    setErrorMsg(null);
    try {
      const fresh = await getFlowSignal(selectedDate ?? undefined, true);
      if (fresh) setData(fresh);
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : "Failed to refresh flow data");
    } finally {
      setRefreshing(false);
    }
  }

  // Build flat tape rows: prefer Alpaca chronological flow_feed; fall back to ticker_flow spikes
  const rawFeedRows: FlowSpikeItem[] = useMemo(() => {
    if (!data) return [];
    if (data.flow_feed && data.flow_feed.length > 0) {
      return data.flow_feed;
    }
    const fallback: FlowSpikeItem[] = [];
    for (const tf of data.ticker_flow ?? []) {
      for (const vs of tf.volume_spikes ?? []) {
        fallback.push({
          ...vs,
          ticker: vs.ticker ?? tf.ticker,
          category: vs.category ?? tf.category,
          stock_price: vs.stock_price ?? (tf.spot_price ?? undefined),
          iv30: vs.iv30 ?? tf.iv30,
          net_gex_millions: vs.net_gex_millions ?? tf.net_gex_millions,
        });
      }
    }
    return fallback;
  }, [data]);

  const filteredRows = useMemo(() => {
    const q = search.trim().toUpperCase();
    const rows = rawFeedRows.filter((row) => {
      const tk = (row.ticker ?? "").toUpperCase();
      if (q && !tk.includes(q)) return false;
      if (category !== "all" && row.category !== category) return false;
      if (optFilter === "call" && row.type?.toLowerCase() !== "call") return false;
      if (optFilter === "put" && row.type?.toLowerCase() !== "put") return false;
      if (optFilter === "ASK" && row.side !== "ASK") return false;
      if (optFilter === "BID" && row.side !== "BID") return false;
      if (dteMode === "swing" && row.near_expiry) return false;
      if (dteMode === "near" && !row.near_expiry) return false;
      const tradeUsd = row.trade_usd ?? row.largest_trade_usd ?? row.time_value_usd ?? row.notional_usd ?? 0;
      if (minPremium > 0 && tradeUsd < minPremium) return false;
      const isMulti = row.exec_type === "MULTI-LEG" || row.multi_leg === "MULTI-LEG" || row.multi_leg === "SPREAD?";
      if (singleLegOnly && isMulti) return false;
      return true;
    });
    return [...rows].sort((a, b) => {
      const usdA = a.trade_usd ?? a.largest_trade_usd ?? 0;
      const usdB = b.trade_usd ?? b.largest_trade_usd ?? 0;
      const tA = a.time_ny ?? a.largest_trade_time_ny ?? "";
      const tB = b.time_ny ?? b.largest_trade_time_ny ?? "";
      if (sortBy === "size") return usdB - usdA || tB.localeCompare(tA);
      return tB.localeCompare(tA) || usdB - usdA;
    });
  }, [rawFeedRows, search, category, optFilter, dteMode, minPremium, singleLegOnly, sortBy]);

  const filteredTickers: FlowTickerSummary[] = useMemo(() => {
    const q = search.trim().toUpperCase();
    return (data?.ticker_flow ?? []).filter((t) => {
      if (q && !t.ticker.toUpperCase().includes(q)) return false;
      if (category !== "all" && t.category !== category) return false;
      return true;
    });
  }, [data, search, category]);

  if (!data || data.notFound) {
    return (
      <div className="card p-8 text-center">
        <div className="overline mb-2">Options Flow</div>
        <p className="font-mono text-[12px] text-secondary">
          No options flow snapshot available yet. Run <code className="text-amber">flow-scraper</code> or wait for the next 15-minute market scan.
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
      {/* ── Top Header & Controls ─────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <div>
          <div className="overline mb-1">Options Flow Tape · Institutional Sweeps &amp; Structure</div>
          <div className="flex flex-wrap items-baseline gap-3">
            <h1 className="font-mono text-[18px] font-semibold tracking-tight text-ink">
              Unusual Options Activity
            </h1>
            <span className="font-mono text-[11px] text-dim">
              Session <span className="text-secondary">{data.date}</span>
              {data.data_as_of_ny ? <> · As of <span className="text-amber">{data.data_as_of_ny}</span></> : null}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {dates.length > 0 && (
            <select
              aria-label="Flow session date"
              value={selectedDate ?? data.date}
              onChange={(e) => router.push(`/flow?date=${encodeURIComponent(e.target.value)}`)}
              className="rounded border border-border bg-surface px-2.5 py-1.5 font-mono text-[11px] text-secondary outline-none focus:border-amber"
            >
              {dates.map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
            </select>
          )}
          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing}
            className="rounded border border-border bg-surface-hi px-3 py-1.5 font-mono text-[11px] uppercase tracking-wider text-amber transition-colors hover:border-amber disabled:opacity-50"
          >
            {refreshing ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="card border-down/40 bg-down-dim px-4 py-2.5 font-mono text-[11px] text-down">
          {errorMsg}
        </div>
      )}

      {/* ── Market Sentiment Strip ────────────────────────────────────────── */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        {/* Single-Stock Flow */}
        <div className="card p-4">
          <div className="flex items-center justify-between">
            <span className="overline">Single-Stock Flow</span>
            <span className={`font-mono text-[10px] font-semibold ${directionColor(single?.overall_direction)}`}>
              {directionLabel(single?.overall_direction)}
            </span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="num text-[22px] font-semibold text-ink">
              {single?.put_call_ratio != null ? single.put_call_ratio.toFixed(2) : "—"}
            </span>
            <span className="font-mono text-[10px] text-dim">P/C Ratio</span>
          </div>
          <div className="mt-2 flex items-center justify-between font-mono text-[11px]">
            <span className="text-up">Calls {fmtUsd(single?.total_call_premium_usd)}</span>
            <span className="text-down">Puts {fmtUsd(single?.total_put_premium_usd)}</span>
          </div>
        </div>

        {/* Index / Macro ETF Flow */}
        <div className="card p-4">
          <div className="flex items-center justify-between">
            <span className="overline">Index / ETF Flow (incl. hedges)</span>
            <span className={`font-mono text-[10px] font-semibold ${directionColor(idx?.overall_direction)}`}>
              {directionLabel(idx?.overall_direction)}
            </span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="num text-[22px] font-semibold text-ink">
              {idx?.put_call_ratio != null ? idx.put_call_ratio.toFixed(2) : "—"}
            </span>
            <span className="font-mono text-[10px] text-dim">P/C Ratio</span>
          </div>
          <div className="mt-2 flex items-center justify-between font-mono text-[11px]">
            <span className="text-up">Calls {fmtUsd(idx?.total_call_premium_usd)}</span>
            <span className="text-down">Puts {fmtUsd(idx?.total_put_premium_usd)}</span>
          </div>
        </div>

        {/* CBOE Official Market Ratios */}
        <div className="card p-4">
          <div className="flex items-center justify-between">
            <span className="overline">Market Put/Call Ratios</span>
            <span className="font-mono text-[10px] text-dim">
              {ratiosUpdated ? ratiosUpdated.slice(11, 16) + "Z" : ""}
            </span>
          </div>
          <div className="mt-2.5 grid grid-cols-2 gap-x-4 gap-y-1.5 font-mono text-[11px]">
            <div className="flex justify-between">
              <span className="text-dim">EQUITY</span>
              <span className="num text-ink">{cboe["EQUITY PUT/CALL RATIO"] ?? "—"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-dim">INDEX</span>
              <span className="num text-ink">{cboe["INDEX PUT/CALL RATIO"] ?? "—"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-dim">TOTAL</span>
              <span className="num text-ink">{cboe["TOTAL PUT/CALL RATIO"] ?? "—"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-dim">VIX</span>
              <span className="num text-ink">{cboe["VIX PUT/CALL RATIO"] ?? "—"}</span>
            </div>
          </div>
        </div>
      </div>

      {/* ── Quick Ticker Chips ────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={() => setSearch("")}
          className={`rounded border px-2 py-1 font-mono text-[10px] transition-colors ${
            search === ""
              ? "border-amber bg-amber-dim text-amber"
              : "border-border bg-surface text-dim hover:text-secondary"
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
              className={`rounded border px-2 py-1 font-mono text-[10px] transition-colors ${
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

      {/* ── Filter Bar ────────────────────────────────────────────────────── */}
      <div className="card flex flex-wrap items-center gap-2.5 p-3">
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Ticker (e.g. NVDA)"
          className="w-32 rounded border border-border bg-bg px-2.5 py-1 font-mono text-[11px] uppercase text-ink placeholder:text-dim outline-none focus:border-amber"
        />

        <div className="flex rounded border border-border bg-bg p-0.5 font-mono text-[10px]">
          {([
            ["all", "All"],
            ["single_stock", "Stocks"],
            ["index_etf", "ETFs"],
          ] as const).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setCategory(val)}
              className={`rounded px-2 py-1 ${category === val ? "bg-surface-hi text-amber" : "text-dim hover:text-secondary"}`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex rounded border border-border bg-bg p-0.5 font-mono text-[10px]">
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
              className={`rounded px-2 py-1 ${optFilter === val ? "bg-surface-hi text-amber" : "text-dim hover:text-secondary"}`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex rounded border border-border bg-bg p-0.5 font-mono text-[10px]">
          {([
            ["swing", "Swing >2d"],
            ["near", "Near <=2d"],
            ["all", "All DTE"],
          ] as const).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setDteMode(val)}
              className={`rounded px-2 py-1 ${dteMode === val ? "bg-surface-hi text-amber" : "text-dim hover:text-secondary"}`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex rounded border border-border bg-bg p-0.5 font-mono text-[10px]">
          {([
            ["size", "Biggest $"],
            ["time", "Latest NY"],
          ] as const).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setSortBy(val)}
              className={`rounded px-2 py-1 ${sortBy === val ? "bg-surface-hi text-amber" : "text-dim hover:text-secondary"}`}
            >
              {label}
            </button>
          ))}
        </div>

        <select
          aria-label="Minimum whale print"
          value={minPremium}
          onChange={(e) => setMinPremium(Number(e.target.value))}
          className="rounded border border-border bg-bg px-2 py-1 font-mono text-[10px] text-secondary outline-none focus:border-amber"
        >
          <option value={0}>Print $: All</option>
          <option value={100000}>Print ≥ $100k</option>
          <option value={250000}>Print ≥ $250k</option>
          <option value={500000}>Print ≥ $500k</option>
          <option value={1000000}>Print ≥ $1M</option>
        </select>

        <label className="ml-auto flex cursor-pointer items-center gap-1.5 font-mono text-[10px] text-secondary">
          <input
            type="checkbox"
            checked={singleLegOnly}
            onChange={(e) => setSingleLegOnly(e.target.checked)}
            className="accent-amber"
          />
          Single-Leg Only
        </label>
      </div>

      {/* ── Main Chronological Whale Prints Tape ──────────────────────────── */}
      <div className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
          <span className="overline">Whale Prints Tape ({filteredRows.length} shown)</span>
          <span className="font-mono text-[10px] text-dim">
            15m+ delayed · Individual whale sweeps &amp; blocks (NY time)
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left font-mono text-[11px]">
            <thead>
              <tr className="border-b border-border bg-surface-hi/60 text-[10px] uppercase tracking-wider text-dim">
                <th className="px-3 py-2">Time NY</th>
                <th className="px-3 py-2">Ticker</th>
                <th className="px-3 py-2">C/P</th>
                <th className="px-3 py-2 text-right">Strike</th>
                <th className="px-3 py-2">Expiry (DTE)</th>
                <th className="px-3 py-2 text-right">Spot / ITM%</th>
                <th className="px-3 py-2">Exec</th>
                <th className="px-3 py-2">Lean</th>
                <th className="px-3 py-2 text-right">Trade $ (Qty)</th>
                <th className="px-3 py-2 text-right">Day Vol / OI</th>
                <th className="px-3 py-2 text-right">IV30 / GEX</th>
                <th className="px-3 py-2">Intent / Flags</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {filteredRows.length === 0 ? (
                <tr>
                  <td colSpan={12} className="px-4 py-8 text-center text-dim">
                    No whale prints match your active filters.
                  </td>
                </tr>
              ) : (
                filteredRows.map((row, i) => {
                  const isCall = row.type?.toLowerCase() === "call";
                  const timeNy = row.time_ny ?? row.largest_trade_time_ny;
                  const tradeUsd = row.trade_usd ?? row.largest_trade_usd ?? 0;
                  const tradeCts = row.trade_contracts ?? row.largest_trade_contracts ?? 0;
                  const tradePx = row.trade_price ?? row.largest_trade_price;
                  const execType = row.exec_type ?? (row.multi_leg ? "MULTI-LEG" : "BLOCK");
                  return (
                    <tr
                      key={`${row.print_id ?? row.contract ?? row.ticker}-${timeNy ?? i}`}
                      className="transition-colors hover:bg-surface-hi/50"
                    >
                      <td className="num whitespace-nowrap px-3 py-2 text-dim">
                        {timeNy && timeNy !== "-" ? timeNy : "—"}
                      </td>
                      <td className="px-3 py-2 font-semibold text-ink">
                        <button
                          type="button"
                          onClick={() => setSearch(row.ticker ?? "")}
                          className="hover:text-amber"
                        >
                          {row.ticker ?? "?"}
                        </button>
                      </td>
                      <td className="px-3 py-2">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            isCall ? "bg-up-dim text-up" : "bg-down-dim text-down"
                          }`}
                        >
                          {isCall ? "CALL" : "PUT"}
                        </span>
                      </td>
                      <td className="num px-3 py-2 text-right text-ink">${row.strike}</td>
                      <td className="num whitespace-nowrap px-3 py-2 text-secondary">
                        {row.expiry}{" "}
                        <span className="text-dim">({row.dte ?? "?"}d)</span>
                      </td>
                      <td className="num whitespace-nowrap px-3 py-2 text-right text-secondary">
                        {row.stock_price != null ? `$${row.stock_price}` : "—"}
                        {row.itm_pct != null ? (
                          <span className="ml-1 text-[10px] text-dim">({row.itm_pct}%)</span>
                        ) : null}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            execType === "SWEEP"
                              ? "border border-amber/40 bg-amber-dim text-amber"
                              : execType === "MULTI-LEG"
                              ? "bg-surface-hi text-dim"
                              : "bg-surface-hi text-secondary"
                          }`}
                        >
                          {execType}
                        </span>
                      </td>
                      <td className="px-3 py-2">
                        {row.side ? (
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] ${
                              row.side === "ASK"
                                ? "bg-up-dim text-up"
                                : row.side === "BID"
                                ? "bg-down-dim text-down"
                                : "bg-surface-hi text-secondary"
                            }`}
                          >
                            {row.side}
                          </span>
                        ) : (
                          <span className="text-dim">—</span>
                        )}
                      </td>
                      <td className="num whitespace-nowrap px-3 py-2 text-right text-ink">
                        {tradeUsd > 0 ? (
                          <>
                            <span className="font-semibold text-amber">{fmtUsd(tradeUsd)}</span>
                            <span className="ml-1 text-[10px] text-dim">
                              ({tradeCts.toLocaleString()}
                              {tradePx != null ? ` @ $${tradePx}` : ""})
                            </span>
                          </>
                        ) : (
                          <span className="text-dim">—</span>
                        )}
                      </td>
                      <td className="num whitespace-nowrap px-3 py-2 text-right text-secondary">
                        {row.volume.toLocaleString()} / {row.open_interest.toLocaleString()}{" "}
                        <span className="text-amber">({row.vol_oi_ratio}x)</span>
                        {row.pct_of_day_vol != null ? (
                          <span className="ml-1 text-[10px] text-dim">
                            [{row.pct_of_day_vol}%]
                          </span>
                        ) : null}
                      </td>
                      <td className="num whitespace-nowrap px-3 py-2 text-right text-dim">
                        {row.iv30 != null ? `${row.iv30}%` : "—"}
                        {row.net_gex_millions != null ? (
                          <span className="ml-1">
                            / {row.net_gex_millions >= 0 ? "+" : ""}${row.net_gex_millions}M
                          </span>
                        ) : null}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2">
                        <div className="flex flex-wrap gap-1">
                          {row.ai_intent && (
                            <span
                              title={row.ai_note ?? ""}
                              className={`rounded px-1.5 py-0.5 text-[9px] font-semibold ${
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
                            <span className="rounded border border-amber/40 bg-amber-dim px-1.5 py-0.5 text-[9px] text-amber">
                              {row.multi_leg}
                            </span>
                          )}
                          {row.near_expiry && (
                            <span className="rounded border border-border-hi bg-surface-hi px-1.5 py-0.5 text-[9px] text-secondary">
                              NEAR≤2d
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

      {/* ── Per-Ticker Structure Table (CBOE + FINRA) ─────────────────────── */}
      <div className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
          <span className="overline">Ticker Structure &amp; Positioning</span>
          <span className="font-mono text-[10px] text-dim">{filteredTickers.length} tickers</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left font-mono text-[11px]">
            <thead>
              <tr className="border-b border-border bg-surface-hi/60 text-[10px] uppercase tracking-wider text-dim">
                <th className="px-3 py-2">Ticker</th>
                <th className="px-3 py-2">Group</th>
                <th className="px-3 py-2 text-right">Spot</th>
                <th className="px-3 py-2 text-right">Call $</th>
                <th className="px-3 py-2 text-right">Put $</th>
                <th className="px-3 py-2 text-right">P/C</th>
                <th className="px-3 py-2 text-right">IV30</th>
                <th className="px-3 py-2 text-right">NetGEX</th>
                <th className="px-3 py-2 text-right">Walls (P / C)</th>
                <th className="px-3 py-2 text-right">Short Vol %</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {filteredTickers.map((tf) => (
                <tr key={tf.ticker} className="hover:bg-surface-hi/50">
                  <td className="px-3 py-2 font-semibold text-ink">
                    <button type="button" onClick={() => setSearch(tf.ticker)} className="hover:text-amber">
                      {tf.ticker}
                    </button>
                  </td>
                  <td className="px-3 py-2 text-[10px] text-dim">
                    {tf.category === "index_etf" ? "ETF" : "STOCK"}
                  </td>
                  <td className="num px-3 py-2 text-right text-secondary">
                    {tf.spot_price != null ? `$${tf.spot_price}` : "—"}
                  </td>
                  <td className="num px-3 py-2 text-right text-up">{fmtUsd(tf.call_premium_usd)}</td>
                  <td className="num px-3 py-2 text-right text-down">{fmtUsd(tf.put_premium_usd)}</td>
                  <td
                    className={`num px-3 py-2 text-right font-semibold ${
                      tf.ticker_pc_ratio < 0.7 ? "text-up" : tf.ticker_pc_ratio > 1.0 ? "text-down" : "text-secondary"
                    }`}
                  >
                    {tf.ticker_pc_ratio.toFixed(2)}
                  </td>
                  <td className="num whitespace-nowrap px-3 py-2 text-right text-secondary">
                    {tf.iv30 != null ? `${tf.iv30}%` : "—"}
                    {tf.iv30_change_pct != null ? (
                      <span className={`ml-1 text-[10px] ${tf.iv30_change_pct >= 0 ? "text-amber" : "text-up"}`}>
                        ({tf.iv30_change_pct >= 0 ? "+" : ""}{tf.iv30_change_pct.toFixed(1)}%)
                      </span>
                    ) : null}
                  </td>
                  <td
                    className={`num px-3 py-2 text-right ${
                      (tf.net_gex_millions ?? 0) >= 0 ? "text-up" : "text-down"
                    }`}
                  >
                    {tf.net_gex_millions != null
                      ? `${tf.net_gex_millions >= 0 ? "+" : ""}$${tf.net_gex_millions}M`
                      : "—"}
                  </td>
                  <td className="num px-3 py-2 text-right text-dim">
                    {tf.put_wall ?? "—"} / {tf.call_wall ?? "—"}
                  </td>
                  <td className="num px-3 py-2 text-right text-secondary">
                    {(tf.short_vol_pct ?? tf.finra_short_pct) != null ? `${tf.short_vol_pct ?? tf.finra_short_pct}%` : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
