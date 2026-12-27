import { Navigate, Outlet } from "react-router-dom";

import { useAuth } from "./AuthContext";

/** The api enforces the permissions; the guards only keep people off pages that cannot work. */
export function RequireUser() {
  const { user, restoring } = useAuth();
  if (restoring) return <p className="p-6">Loading...</p>;
  return user ? <Outlet /> : <Navigate to="/login" replace />;
}

export function RequireApprover() {
  return useAuth().isApprover ? <Outlet /> : <Navigate to="/requests" replace />;
}

export function AdminOnly({ children }: { children: React.ReactNode }) {
  return useAuth().isAdmin ? children : null;
}
