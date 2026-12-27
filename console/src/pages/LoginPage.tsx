import { useState, type FormEvent } from "react";
import { Navigate } from "react-router-dom";

import { errorMessage } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { Button, inputClass, Notice } from "../components/ui";

export function LoginPage() {
  const { user, signIn } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (user) return <Navigate to="/requests" replace />;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await signIn(String(form.get("email")), String(form.get("password")));
    } catch (failure) {
      setError(errorMessage(failure));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="mx-auto mt-24 max-w-sm space-y-4 rounded border bg-white p-6">
      <h1 className="text-xl font-semibold">Sign in</h1>
      {error && <Notice tone="bad">{error}</Notice>}
      <label className="block text-sm">
        Email
        <input name="email" autoComplete="username" required className={inputClass} />
      </label>
      <label className="block text-sm">
        Password
        <input
          name="password"
          type="password"
          autoComplete="current-password"
          required
          className={inputClass}
        />
      </label>
      <Button type="submit" disabled={busy}>
        Sign in
      </Button>
    </form>
  );
}
