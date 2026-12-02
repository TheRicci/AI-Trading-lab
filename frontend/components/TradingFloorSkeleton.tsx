import { StatusDot } from "@/components/StatusDot";
import type { WsStatus } from "@/lib/useWebPubSub";

function SkeletonBar({ className = "" }: { className?: string }) {
  return <div className={`rounded bg-surface-hi animate-pulse ${className}`} />;
}

export function TradingFloorSkeleton({ status }: { status: WsStatus }) {
  return (
    <div>
      {/* ── Data ribbon skeleton ────────────────────────────────────────── */}
      <div className="card mb-8 overflow-hidden">
        <div className="data-ribbon">
          <div className="ribbon-item">
            <span className="ribbon-label">Total capital</span>
            <SkeletonBar className="h-3.5 w-20" />
          </div>
          <div className="ribbon-item">
            <span className="ribbon-label">Decisions</span>
            <SkeletonBar className="h-3.5 w-10" />
          </div>
          <div className="ribbon-item">
            <span className="ribbon-label">Leader</span>
            <SkeletonBar className="h-3.5 w-28" />
          </div>
          <div className="ribbon-item">
            <span className="ribbon-label">Feed</span>
            <StatusDot status={status} />
          </div>
          <div className="ribbon-item ml-auto">
            <span className="inline-flex items-center gap-2 font-mono text-[10px] tracking-[0.08em] uppercase text-amber">
              <span className="h-1.5 w-1.5 rounded-full bg-amber animate-ping" />
              Loading floor data…
            </span>
          </div>
        </div>
      </div>

      {/* ── Main grid skeleton ──────────────────────────────────────────── */}
      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[360px_1fr] lg:items-stretch">
        {/* Left — Leaderboard cards */}
        <section>
          <div className="section-head mb-4">
            <span className="overline">Leaderboard</span>
          </div>
          <div className="space-y-2">
            {[0, 1, 2, 3, 4].map((i) => (
              <div
                key={i}
                className="card bot-card p-4 pl-5 animate-pulse"
                style={{ borderLeftColor: "#2e2e3a" }}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="space-y-2 flex-1">
                    <div className="flex items-center gap-2">
                      <SkeletonBar className="h-3.5 w-28" />
                      <SkeletonBar className="h-3.5 w-10" />
                    </div>
                    <SkeletonBar className="h-2.5 w-36" />
                  </div>
                  <SkeletonBar className="h-5 w-7" />
                </div>

                <SkeletonBar className="h-6 w-32 mt-4" />

                <div className="mt-3 space-y-2">
                  <div className="flex items-center gap-3">
                    <SkeletonBar className="h-2.5 w-14" />
                    <SkeletonBar className="h-2.5 w-16" />
                    <SkeletonBar className="h-2.5 w-12" />
                  </div>
                  <div className="flex items-center gap-3">
                    <SkeletonBar className="h-2.5 w-14" />
                    <SkeletonBar className="h-2.5 w-16" />
                    <SkeletonBar className="h-2.5 w-12" />
                  </div>
                </div>

                <div className="mt-3 rounded bg-surface-hi/60 px-3 py-3 space-y-2">
                  <div className="flex justify-between">
                    <SkeletonBar className="h-3 w-24" />
                    <SkeletonBar className="h-3 w-20" />
                  </div>
                  <div className="flex justify-between">
                    <SkeletonBar className="h-2.5 w-28" />
                    <SkeletonBar className="h-2.5 w-12" />
                  </div>
                </div>

                <div className="mt-3 pt-2 border-t border-border grid grid-cols-3 gap-2">
                  <SkeletonBar className="h-6 w-full" />
                  <SkeletonBar className="h-6 w-full" />
                  <SkeletonBar className="h-6 w-full" />
                </div>

                <SkeletonBar className="h-[3px] w-full mt-3 rounded-full" />
              </div>
            ))}
          </div>
        </section>

        {/* Right — Chart + Feed */}
        <section className="flex flex-col gap-8 min-h-0">
          <div>
            <div className="section-head mb-4">
              <span className="overline">Portfolio Performance</span>
            </div>
            <div className="card chart-shell p-5">
              <div className="mb-4 flex items-center justify-between">
                <SkeletonBar className="h-3 w-48" />
                <span className="font-mono text-[10px] text-dim uppercase tracking-widest">
                  Fetching snapshots…
                </span>
              </div>
              <div className="mb-4 flex flex-wrap gap-3">
                {[0, 1, 2, 3, 4, 5, 6].map((i) => (
                  <SkeletonBar key={i} className="h-3 w-20" />
                ))}
              </div>
              <div className="h-[282px] w-full rounded border border-border/60 bg-bg/40 flex flex-col justify-between p-4 animate-pulse">
                <div className="h-px w-full bg-border/40" />
                <div className="h-px w-full bg-border/40" />
                <div className="flex items-center justify-center">
                  <span className="font-mono text-[11px] text-dim tracking-wider uppercase">
                    Loading portfolio history…
                  </span>
                </div>
                <div className="h-px w-full bg-border/40" />
                <div className="h-px w-full bg-border/40" />
              </div>
            </div>
          </div>

          <div className="flex flex-col flex-1 min-h-0">
            <div className="flex items-center justify-between mb-4 flex-shrink-0">
              <div className="section-head mb-0">
                <span className="overline">Live Reasoning Feed</span>
              </div>
              <SkeletonBar className="h-3 w-20" />
            </div>
            <div className="card flex-1 divide-y divide-border overflow-hidden">
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <div key={i} className="px-4 py-3.5 border-l-2 border-l-border animate-pulse">
                  <div className="flex items-center gap-2.5">
                    <SkeletonBar className="h-2.5 w-6" />
                    <SkeletonBar className="h-3 w-24" />
                    <SkeletonBar className="h-3 w-16" />
                    <SkeletonBar className="h-3 w-12" />
                    <SkeletonBar className="h-2.5 w-16" />
                  </div>
                  <div className="mt-2 pl-[28px] space-y-1.5">
                    <SkeletonBar className="h-2.5 w-full" />
                    <SkeletonBar className="h-2.5 w-3/4" />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
