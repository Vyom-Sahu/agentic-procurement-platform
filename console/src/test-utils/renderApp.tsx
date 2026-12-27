import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

import { setSession } from "../api/client";
import type { Principal } from "../api/endpoints";
import { App } from "../App";

const WRITE_AND_READ = ["requests:write", "requests:read"];

export const REQUESTER: Principal = {
  user_id: "00000000-0000-4000-8000-000000000001",
  email: "requester@local",
  roles: ["requester"],
  scopes: WRITE_AND_READ,
};
export const APPROVER: Principal = {
  user_id: "00000000-0000-4000-8000-000000000002",
  email: "approver@local",
  roles: ["approver"],
  scopes: [...WRITE_AND_READ, "approvals:decide"],
};
export const ADMIN: Principal = {
  user_id: "00000000-0000-4000-8000-000000000003",
  email: "admin@local",
  roles: ["admin"],
  scopes: [...WRITE_AND_READ, "approvals:decide", "admin:read"],
};

/** Render the whole console at a route. With signedIn, a session exists already. */
export function renderApp(route: string, { signedIn = true } = {}) {
  if (signedIn) setSession("test-session");
  return render(
    <MemoryRouter initialEntries={[route]}>
      <App />
    </MemoryRouter>,
  );
}
