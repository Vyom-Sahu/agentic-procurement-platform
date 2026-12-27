import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { failure, fakeApi } from "../test-utils/fakeApi";
import { APPROVAL } from "../test-utils/fixtures";
import { APPROVER, renderApp } from "../test-utils/renderApp";

const DECIDE = "POST /approvals/a1/decision";
const base = { "GET /auth/me": APPROVER, "GET /approvals/a1": APPROVAL };
const accepted = (approval_status: string) => ({
  approval_id: "a1",
  approval_status,
  run_id: "run1",
  run_status: "awaiting_approval",
});

test("the queue leads to the approval", async () => {
  const requested_at = new Date(Date.now() - 3 * 3_600_000).toISOString();
  fakeApi({ ...base, "GET /approvals": [{ ...APPROVAL, requested_at }] });
  renderApp("/approvals");
  const link = await screen.findByRole("link", { name: APPROVAL.request_title });
  const row = link.closest("tr")!;
  expect(row.textContent).toContain("\u20b99,89,430.00 over budget");
  expect(within(row).getByText("3 h")).toBeTruthy();
  await userEvent.click(link);
  expect(await screen.findByRole("region", { name: "Budget" })).toBeTruthy();
});

test("the detail shows what the decision depends on", async () => {
  fakeApi(base);
  renderApp("/approvals/a1");
  const budget = await screen.findByRole("region", { name: "Budget" });
  for (const amount of ["\u20b99,00,000.00", "\u20b99,89,430.00"]) {
    expect(within(budget).getByText(amount)).toBeTruthy();
  }
  expect(within(budget).getByText("\u20b989,430.00").className).toContain("text-red-700");
  expect(within(budget).getByText("over budget by 9.94%")).toBeTruthy();

  const region = (name: string) => within(screen.getByRole("region", { name }));
  const rows = region("Quote comparison").getAllByRole("row").slice(1);
  expect(rows[0]!.textContent).toContain("1Zentavo Compute\u20b99,89,430.00over budget12 days0.91");
  expect(rows[1]!.textContent).toContain("within budgetunknown0.91tax_missing");
  const findings = region("Policy findings");
  expect(findings.getByText("budget_exceeded")).toBeTruthy();
  expect(findings.getByText("[policy:budget#1]")).toBeTruthy();
  const items = (name: string) =>
    region(name)
      .getAllByRole("listitem")
      .map((item) => item.textContent);
  expect(items("Data gaps")).toEqual(["delivery_estimate"]);
  expect(items("Warnings")).toEqual(["quote:d2:subtotal_mismatch"]);
  const recommendation = screen.getByRole("region", { name: "Recommendation" });
  expect(recommendation.textContent).toContain("Zentavo Compute for \u20b99,89,430.00, confidence 80%");
  expect(recommendation.textContent).toContain("Reliable deliveries justify the price.");
});

test("approving posts the decision and shows the new status", async () => {
  const calls = fakeApi({ ...base, [DECIDE]: accepted("approved") });
  renderApp("/approvals/a1");
  await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
  expect(await screen.findByText("This approval was approved.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  expect(calls.find((call) => call.route === DECIDE)!.body).toEqual({
    decision: "approve",
    comment: null,
  });
});

test("a rejection needs a comment", async () => {
  const calls = fakeApi({ ...base, [DECIDE]: accepted("rejected") });
  renderApp("/approvals/a1");
  await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
  expect(screen.getByText("A rejection needs a comment.")).toBeTruthy();
  expect(calls.some((call) => call.route === DECIDE)).toBe(false);

  await userEvent.type(screen.getByLabelText("Comment"), "Too expensive");
  await userEvent.click(screen.getByRole("button", { name: "Reject" }));
  expect(await screen.findByText("This approval was rejected.")).toBeTruthy();
  expect(calls.find((call) => call.route === DECIDE)!.body).toEqual({
    decision: "reject",
    comment: "Too expensive",
  });
});

test("nobody decides their own request", async () => {
  fakeApi({ ...base, "GET /approvals/a1": { ...APPROVAL, can_decide: false } });
  renderApp("/approvals/a1");
  expect(await screen.findByText("You cannot decide your own request")).toBeTruthy();
  expect(screen.queryByRole("region", { name: "Decision" })).toBeNull();
});

test("a decision that came too late refreshes the page", async () => {
  let current = APPROVAL;
  fakeApi({
    ...base,
    "GET /approvals/a1": () => current,
    [DECIDE]: () => {
      current = { ...APPROVAL, status: "rejected", comment: "Not this year" };
      return failure(409, "approval is already decided");
    },
  });
  renderApp("/approvals/a1");
  await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
  expect((await screen.findByRole("alert")).textContent).toContain("already decided");
  expect(
    await screen.findByText("This approval was rejected. Comment: Not this year"),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
});
