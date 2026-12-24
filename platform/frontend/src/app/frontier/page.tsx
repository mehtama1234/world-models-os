"use client";

import Link from "next/link";
import { Heading } from "@/components/Shell";
import { FrWorldModelsBoard } from "@/signal-desk/WorldModelChain";

const OPERATIONAL_LINKS = [
  {
    href: "/arena",
    label: "Pareto Arena",
    summary: "Compare adapter visual proxies against closed-loop utility and latency.",
  },
  {
    href: "/loop",
    label: "Closed Loop",
    summary: "Execute the 6-stage closed-loop evaluation and promotion pipeline.",
  },
  {
    href: "/dossier",
    label: "Decision Dossier",
    summary: "Seal SHA-256 technical evidence, review posture, and external gates.",
  },
  {
    href: "/audit",
    label: "Audit Ledger",
    summary: "Inspect hash-chained operational receipts and integrity verifications.",
  },
] as const;

export default function FrontierBoardPage() {
  return (
    <>
      <Heading
        section="Signal Desk UI · Frontier board"
        title="World models: mechanism, system, evaluation"
      >
        Interactive 12-trend field synthesis from{" "}
        <code>@mehtama1234/signal-desk-ui</code> mapping six predicting
        mechanisms, three production systems, and three evaluation and cost
        constraints across academia, labs, and industry.
      </Heading>

      <div
        className="alert"
        role="note"
        data-testid="frontier-epistemic-banner"
        style={{ marginBottom: "20px" }}
      >
        <strong>Epistemic boundary:</strong>{" "}
        <code>review_status: draft_awaiting_meaning_review</code> ·{" "}
        <code>claims_allowed: false</code>. This board synthesizes public
        research courses, benchmarks, and company lab reports; it does not
        certify live field deployment, physical safety margins, or production
        fleet readiness.
      </div>

      <section
        aria-label="Frontier World Models Board"
        data-testid="frontier-world-models-board"
      >
        <FrWorldModelsBoard />
      </section>

      <section
        className="section"
        aria-label="Operational WorldOS links"
        style={{ marginTop: "28px" }}
      >
        <span className="eyebrow">Operational Next Steps</span>
        <h2 style={{ marginTop: "4px" }}>
          Move from research synthesis to WorldOS verification
        </h2>
        <div className="grid2" style={{ marginTop: "12px" }}>
          {OPERATIONAL_LINKS.map((item) => (
            <div key={item.href} className="panel" style={{ margin: 0 }}>
              <h3 style={{ marginTop: 0 }}>{item.label}</h3>
              <p className="muted" style={{ marginBottom: "12px" }}>
                {item.summary}
              </p>
              <Link
                href={item.href}
                prefetch={false}
                style={{
                  display: "inline-block",
                  fontFamily:
                    '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
                  fontWeight: 700,
                  letterSpacing: "0.08em",
                  textTransform: "uppercase",
                  textDecoration: "underline",
                  color: "var(--rust)",
                }}
              >
                Open {item.label} →
              </Link>
            </div>
          ))}
        </div>
      </section>
    </>
  );
}
