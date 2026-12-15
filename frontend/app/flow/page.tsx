import { getFlowDates, getFlowSignal } from "@/lib/api";
import { FlowBoard } from "@/components/FlowBoard";

export const dynamic = "force-dynamic";

export default async function FlowPage({
  searchParams,
}: {
  searchParams: Promise<{ date?: string }>;
}) {
  const { date: requestedDate } = await searchParams;
  try {
    const isExplicitDate = Boolean(requestedDate && /^\d{4}-\d{2}-\d{2}$/.test(requestedDate));
    const [rawDates, data] = await Promise.all([
      getFlowDates(true),
      getFlowSignal(isExplicitDate ? requestedDate : undefined, !isExplicitDate),
    ]);
    const selectedDate = (isExplicitDate ? requestedDate : data?.date) ?? rawDates[0] ?? null;
    const dates = data?.date && !rawDates.includes(data.date) ? [data.date, ...rawDates] : rawDates;

    return (
      <div className="w-full">
        <FlowBoard
          key={selectedDate ?? "latest"}
          initialData={data}
          dates={dates}
          selectedDate={selectedDate}
          isExplicitDate={isExplicitDate}
        />
      </div>
    );
  } catch (err) {
    return (
      <div className="card p-8">
        <p className="font-mono text-[11px] text-dim">
          {err instanceof Error ? err.message : "Couldn't load options flow data."}
        </p>
      </div>
    );
  }
}
