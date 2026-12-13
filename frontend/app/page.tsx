"use client";

import { StatusDot } from "@/components/StatusDot";
import { Leaderboard } from "@/components/Leaderboard";
import { PortfolioChart } from "@/components/PortfolioChart";
import { LiveFeed } from "@/components/LiveFeed";
import { useTradingFloor } from "@/components/TradingFloorProvider";
import { TradingFloorSkeleton } from "@/components/TradingFloorSkeleton";
import { botDisplayName } from "@/lib/types";

export default function TradingFloorPage() {
  const {
    bots,
    trades,
    history,
    freshIds,
    loadError,
    hasLoaded,
    status,
    feedPage,
    setFeedPage,
    retry,
  } = useTradingFloor();

  if (!hasLoaded && !loadError) {
    return <TradingFloorSkeleton status={status} />;
  }

  if (loadError && !bots.length) {
    return (
      <div className="card p-8 text-center space-y-4">
        <p className="font-mono text-[11px] text-dim">
          Can&rsquo;t reach the API. Set <code className="text-amber">NEXT_PUBLIC_API_BASE</code> or{" "}
          <code className="text-amber">NEXT_PUBLIC_MOCK=true</code>.
        </p>
        <button
          type="button"
          onClick={retry}
          className="font-mono text-[11px] uppercase tracking-wider px-3 py-1.5 rounded border border-border hover:border-amber text-ink transition-colors"
        >
          Retry
        </button>
      </div>
    );
  }

  // Derived stats
  const totalCapital = bots.reduce((s, b) => s + (b.totalValue ?? b.cash), 0);
  const leader       = [...bots].sort((a, b) => (b.totalValue ?? b.cash) - (a.totalValue ?? a.cash))[0];
  const leaderPnl    = leader ? ((leader.totalValue ?? leader.cash) - (leader.startingCash ?? 100_000)) / (leader.startingCash ?? 100_000) * 100 : 0;

  return (
    <div>
      {/* ── Data ribbon ───────────────────────────────────────────────────── */}
      <div className="card mb-8 overflow-hidden">
        <div className="data-ribbon">
          <div className="ribbon-item">
            <span className="ribbon-label">‎ Total capital</span>
            <span className="ribbon-value num">
              ${totalCapital.toLocaleString("en-US", { maximumFractionDigits: 0 })}
            </span>
          </div>
          <div className="ribbon-item">
            <span className="ribbon-label">Decisions</span>
            <span className="ribbon-value num">{trades.length}</span>
          </div>
          {leader && (
            <div className="ribbon-item">
              <span className="ribbon-label">Leader</span>
              <span className="ribbon-value num">{botDisplayName(leader.botName)}</span>
              <span className={`num text-[11px] ml-1 ${leaderPnl >= 0 ? "text-up" : "text-down"}`}>
                {leaderPnl >= 0 ? "▲" : "▼"}&nbsp;{Math.abs(leaderPnl).toFixed(2)}%
              </span>
            </div>
          )}
          <div className="ribbon-item">
            <span className="ribbon-label">Feed</span>
            <StatusDot status={status} />
          </div>
        </div>
      </div>

      {/* ── Main grid ─────────────────────────────────────────────────────── */}
      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[360px_1fr] lg:items-stretch">

        {/* Left — Leaderboard */}
        <section>
          <div className="section-head mb-4">
            <span className="overline">Leaderboard</span>
          </div>
          <Leaderboard bots={bots} />
        </section>

        {/* Right — Chart + Feed (pinned to Leaderboard height on lg+) */}
        <div className="lg:relative min-h-0">
          <section className="flex flex-col gap-8 min-h-0 lg:absolute lg:inset-0">
            <div className="flex-shrink-0">
              <div className="section-head mb-4">
                <span className="overline">Portfolio Performance</span>
              </div>
              <PortfolioChart history={history} bots={bots} />
            </div>

            <div className="flex flex-col flex-1 min-h-0">
              <div className="flex items-center justify-between mb-4 flex-shrink-0">
                <div className="section-head mb-0">
                  <span className="overline">Live Reasoning Feed</span>
                </div>
                <span className="num text-[12px] text-dim">{trades.length} decisions</span>
              </div>
              <LiveFeed trades={trades} freshIds={freshIds} page={feedPage} onPageChange={setFeedPage} />
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
