import { useCallback, useState, type FormEvent } from "react";

import { errorMessage } from "../api/client";
import {
  deleteQuotation,
  listQuotations,
  listSuppliers,
  submitRequest,
  uploadQuotation,
  type PurchaseRequest,
} from "../api/endpoints";
import { useLoad } from "../useLoad";
import { Button, Card, inputClass, LoadError, Notice, Table } from "./ui";

interface Props {
  request: PurchaseRequest;
  editable: boolean;
  onSubmitted: () => void;
}

export function QuotationsPanel({ request, editable, onSubmitted }: Props) {
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => listQuotations(request.id), [request.id]);
  const { data: quotations, error, reload } = useLoad(load);

  /** Run a change and show what went wrong, if anything. */
  async function change(work: () => Promise<string[]>) {
    setBusy(true);
    try {
      setProblems(await work());
    } catch (failure) {
      setProblems([errorMessage(failure)]);
    }
    setBusy(false);
    reload();
  }

  const submit = () =>
    change(async () => {
      await submitRequest(request.id);
      onSubmitted();
      return [];
    });

  const head = ["File", "Supplier", "Size", "Pages", ...(editable ? [""] : [])];
  return (
    <Card title="Quotations">
      {editable && (
        <UploadForm
          category={request.category}
          busy={busy}
          upload={(files, supplierId) =>
            change(async () => {
              const failures: string[] = [];
              for (const file of files) {
                try {
                  await uploadQuotation(request.id, file, supplierId);
                } catch (failure) {
                  failures.push(`${file.name}: ${errorMessage(failure)}`);
                }
              }
              return failures;
            })
          }
        />
      )}
      {problems.map((problem) => (
        <Notice key={problem} tone="bad">
          {problem}
        </Notice>
      ))}
      {error && <LoadError message={error} retry={reload} />}
      {quotations?.length === 0 && <p className="text-sm">No quotations attached.</p>}
      {quotations && quotations.length > 0 && (
        <Table head={head}>
          {quotations.map((quotation) => (
            <tr key={quotation.id}>
              <td>{quotation.original_filename}</td>
              <td>{quotation.supplier_name}</td>
              <td>{Math.ceil(quotation.size_bytes / 1024)} KB</td>
              <td>{quotation.page_count}</td>
              {editable && (
                <td>
                  <button
                    type="button"
                    className="text-red-700 underline"
                    disabled={busy}
                    aria-label={`Delete ${quotation.original_filename}`}
                    onClick={() =>
                      change(async () => {
                        await deleteQuotation(request.id, quotation.id);
                        return [];
                      })
                    }
                  >
                    Delete
                  </button>
                </td>
              )}
            </tr>
          ))}
        </Table>
      )}
      {editable && (
        <Button disabled={busy || !quotations?.length} onClick={submit}>
          Submit request
        </Button>
      )}
    </Card>
  );
}

interface UploadProps {
  category: string;
  busy: boolean;
  upload: (files: File[], supplierId: number) => Promise<void>;
}

function UploadForm({ category, busy, upload }: UploadProps) {
  const load = useCallback(() => listSuppliers(category), [category]);
  const { data: suppliers, error, reload } = useLoad(load);
  const [files, setFiles] = useState<File[]>([]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    await upload(files, Number(new FormData(form).get("supplier")));
    form.reset();
    setFiles([]);
  }

  if (error) return <LoadError message={error} retry={reload} />;
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-4">
      <label className="text-sm">
        Supplier
        <select name="supplier" required className={inputClass}>
          {suppliers?.map((supplier) => (
            <option key={supplier.id} value={supplier.id}>
              {supplier.name}
            </option>
          ))}
        </select>
      </label>
      <label className="text-sm">
        Quotation PDF
        <input
          type="file"
          accept="application/pdf"
          multiple
          onChange={(event) => setFiles([...(event.target.files ?? [])])}
          className={inputClass}
        />
      </label>
      <Button type="submit" disabled={busy || !suppliers?.length || !files.length}>
        Upload
      </Button>
    </form>
  );
}
