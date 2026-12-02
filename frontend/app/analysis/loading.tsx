export default function AnalysisLoading() {
  return (
    <div className="max-w-4xl mx-auto animate-pulse">
      <section className="analysis-hero mb-7">
        <div className="space-y-3 flex-1">
          <div className="h-2.5 w-28 rounded bg-surface-hi" />
          <div className="h-8 w-56 rounded bg-surface-hi" />
          <div className="h-4 w-full max-w-[520px] rounded bg-surface-hi" />
        </div>
        <div className="analysis-date-mark">
          <div className="h-2.5 w-24 rounded bg-surface-hi" />
          <div className="h-4 w-28 rounded bg-surface-hi mt-2" />
        </div>
      </section>

      <div className="report-archive mb-6">
        <div className="h-3 w-16 rounded bg-surface-hi" />
        <div className="flex gap-2">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-7 w-24 rounded bg-surface-hi" />
          ))}
        </div>
      </div>

      <div className="card report-summary mb-6 px-6 py-5 space-y-3">
        <div className="h-2.5 w-32 rounded bg-surface-hi" />
        <div className="h-4 w-full rounded bg-surface-hi" />
        <div className="h-4 w-5/6 rounded bg-surface-hi" />
        <div className="h-2.5 w-28 rounded bg-surface-hi" />
      </div>

      <div className="card p-6 space-y-4">
        <div className="flex items-center justify-between">
          <div className="h-5 w-40 rounded bg-surface-hi" />
          <div className="h-5 w-20 rounded bg-surface-hi" />
        </div>
        <div className="h-4 w-full rounded bg-surface-hi" />
        <div className="h-4 w-11/12 rounded bg-surface-hi" />
        <div className="h-4 w-4/5 rounded bg-surface-hi" />
      </div>
    </div>
  );
}
