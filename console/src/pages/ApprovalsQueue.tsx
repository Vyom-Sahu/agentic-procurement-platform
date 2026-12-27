import { listOpenApprovals } from "../api/endpoints";
import { LoadError, Table } from "../components/ui";
import { formatDateTime, formatINR } from "../format";
import { useLoad } from "../useLoad";

export function ApprovalsQueue() {
  const { data, error, reload } = useLoad(listOpenApprovals);
  return (
    <>
      <h1 className="text-xl font-semibold">Approvals</h1>
      {error && <LoadError message={error} retry={reload} />}
      {data?.length === 0 && <p>Nothing is waiting for your decision.</p>}
      {data && data.length > 0 && (
        <Table head={["Request", "Total", "Budget", "Requested"]}>
          {data.map((approval) => (
            <tr key={approval.id}>
              <td>{approval.request_title}</td>
              <td>{formatINR(approval.total_inr)}</td>
              <td>{formatINR(approval.budget_inr)}</td>
              <td>{formatDateTime(approval.requested_at)}</td>
            </tr>
          ))}
        </Table>
      )}
    </>
  );
}
