import { expect, test } from "vitest";

import { formatINR, formatUSD } from "./format";

test("rupee amounts use lakh grouping", () => {
  expect(formatINR(1234567)).toBe("\u20b912,34,567.00");
});

test("costs below a cent stay visible", () => {
  expect(formatUSD(0.0123)).toBe("$0.0123");
  expect(formatUSD(12.5)).toBe("$12.50");
});
