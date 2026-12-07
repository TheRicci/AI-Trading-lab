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
    const dates = await getFlowDates();
    const selectedDate = requestedDate && dates.includes(requestedDate) ? requestedDate : dates[0] ?? null;
    const data = await getFlowSignal(selectedDate ?? undefined);

    return (
      <div className="mx-auto max-w-6xl">
        <FlowBoard initialData={data} dates={dates} selectedDate={selectedDate} />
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
