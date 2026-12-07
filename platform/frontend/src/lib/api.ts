"use client";
import { useEffect, useState } from "react";
import type { components } from "./schema";
export type S = components["schemas"];
export const base = process.env.NEXT_PUBLIC_API_URL || "/api/v1";
export type Readiness = {
  status: "ready" | "not_ready";
  checks: Record<string, string>;
  scope: string;
};
export async function api<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
  headers?: Record<string, string>,
): Promise<T> {
  const res = await fetch(base + path, {
    method: body === undefined ? "GET" : "POST",
    signal,
    cache: "no-store",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    headers: { ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...headers },
  });
  if (!res.ok) {
    let message = res.statusText;
    try {
      const e = await res.json();
      message =
        typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail);
    } catch {}
    throw new Error(message);
  }
  return res.json();
}
export function useRead<T>(path: string) {
  const [data, setData] = useState<T>(),
    [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setData(undefined);
    api<T>(path, undefined, controller.signal)
      .then(setData)
      .catch((e) => {
        if (!controller.signal.aborted) setError(String(e.message));
      });
    return () => controller.abort();
  }, [path]);
  return { data, error };
}
export function useReadiness() {
  const [data, setData] = useState<Readiness>(),
    [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setData(undefined);
    fetch(base + "/ready", { cache: "no-store", signal: controller.signal })
      .then(async (response) => {
        const body = (await response.json()) as Readiness;
        if (!response.ok && response.status !== 503) {
          throw new Error(`Readiness request failed (${response.status})`);
        }
        setData(body);
      })
      .catch((cause) => {
        if (!controller.signal.aborted) {
          setError(cause instanceof Error ? cause.message : String(cause));
        }
      });
    return () => controller.abort();
  }, []);
  return { data, error };
}
export function useAction() {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  return { run, busy, error };
}
