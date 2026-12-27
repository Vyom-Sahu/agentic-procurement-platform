import { Link } from "react-router-dom";

import { listOpenApprovals } from "../api/endpoints";
import { Chip, LoadError, Table } from "../components/ui";
import { formatAge, formatINR } from "../format";
import { useLoad } from "../useLoad";

export function ApprovalsQueue() {
  const { data, error, reload } = useLoad(listOpenApprovals);
  return (
    <>
      <h1 className="text-xl font-semibold">Approvals</h1>
      {error && <LoadError message={error} retry={reload} />}
      {data?.length === 0 && <p>Nothing is waiting for your decision.</p>}
      {data && data.length > 0 && (
        <Table head={["Request", "Total", "Budget", "Age"]}>
          {data.map((approval) => (
            <tr key={approval.id}>
              <td>
                <Link to={`/approvals/${approval.id}`} className="text-blue-700 underline">
                  {approval.request_title}
                </Link>
              </td>
              <td>
                {formatINR(approval.total_inr)}{" "}
                {approval.over_budget && <Chip tone="bad">over budget</Chip>}
              </td>
              <td>{formatINR(approval.budget_inr)}</td>
              <td>{formatAge(approval.requested_at)}</td>
            </tr>
          ))}
        </Table>
      )}
    </>
  );
}
