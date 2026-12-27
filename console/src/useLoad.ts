import { useCallback, useEffect, useRef, useState } from "react";

import { errorMessage } from "./api/client";

export interface Loaded<T> {
  data: T | null;
  error: string | null;
  reload: () => void;
}

/**
 * Load data when the component mounts and whenever `load` changes, so callers memoize it.
 * With `pollAfter`, load again after the returned number of milliseconds, until it returns null.
 * An error stops the polling until reload is called.
 */
export function useLoad<T>(
  load: () => Promise<T>,
  pollAfter: (data: T) => number | null = () => null,
): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  const nextDelay = useRef(pollAfter);
  nextDelay.current = pollAfter;

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function run() {
      try {
        const loaded = await load();
        if (!active) return;
        setData(loaded);
        setError(null);
        const delay = nextDelay.current(loaded);
        if (delay !== null) timer = setTimeout(run, delay);
      } catch (failure) {
        if (active) setError(errorMessage(failure));
      }
    }
    void run();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [load, round]);

  return { data, error, reload: useCallback(() => setRound((value) => value + 1), []) };
}
