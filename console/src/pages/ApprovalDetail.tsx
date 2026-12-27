import { useCallback, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError, errorMessage } from "../api/client";
import {
  decideApproval,
  getApproval,
  type ApprovalDetail as Approval,
  type Decision,
} from "../api/endpoints";
import { DecisionForm } from "../components/DecisionForm";
import { Card, Chip, LoadError, Notice, Table } from "../components/ui";
import { formatINR } from "../format";
import { useLoad } from "../useLoad";

type Payload = Approval["payload"];

export function ApprovalDetail() {
  const { id = "" } = useParams();
  const load = useCallback(() => getApproval(id), [id]);
  const { data, error, reload } = useLoad(load);
  // The status from the api's answer, shown until the next load.
  const [decided, setDecided] = useState<Approval["status"] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  if (error) return <LoadError message={error} retry={reload} />;
  if (!data) return <p>Loading...</p>;

  async function decide(decision: Decision) {
    setProblem(null);
    try {
      setDecided((await decideApproval(id, decision)).approval_status);
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) {
        setProblem("Somebody else has already decided this approval.");
        reload();
      } else {
        setProblem(errorMessage(failure));
      }
    }
  }

  const { payload } = data;
  const status = decided ?? data.status;
  return (
    <>
      <div className="flex items-center gap-3">
        <h1 className="text-xl font-semibold">{data.request_title}</h1>
        <Chip tone={status === "open" ? "warning" : status === "approved" ? "good" : "bad"}>
          {status}
        </Chip>
        <Link to={`/requests/${data.request_id}`} className="text-sm text-blue-700 underline">
          Request and run
        </Link>
      </div>
      <RecommendationCard payload={payload} />
      <BudgetCard payload={payload} />
      <ComparisonCard payload={payload} />
      <PolicyCard payload={payload} />
      <TextList title="Data gaps" items={payload.data_gaps} />
      <TextList title="Warnings" items={payload.warnings} />
      {problem && <Notice tone="bad">{problem}</Notice>}
      {status !== "open" ? (
        <Notice tone="info">
          This approval was {status}.{data.comment && ` Comment: ${data.comment}`}
        </Notice>
      ) : data.can_decide ? (
        <DecisionForm onDecide={decide} />
      ) : (
        <Notice tone="warning">You cannot decide your own request</Notice>
      )}
    </>
  );
}

function RecommendationCard({ payload }: { payload: Payload }) {
  const { recommendation, comparison } = payload;
  const risks = recommendation.risks ?? [];
  const chosen = comparison.rows.find(
    (row) => row.document_id === recommendation.chosen_document_id,
  );
  return (
    <Card title="Recommendation">
      <p>
        <strong>{chosen?.supplier_name ?? `Supplier ${recommendation.chosen_supplier_id}`}</strong>{" "}
        for {formatINR(recommendation.total_inr)}, confidence{" "}
        {Math.round(recommendation.confidence * 100)}%
      </p>
      <h3 className="font-medium">Rationale</h3>
      <p className="whitespace-pre-line text-sm">{recommendation.rationale}</p>
      {risks.length > 0 && (
        <>
          <h3 className="font-medium">Risks</h3>
          <Items items={risks} />
        </>
      )}
    </Card>
  );
}

function BudgetCard({ payload }: { payload: Payload }) {
  const over = payload.over_budget;
  return (
    <Card title="Budget">
      <dl className="flex flex-wrap items-end gap-8">
        <div>
          <dt className="text-sm text-slate-500">Budget</dt>
          <dd>{formatINR(payload.budget_inr)}</dd>
        </div>
        <div>
          <dt className="text-sm text-slate-500">Total</dt>
          <dd>{formatINR(payload.total_inr)}</dd>
        </div>
        <div>
          <dt className="text-sm text-slate-500">Difference</dt>
          <dd className={over ? "font-semibold text-red-700" : undefined}>
            {formatINR(payload.difference_inr)}
          </dd>
        </div>
        {over && <Chip tone="bad">over budget by {payload.over_by_pct}%</Chip>}
      </dl>
    </Card>
  );
}

const COMPARISON_HEAD = [
  "Rank",
  "Supplier",
  "Landed cost",
  "Budget",
  "Delivery",
  "Performance",
  "Warnings",
];

function ComparisonCard({ payload }: { payload: Payload }) {
  return (
    <Card title="Quote comparison">
      <Table head={COMPARISON_HEAD}>
        {payload.comparison.rows.map((row, index) => (
          <tr key={row.document_id}>
            <td>{index + 1}</td>
            <td>{row.supplier_name}</td>
            <td>{formatINR(row.landed_total_inr)}</td>
            <td>
              <Chip tone={row.within_budget ? "good" : "bad"}>
                {row.within_budget ? "within budget" : "over budget"}
              </Chip>
            </td>
            <td>{row.delivery_days === null ? "unknown" : `${row.delivery_days} days`}</td>
            <td>{row.performance_score.toFixed(2)}</td>
            <td>{row.warnings?.join(", ")}</td>
          </tr>
        ))}
      </Table>
    </Card>
  );
}

function PolicyCard({ payload }: { payload: Payload }) {
  const findings = payload.policy.findings ?? [];
  return (
    <Card title="Policy findings">
      {findings.length === 0 && <p className="text-sm">No findings.</p>}
      <ul className="space-y-2 text-sm">
        {findings.map((finding) => (
          <li key={`${finding.code}:${finding.citation_id}`}>
            <Chip tone="warning">{finding.code}</Chip> {finding.text}{" "}
            <cite className="text-slate-500">[{finding.citation_id}]</cite>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function TextList({ title, items = [] }: { title: string; items?: string[] }) {
  if (items.length === 0) return null;
  return (
    <section aria-label={title} className="rounded border border-amber-300 bg-amber-50 p-4">
      <h2 className="font-semibold">{title}</h2>
      <Items items={items} />
    </section>
  );
}

function Items({ items }: { items: string[] }) {
  return (
    <ul className="list-disc pl-5 text-sm">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}
