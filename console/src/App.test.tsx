import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { failure, fakeApi } from "./test-utils/fakeApi";
import { ADMIN, APPROVER, renderApp, REQUESTER } from "./test-utils/renderApp";

async function fillLogin() {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("Email"), "requester@local");
  await user.type(screen.getByLabelText("Password"), "a password");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

test("visitors are sent to the login form and can sign in", async () => {
  const calls = fakeApi({
    "POST /auth/token": { access_token: "new", token_type: "bearer", expires_in: 60 },
    "GET /auth/me": REQUESTER,
    "GET /requests": [],
  });
  renderApp("/requests", { signedIn: false });
  await fillLogin();
  expect(await screen.findByText("No requests yet.")).toBeTruthy();
  expect(String(calls[0]!.body)).toBe("username=requester%40local&password=a+password");
  expect(calls.at(-1)!.headers.get("Authorization")).toBe("Bearer new");
});

test("wrong credentials show an error", async () => {
  fakeApi({ "POST /auth/token": failure(401, "wrong email or password") });
  renderApp("/login", { signedIn: false });
  await fillLogin();
  expect((await screen.findByRole("alert")).textContent).toBe("wrong email or password");
});

test("an expired session leads back to the login form", async () => {
  fakeApi({ "GET /auth/me": REQUESTER, "GET /requests": failure(401, "expired") });
  renderApp("/requests");
  expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy();
});

test("requesters have no approvals and no audit badge", async () => {
  fakeApi({ "GET /auth/me": REQUESTER, "GET /requests": [] });
  renderApp("/approvals");
  expect(await screen.findByText("No requests yet.")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Approvals" })).toBeNull();
  expect(screen.queryByText(/Audit/)).toBeNull();
});

test("approvers reach the queue", async () => {
  fakeApi({ "GET /auth/me": APPROVER, "GET /approvals": [] });
  renderApp("/approvals");
  expect(await screen.findByText("Nothing is waiting for your decision.")).toBeTruthy();
  expect(screen.queryByText(/Audit/)).toBeNull();
});

test("admins see the state of the audit chains", async () => {
  const intact = { ok: true, rows: 3, first_broken_seq: null };
  const routes = { "GET /auth/me": ADMIN, "GET /requests": [] };
  fakeApi({ ...routes, "GET /admin/audit/verify": { api: intact } });
  const { unmount } = renderApp("/requests");
  expect(await screen.findByText("Audit verified")).toBeTruthy();
  unmount();
  fakeApi({ ...routes, "GET /admin/audit/verify": { api: intact, "erp-sql": { ok: false } } });
  renderApp("/requests");
  expect(await screen.findByText("Audit broken: erp-sql")).toBeTruthy();
});
