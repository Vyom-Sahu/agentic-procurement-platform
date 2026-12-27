import { listRequests } from "../api/endpoints";
import { Chip, LoadError, Table } from "../components/ui";
import { formatINR } from "../format";
import { useLoad } from "../useLoad";

export function RequestsList() {
  const { data, error, reload } = useLoad(listRequests);
  return (
    <>
      <h1 className="text-xl font-semibold">Requests</h1>
      {error && <LoadError message={error} retry={reload} />}
      {data?.length === 0 && <p>No requests yet.</p>}
      {data && data.length > 0 && (
        <Table head={["Title", "Category", "Quantity", "Budget", "Needed by", "Status"]}>
          {data.map((request) => (
            <tr key={request.id}>
              <td>{request.title}</td>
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
