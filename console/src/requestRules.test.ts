import { expect, test } from "vitest";

import { toDraft, validate, type FormValues } from "./requestRules";

const NOW = new Date(2026, 0, 15);
const VALID: FormValues = {
  title: " Laptops ",
  description: "",
  category: "laptops",
  sku: "LAP-BIZ-14",
  quantity: "10",
  needed_by: "2026-01-16",
  budget_inr: "1200000.50",
};

test("a valid form becomes a draft with numbers", () => {
  expect(validate(VALID, NOW)).toEqual({});
  expect(toDraft(VALID)).toMatchObject({ title: "Laptops", quantity: 10, budget_inr: 1200000.5 });
});

test.each([
  ["title", " "],
  ["title", "x".repeat(201)],
  ["description", "x".repeat(4001)],
  ["category", ""],
  ["sku", ""],
  ["quantity", "0"],
  ["quantity", "1.5"],
  ["quantity", "1000001"],
  ["needed_by", "2026-01-15"],
  ["needed_by", ""],
  ["budget_inr", "0"],
  ["budget_inr", "0.001"],
  ["budget_inr", ""],
  ["budget_inr", "1e12"],
] as const)("%s cannot be %j", (field, value) => {
  expect(Object.keys(validate({ ...VALID, [field]: value }, NOW))).toEqual([field]);
});
