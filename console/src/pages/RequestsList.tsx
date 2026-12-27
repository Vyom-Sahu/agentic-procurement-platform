import { Link } from "react-router-dom";

import { listRequests } from "../api/endpoints";
import { Chip, LoadError, Table } from "../components/ui";
import { formatINR } from "../format";
import { useLoad } from "../useLoad";

export function RequestsList() {
  const { data, error, reload } = useLoad(listRequests);
  return (
    <>
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Requests</h1>
        <Link to="/requests/new" className="text-blue-700 underline">
          New request
        </Link>
      </div>
      {error && <LoadError message={error} retry={reload} />}
      {data?.length === 0 && <p>No requests yet.</p>}
      {data && data.length > 0 && (
        <Table head={["Title", "Category", "Quantity", "Budget", "Needed by", "Status"]}>
          {data.map((request) => (
            <tr key={request.id}>
              <td>
                <Link to={`/requests/${request.id}`} className="text-blue-700 underline">
                  {request.title}
                </Link>
              </td>
              <td>{request.category}</td>
              <td>{request.quantity}</td>
              <td>{formatINR(request.budget_inr)}</td>
              <td>{request.needed_by}</td>
              <td>
                <Chip tone={request.status === "draft" ? "neutral" : "info"}>{request.status}</Chip>
              </td>
            </tr>
          ))}
        </Table>
      )}
    </>
  );
}
