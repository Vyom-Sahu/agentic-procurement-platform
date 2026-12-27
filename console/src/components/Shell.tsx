import { NavLink, Outlet } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { AdminOnly } from "../auth/guards";
import { AuditBadge } from "./AuditBadge";

const linkClass = ({ isActive }: { isActive: boolean }) =>
  isActive ? "font-semibold underline" : "hover:underline";

export function Shell() {
  const { user, isApprover, signOut } = useAuth();
  return (
    <>
      <header className="flex items-center gap-6 bg-slate-900 px-6 py-3 text-white">
        <span className="font-semibold">Procurement</span>
        <nav className="flex gap-4 text-sm">
          <NavLink to="/requests" className={linkClass}>
            Requests
          </NavLink>
          {isApprover && (
            <NavLink to="/approvals" className={linkClass}>
              Approvals
            </NavLink>
          )}
        </nav>
        <div className="ml-auto flex items-center gap-4 text-sm">
          <AdminOnly>
            <AuditBadge />
          </AdminOnly>
          <span>{user?.email}</span>
          <button type="button" className="underline" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>
      <main className="mx-auto max-w-6xl space-y-4 p-6">
        <Outlet />
      </main>
    </>
  );
}
