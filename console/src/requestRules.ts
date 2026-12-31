/** The api's rules for a new request, checked before sending. The api remains the authority. */

import type { RequestDraft } from "./api/endpoints";

export type Field = Exclude<keyof RequestDraft, "scenario">;
export type FormValues = Record<Field, string>;
export type FieldErrors = Partial<Record<Field, string>>;

const MAX_LENGTH = { title: 200, description: 4000, category: 100, sku: 100 };

function localDate(now: Date): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function validate(values: FormValues, now = new Date()): FieldErrors {
  const errors: FieldErrors = {};
  for (const field of ["title", "category", "sku"] as const) {
    if (!values[field].trim()) errors[field] = "Required";
  }
  for (const field of Object.keys(MAX_LENGTH) as (keyof typeof MAX_LENGTH)[]) {
    if (values[field].length > MAX_LENGTH[field]) {
      errors[field] = `At most ${MAX_LENGTH[field]} characters`;
    }
  }
  const quantity = Number(values.quantity);
  if (!Number.isInteger(quantity) || quantity <= 0 || quantity > 1_000_000) {
    errors.quantity = "A whole number from 1 to 1,000,000";
  }
  const budget = Number(values.budget_inr);
  if (!(budget >= 0.01 && budget <= 999_999_999_999.99)) errors.budget_inr = "An amount from 0.01 to 999,999,999,999.99";
  // ISO dates compare correctly as text.
  if (!(values.needed_by > localDate(now))) errors.needed_by = "A date after today";
  return errors;
}

export function toDraft(values: FormValues): RequestDraft {
  return {
    ...values,
    title: values.title.trim(),
    category: values.category.trim(),
    sku: values.sku.trim(),
    quantity: Number(values.quantity),
    budget_inr: Number(values.budget_inr),
  };
}
