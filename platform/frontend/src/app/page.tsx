"use client";
import { useState } from "react";
import { S, useRead } from "@/lib/api";
import { Heading, Metric, ErrorText } from "@/components/Shell";
import Economics from "@/components/Economics";
export default function Home() {
  const [q, setQ] = useState("");
  const health = useRead<S["Health"]>("/health"),
    catalog = useRead<S["Catalog"]>("/papers?q=" + encodeURIComponent(q)),
    reports = useRead<S["Report"][]>("/truthbench/runs");
  const axes = Array.from(
    new Set(Object.values(health.data?.limits ?? {}).flat()),
  ).sort();
  return (
    <>
      <Heading
        section="WorldOS / Command center"
        title="World model observatory"
      >
        Inspect the operating limits, evidence and cost behind each rollout.
      </Heading>
      <ErrorText value={health.error || catalog.error || reports.error} />
      <div className="metrics">
        <Metric
          label="Kernel status"
          value={health.data?.status.toUpperCase() ?? "…"}
        />
        <Metric
          label="Adapters online"
          value={health.data?.adapter_registry.length ?? "…"}
        />
        <Metric label="Stored reports" value={reports.data?.length ?? "…"} />
        <Metric label="Ledger" value={health.data?.database ?? "…"} />
      </div>
      <div className="grid2">
        <section className="panel">
          <h2>Fundamental limits</h2>
          <table className="heat">
            <thead>
              <tr>
                <th>Constraint</th>
                {Object.keys(health.data?.limits ?? {}).map((p) => (
                  <th key={p}>{p}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {axes.map((a) => (
                <tr key={a}>
                  <th>{a.replaceAll("_", " ")}</th>
                  {Object.entries(health.data?.limits ?? {}).map(([p, ls]) => (
                    <td
                      key={p}
                      className={ls.includes(a) ? "on" : ""}
                      aria-label={ls.includes(a) ? "Active" : "Unassigned"}
                    >
                      {ls.includes(a) ? "●" : "·"}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        <section className="panel">
          <h2>Latest certification</h2>
          {reports.data?.[0]?.results.map((r) => (
            <p key={r.adapter} className="flex justify-between gap-2">
              <span>{r.adapter.replaceAll("_", " ")}</span>
              <strong className={r.certified ? "good" : "bad"}>
                {r.certified ? "Pass" : "Fail"}
              </strong>
            </p>
          ))}
          {reports.data?.length === 0 && (
            <p>
              No certification runs yet.{" "}
              <a href="/truthbench">Open TruthBench →</a>
            </p>
          )}
        </section>
      </div>
      <Economics />
      <section className="section">
        <span className="eyebrow">Research ledger</span>
        <h2>Papers &amp; findings</h2>
        <label>
          Search the catalog
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            type="search"
            placeholder="Title, theme or identifier"
          />
        </label>
        <p className="muted">
          {catalog.data &&
            catalog.data.total +
              (catalog.data.total === 1 ? " finding" : " findings") +
              " · awaiting meaning review"}
        </p>
        {catalog.data?.papers.map((p) => (
          <details className="paper" key={p.paper_id}>
            <summary>{p.title}</summary>
            <small>
              {p.year} · {p.theme}
            </small>
            <p>{p.what_changed}</p>
            <p>{p.where_it_breaks}</p>
            <code className="hash">
              {p.source_path} · {p.source_sha256}
            </code>
          </details>
        ))}
      </section>
    </>
  );
}
