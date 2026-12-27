import { useCallback } from "react";
import { useParams } from "react-router-dom";

import { getRequest, listRuns } from "../api/endpoints";
import { useAuth } from "../auth/AuthContext";
import { QuotationsPanel } from "../components/QuotationsPanel";
import { TimelinePanel } from "../components/TimelinePanel";
import { Card, Chip, LoadError } from "../components/ui";
import { formatINR } from "../format";
import { useLoad } from "../useLoad";

export function RequestDetail() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const load = useCallback(async () => {
    const [request, runs] = await Promise.all([getRequest(id), listRuns(id)]);
    return { request, runs };
  }, [id]);
  const { data, error, reload } = useLoad(load);
  if (error) return <LoadError message={error} retry={reload} />;
  if (!data) return <p>Loading...</p>;

  const { request, runs } = data;
  const isOwner = request.requester_id === user?.user_id;
  const facts = {
    Category: request.category,
    Product: request.sku,
    Quantity: request.quantity,
    Budget: formatINR(request.budget_inr),
    "Needed by": request.needed_by,
  };
  return (
    <>
      <div className="flex items-center gap-3">
        <h1 className="text-xl font-semibold">{request.title}</h1>
        <Chip tone={request.status === "draft" ? "neutral" : "info"}>{request.status}</Chip>
      </div>
      <Card title="Request">
        {request.description && <p>{request.description}</p>}
        <dl className="grid grid-cols-2 gap-3 text-sm md:grid-cols-5">
          {Object.entries(facts).map(([name, value]) => (
            <div key={name}>
              <dt className="text-slate-500">{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </Card>
      <QuotationsPanel
        request={request}
        editable={isOwner && request.status === "draft"}
        onSubmitted={reload}
      />
      {runs.map((run) => (
        <TimelinePanel key={run.id} runId={run.id} isOwner={isOwner} />
      ))}
    </>
  );
}
