import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";

import { errorMessage } from "../api/client";
import { createRequest } from "../api/endpoints";
import { Button, inputClass, Notice } from "../components/ui";
import { toDraft, validate, type Field, type FieldErrors, type FormValues } from "../requestRules";

const FIELDS: { name: Field; label: string; type?: string; step?: string }[] = [
  { name: "title", label: "Title" },
  { name: "description", label: "Description" },
  { name: "category", label: "Category" },
  { name: "sku", label: "Product (SKU)" },
  { name: "quantity", label: "Quantity", type: "number" },
  { name: "needed_by", label: "Needed by", type: "date" },
  { name: "budget_inr", label: "Budget (INR)", type: "number", step: "0.01" },
];

export function RequestCreate() {
  const navigate = useNavigate();
  const [errors, setErrors] = useState<FieldErrors>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget)) as FormValues;
    const found = validate(values);
    setErrors(found);
    setFailure(null);
    if (Object.keys(found).length) return;
    setBusy(true);
    try {
      const request = await createRequest(toDraft(values));
      navigate(`/requests/${request.id}`);
    } catch (error) {
      setFailure(errorMessage(error));
      setBusy(false);
    }
  }

  return (
    <form noValidate onSubmit={submit} className="max-w-xl space-y-4">
      <h1 className="text-xl font-semibold">New request</h1>
      {failure && <Notice tone="bad">{failure}</Notice>}
      {FIELDS.map(({ name, label, type = "text", step }) => (
        <div key={name}>
          <label className="block text-sm">
            {label}
            <input
              name={name}
              type={type}
              step={step}
              aria-invalid={name in errors}
              aria-describedby={`${name}-error`}
              className={inputClass}
            />
          </label>
          <p id={`${name}-error`} className="text-sm text-red-700">
            {errors[name]}
          </p>
        </div>
      ))}
      <Button type="submit" disabled={busy}>
        Create draft
      </Button>
    </form>
  );
}
