"use client";

import Link from "next/link";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <section aria-labelledby="error-boundary-heading">
      <header className="heading">
        <span className="eyebrow">Workspace Error Boundary</span>
        <h1 id="error-boundary-heading">View interrupted</h1>
        <p>
          An unexpected rendering error interrupted this workspace surface. You
          can retry this view or return to Mission Control.
        </p>
      </header>

      <div className="panel">
        <p role="alert" className="alert">
          {error?.message || "An unexpected client error occurred."}
        </p>
        {error?.digest && (
          <p className="muted mono">Error digest: {error.digest}</p>
        )}
        <div className="tools">
          <button type="button" className="accent" onClick={() => reset()}>
            Try again
          </button>
          <Link href="/app" className="button-link secondary">
            Overview (/app)
          </Link>
          <Link href="/onboarding" className="button-link secondary">
            Prod preflight (/onboarding)
          </Link>
        </div>
      </div>
    </section>
  );
}
