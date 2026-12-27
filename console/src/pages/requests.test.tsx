import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import type { Quotation, RunDetail } from "../api/endpoints";
import { failure, fakeApi } from "../test-utils/fakeApi";
import {
  DRAFT,
  EVENTS,
  QUOTATION,
  RUN,
  SUBMITTED,
  SUPPLIERS,
  USAGE,
} from "../test-utils/fixtures";
import { APPROVER, renderApp, REQUESTER } from "../test-utils/renderApp";

const PDF = new File(["%PDF-"], "quote.pdf", { type: "application/pdf" });
const base = { "GET /auth/me": REQUESTER, "GET /suppliers": SUPPLIERS };

function submitted(run: RunDetail, timeline: unknown = { items: EVENTS, next_after_seq: null }) {
  return {
    ...base,
    "GET /requests/r1": SUBMITTED,
    "GET /requests/r1/quotations": [QUOTATION],
    "GET /runs": [RUN],
    "GET /runs/run1": run,
    "GET /runs/run1/timeline": timeline,
  };
}

test("the list shows every request with its status", async () => {
  fakeApi({ ...base, "GET /requests": [DRAFT, { ...SUBMITTED, id: "r2", title: "Chairs" }] });
  renderApp("/requests");
  const row = (await screen.findByRole("link", { name: "Chairs" })).closest("tr")!;
  expect(within(row).getByText("submitted")).toBeTruthy();
  expect(within(row).getByText("\u20b912,00,000.00")).toBeTruthy();
  expect(screen.getByText("draft")).toBeTruthy();
});

test("the form refuses invalid values and opens the new draft", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    ...base,
    "POST /requests": DRAFT,
    "GET /requests/r1": DRAFT,
    "GET /requests/r1/quotations": [],
    "GET /runs": [],
  });
  renderApp("/requests/new");
  await user.click(await screen.findByRole("button", { name: "Create draft" }));
  expect(screen.getAllByText("Required")).toHaveLength(3);
  expect(calls.some((call) => call.route === "POST /requests")).toBe(false);

  await user.type(screen.getByLabelText("Title"), "Laptops");
  await user.type(screen.getByLabelText("Category"), "laptops");
  await user.type(screen.getByLabelText("Product (SKU)"), "LAP-BIZ-14");
  await user.type(screen.getByLabelText("Quantity"), "10");
  await user.type(screen.getByLabelText("Needed by"), "2099-01-31");
  await user.type(screen.getByLabelText("Budget (INR)"), "1200000");
  await user.click(screen.getByRole("button", { name: "Create draft" }));
  expect(await screen.findByRole("heading", { name: DRAFT.title })).toBeTruthy();
  const sent = calls.find((call) => call.route === "POST /requests")!.body;
  expect(sent).toMatchObject({ quantity: 10, budget_inr: 1200000, needed_by: "2099-01-31" });
});

test("a draft is submitted once a quotation is attached", async () => {
  const user = userEvent.setup();
  const attached: Quotation[] = [];
  let request = DRAFT;
  const calls = fakeApi({
    ...submitted(RUN),
    "GET /requests/r1": () => request,
    "GET /requests/r1/quotations": () => attached,
    "GET /runs": () => (request.status === "draft" ? [] : [RUN]),
    "POST /requests/r1/quotations": () => {
      attached.push(QUOTATION);
      return QUOTATION;
    },
    "POST /requests/r1/submit": () => {
      request = SUBMITTED;
      return { run_id: "run1", status: "pending" };
    },
  });
  renderApp("/requests/r1");
  const submit = await screen.findByRole<HTMLButtonElement>("button", { name: "Submit request" });
  expect(await screen.findByText("No quotations attached.")).toBeTruthy();
  expect(submit.disabled).toBe(true);

  await screen.findByRole("option", { name: "Other Supplies" });
  await user.selectOptions(screen.getByLabelText("Supplier"), "Other Supplies");
  await user.upload(screen.getByLabelText("Quotation PDF"), PDF);
  await user.click(screen.getByRole("button", { name: "Upload" }));
  expect(await screen.findByText("quote.pdf")).toBeTruthy();
  const form = calls.find((call) => call.route === "POST /requests/r1/quotations")!.body;
  expect((form as FormData).get("supplier_id")).toBe("2");
  expect(submit.disabled).toBe(false);

  await user.click(submit);
  expect(await screen.findByRole("list", { name: "Timeline" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Submit request" })).toBeNull();
});

test.each([
  [413, "file is larger than 10 MB"],
  [415, "file is not a PDF"],
  [409, "this file is already attached"],
])("a refused upload (%i) shows the reason", async (status, detail) => {
  const user = userEvent.setup();
  fakeApi({
    ...base,
    "GET /requests/r1": DRAFT,
    "GET /requests/r1/quotations": [],
    "GET /runs": [],
    "POST /requests/r1/quotations": failure(status, detail),
  });
  renderApp("/requests/r1");
  await screen.findByRole("option", { name: "Zentavo Compute" });
  await user.upload(screen.getByLabelText("Quotation PDF"), PDF);
  await user.click(screen.getByRole("button", { name: "Upload" }));
  expect((await screen.findByRole("alert")).textContent).toBe(`quote.pdf: ${detail}`);
});

test("an attached file can be deleted while drafting", async () => {
  const user = userEvent.setup();
  let attached = [QUOTATION];
  fakeApi({
    ...base,
    "GET /requests/r1": DRAFT,
    "GET /requests/r1/quotations": () => attached,
    "GET /runs": [],
    "DELETE /requests/r1/quotations/q1": () => {
      attached = [];
      return new Response(null, { status: 204 });
    },
  });
  renderApp("/requests/r1");
  await user.click(await screen.findByRole("button", { name: "Delete quote.pdf" }));
  expect(await screen.findByText("No quotations attached.")).toBeTruthy();
});

test("a submitted request is read-only and shows its timeline", async () => {
  fakeApi(submitted(RUN));
  renderApp("/requests/r1");
  const list = await screen.findByRole("list", { name: "Timeline" });
  const cards = within(list).getAllByRole("listitem");
  expect(cards.map((card) => card.querySelector("span")!.textContent)).toEqual(["1", "2", "3", "4"]);
  expect(cards[2]!.textContent).toContain("attempt 1failed40 ms");
  expect(cards[3]!.textContent).toContain("attempt 21.5 s");
  expect(screen.getByText("quote.pdf")).toBeTruthy();
  expect(screen.queryByLabelText("Quotation PDF")).toBeNull();
  expect(screen.queryByRole("button", { name: /Delete/ })).toBeNull();
  expect(within(screen.getByLabelText("Usage")).getByText("price not configured")).toBeTruthy();
});

test.each([
  [null, "$0.0123"],
  [1.1, "$0.0123 (\u20b91.10)"],
])("the cost is in dollars, with rupees when known (%s)", async (rupees, shown) => {
  const usage = { ...USAGE, estimated_cost_usd: 0.0123, estimated_cost_inr: rupees };
  fakeApi(submitted({ ...RUN, usage }));
  renderApp("/requests/r1");
  expect(await screen.findByText(shown)).toBeTruthy();
});

test("a failed run shows its reason", async () => {
  fakeApi(submitted({ ...RUN, status: "failed", error: "extraction:transport" }));
  renderApp("/requests/r1");
  expect((await screen.findByRole("alert")).textContent).toBe("failed: extraction:transport");
});

test("only somebody who may decide is led to the approval", async () => {
  const run: RunDetail = { ...RUN, status: "awaiting_approval", approval_id: "a1" };
  fakeApi(submitted(run));
  const { unmount } = renderApp("/requests/r1");
  expect(await screen.findByText("awaiting approval")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Review and decide" })).toBeNull();
  unmount();
  fakeApi({ ...submitted(run), "GET /auth/me": APPROVER });
  renderApp("/requests/r1");
  const link = await screen.findByRole("link", { name: "Review and decide" });
  expect(link.getAttribute("href")).toBe("/approvals/a1");
});

test("polling fetches new events only and stops after the end", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let run = RUN;
  const calls = fakeApi({
    ...submitted(RUN),
    "GET /runs/run1": () => run,
    "GET /runs/run1/timeline": ({ path }: { path: string }) => {
      const after = Number(new URLSearchParams(path.split("?")[1]).get("after_seq"));
      return { items: EVENTS.filter((event) => event.seq > after), next_after_seq: null };
    },
  });
  const polls = () => calls.filter((call) => call.route === "GET /runs/run1/timeline");
  const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  renderApp("/requests/r1");
  await screen.findByRole("list", { name: "Timeline" });
  expect(polls()).toHaveLength(1);
  await wait(2000);
  expect(polls().map((call) => call.path.split("=")[1])).toEqual(["0", "4"]);

  run = { ...RUN, status: "completed" };
  await wait(4000);
  expect(screen.getByText("completed")).toBeTruthy();
  const settled = polls().length;
  await wait(20_000);
  expect(polls()).toHaveLength(settled);
  expect(screen.getAllByText("tool_called")).toHaveLength(2);
});

test("a timeline that cannot be loaded offers a retry", async () => {
  const user = userEvent.setup();
  let broken = true;
  fakeApi(
    submitted(RUN, () =>
      broken ? failure(500, "database is down") : { items: EVENTS, next_after_seq: null },
    ),
  );
  renderApp("/requests/r1");
  expect((await screen.findByRole("alert")).textContent).toContain("database is down");
  broken = false;
  await user.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("list", { name: "Timeline" })).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});
