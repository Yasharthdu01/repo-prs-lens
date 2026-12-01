"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

/** Fetch JSON; re-fetch every `pollMs` while `shouldPoll(data)` is true. `restart()` resumes polling. */
export function usePolling<T>(path: string | null, pollMs: number, shouldPoll: (data: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);
  const pollRef = useRef(shouldPoll);
  pollRef.current = shouldPoll;

  const load = useCallback(async () => {
    if (!path) return null;
    try {
      const value = await api<T>(path);
      setData(value);
      setError(null);
      return value;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return null;
    }
  }, [path]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelled = false;
    const tick = async () => {
      const value = await load();
      if (!cancelled && value && pollRef.current(value)) timer = setTimeout(tick, pollMs);
    };
    tick();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [load, pollMs, nonce]);

  const restart = useCallback(() => setNonce((n) => n + 1), []);
  return { data, error, reload: load, restart };
}
