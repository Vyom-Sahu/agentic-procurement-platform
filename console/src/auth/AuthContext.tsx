import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { hasSession, setSession, setUnauthorizedHandler } from "../api/client";
import { fetchMe, login, type Principal } from "../api/endpoints";

interface Auth {
  user: Principal | null;
  /** True while a stored session is being checked after a page load. */
  restoring: boolean;
  isApprover: boolean;
  isAdmin: boolean;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: () => void;
}

const AuthContext = createContext<Auth | null>(null);

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth needs an AuthProvider");
  return auth;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Principal | null>(null);
  const [restoring, setRestoring] = useState(hasSession);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setSession(null);
      setUser(null);
    });
    if (!hasSession()) return;
    fetchMe()
      .then(setUser)
      .catch(() => setSession(null))
      .finally(() => setRestoring(false));
  }, []);

  const auth = useMemo<Auth>(
    () => ({
      user,
      restoring,
      isApprover: user?.scopes.includes("approvals:decide") ?? false,
      isAdmin: user?.scopes.includes("admin:read") ?? false,
      signIn: async (email, password) => {
        setSession((await login(email, password)).access_token);
        setUser(await fetchMe());
      },
      signOut: () => {
        setSession(null);
        setUser(null);
      },
    }),
    [user, restoring],
  );
  return <AuthContext.Provider value={auth}>{children}</AuthContext.Provider>;
}
