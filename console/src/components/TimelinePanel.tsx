import { useCallback, useRef } from "react";
import { Link } from "react-router-dom";

import {
  getRun,
  getTimeline,
  type RunDetail,
  type RunUsage,
  type TimelineEvent,
} from "../api/endpoints";
import { useAuth } from "../auth/AuthContext";
import { formatDuration, formatINR, formatUSD } from "../format";
import { useLoad } from "../useLoad";
import { Card, Chip, LoadError, Notice, type Tone } from "./ui";

const INTERVAL_MS = 2000;

const STATUS_TONES: Record<RunDetail["status"], Tone> = {
  pending: "neutral",
  running: "info",
  awaiting_approval: "warning",
  completed: "good",
  failed: "bad",
};

export function TimelinePanel({ runId, isOwner }: { runId: string; isOwner: boolean }) {
  const known = useRef<TimelineEvent[]>([]);
  const sawEnd = useRef(false);

  const load = useCallback(async () => {
    const run = await getRun(runId);
    const fresh = await getTimeline(runId, known.current.at(-1)?.seq ?? 0);
    known.current = [...known.current, ...fresh];
    return { run, events: known.current };
  }, [runId]);

  const { data, error, reload } = useLoad(load, ({ run }) => {
    // A run's status is stored just before its last events, so look once more after the end.
    if (sawEnd.current) return null;
    sawEnd.current = run.status === "completed" || run.status === "failed";
    return INTERVAL_MS;
  });

  return (
    <Card title="Run">
      {error && <LoadError message={error} retry={reload} />}
      {data && (
        <>
          <StatusBanner run={data.run} isOwner={isOwner} />
          <UsageStrip usage={data.run.usage} />
          {data.run.events_dropped > 0 && (
            <Notice tone="warning">{data.run.events_dropped} events could not be recorded.</Notice>
          )}
          <ol aria-label="Timeline" className="space-y-2">
            {data.events.map((event) => (
              <EventCard key={event.seq} event={event} />
            ))}
          </ol>
        </>
      )}
    </Card>
  );
}

function StatusBanner({ run, isOwner }: { run: RunDetail; isOwner: boolean }) {
  const { isApprover } = useAuth();
  const mayDecide = isApprover && !isOwner;
  return (
    <Notice tone={STATUS_TONES[run.status]}>
      <span className="font-medium">{run.status.replace("_", " ")}</span>
      {run.status === "running" && run.current_node && `: ${run.current_node}`}
      {run.error && `: ${run.error}`}
      {run.status === "awaiting_approval" && mayDecide && run.approval_id && (
        <Link to={`/approvals/${run.approval_id}`} className="ml-3 underline">
          Review and decide
        </Link>
      )}
    </Notice>
  );
}

function cost(usage: RunUsage): string {
  if (usage.estimated_cost_usd === null) return "price not configured";
  const rupees = usage.estimated_cost_inr;
  return formatUSD(usage.estimated_cost_usd) + (rupees === null ? "" : ` (${formatINR(rupees)})`);
}

function UsageStrip({ usage }: { usage: RunUsage }) {
  const figures = {
    "LLM calls": usage.llm_calls,
    Tokens: `${usage.input_tokens} in, ${usage.output_tokens} out`,
    Time: usage.wall_time_s === null ? "not started" : formatDuration(usage.wall_time_s * 1000),
    "Estimated cost": cost(usage),
  };
  return (
    <dl aria-label="Usage" className="flex flex-wrap gap-6 text-sm">
      {Object.entries(figures).map(([name, value]) => (
        <div key={name}>
          <dt className="text-slate-500">{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function EventCard({ event }: { event: TimelineEvent }) {
  const { duration_ms: duration, attempt, tool, ok } = event.payload;
  return (
    <li className="rounded border border-slate-200 p-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-8 text-right text-slate-400">{event.seq}</span>
        {event.node && <Chip tone="info">{event.node}</Chip>}
        <span className="font-medium">{event.event_type}</span>
        {typeof tool === "string" && <span>{tool}</span>}
        {event.event_type === "tool_called" && typeof attempt === "number" && (
          <span>attempt {attempt}</span>
        )}
        {ok === false && <Chip tone="bad">failed</Chip>}
        {typeof duration === "number" && (
          <span className="text-slate-500">{formatDuration(duration)}</span>
        )}
      </div>
      {Object.keys(event.payload).length > 0 && (
        <details className="ml-10">
          <summary className="cursor-pointer text-slate-500">Details</summary>
          <pre className="overflow-x-auto text-xs">{JSON.stringify(event.payload, null, 2)}</pre>
        </details>
      )}
    </li>
  );
}
