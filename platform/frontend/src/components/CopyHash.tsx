"use client";

import { useEffect, useRef, useState } from "react";

export interface CopyHashProps {
  hash: string;
  label?: string;
  testId?: string;
  truncate?: boolean;
}

export function CopyHash({
  hash,
  label,
  testId,
  truncate = false,
}: CopyHashProps) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  const display =
    truncate && hash.length > 20
      ? `${hash.slice(0, 12)}…${hash.slice(-6)}`
      : hash;

  async function handleCopy() {
    if (!hash) return;
    try {
      await navigator.clipboard?.writeText(hash);
      setCopied(true);
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }

  return (
    <span className="copy-hash" data-testid={testId}>
      {label && <span className="copy-hash-label">{label}</span>}
      <code className="copy-hash-value" title={hash}>
        {display}
      </code>
      <button
        type="button"
        className="copy-hash-btn"
        onClick={() => void handleCopy()}
        aria-label={label ? `Copy ${label}` : "Copy hash"}
        data-testid={testId ? `${testId}-copy` : undefined}
      >
        {copied ? "Copied" : "Copy"}
      </button>
    </span>
  );
}
