import { expect, test } from "vitest";

import { formatAge, formatINR, formatUSD } from "./format";

test("rupee amounts use lakh grouping", () => {
  expect(formatINR(1234567)).toBe("\u20b912,34,567.00");
});

test("costs below a cent stay visible", () => {
  expect(formatUSD(0.0123)).toBe("$0.0123");
  expect(formatUSD(12.5)).toBe("$12.50");
});

test.each([
  [59, "59 min"],
  [60, "1 h"],
  [49 * 60, "2 days"],
])("an age of %i minutes reads %s", (minutes, shown) => {
  const now = Date.parse("2026-01-10T00:00:00Z");
  expect(formatAge(new Date(now - minutes * 60_000).toISOString(), now)).toBe(shown);
});
