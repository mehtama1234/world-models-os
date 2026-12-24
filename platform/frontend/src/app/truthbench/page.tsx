"use client";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import PhysicalFailures from "@/components/PhysicalFailures";
import {
  RadarChart,
  PolarGrid,
  PolarAngleAxis,
  Radar,
  ResponsiveContainer,
  Tooltip,
} from "recharts";
import { S, api, useAction, useRead } from "@/lib/api";
import { Heading, ErrorText, Metric } from "@/components/Shell";
function PhysicalFailurePanel() {
  const receipt = useSearchParams().get("receipt");
  return <PhysicalFailures key={receipt ?? "archive"} receipt={receipt} />;
}
export default function TruthBench() {
  const saved = useRead<S["Report"][]>("/truthbench/runs"),
    act = useAction();
  const [fresh, setReport] = useState<S["Report"]>(),
    [selected, setAdapter] = useState(""),
    [caseIndex, setCaseIndex] = useState(0),
    [chain, setChain] = useState<S["Chain"]>();
  const report = fresh ?? saved.data?.[0],
    row =
      report?.results.find((r) => r.adapter === selected) ?? report?.results[0];
  const trace = row?.traces[caseIndex],
    radar = row?.traces.map((t) => ({
      axis: t.axis.replaceAll("_", " "),
      score: t.score,
      gate: t.threshold,
    }));
  async function certify(adapters?: string[]) {
    const result = await api<S["Report"]>(
      "/truthbench/runs",
      adapters ? { adapters } : {},
    );
    setReport(result);
    setAdapter(result.results[0].adapter);
    setCaseIndex(0);
    setChain(undefined);
  }
  async function repair() {
    if (report && row && trace)
      setChain(
        await api<S["Chain"]>("/flywheel/remediate", {
          run_id: report.run_id,
          adapter: row.adapter,
          axis: trace.axis,
        }),
      );
  }
  return (
    <>
      <Heading section="Product D / Evaluation" title="TruthBench">
        Compare visual appeal with physical consistency and closed-loop decision
        utility.
      </Heading>
      <Suspense fallback={null}><PhysicalFailurePanel /></Suspense>
      <div className="tools">
        <button disabled={act.busy} onClick={() => act.run(() => certify())}>
          Run certification
        </button>
        <button
          className="accent"
          disabled={act.busy}
          onClick={() =>
            act.run(() =>
              certify(["Cosmo_Small_WAM_NoDINO", "Cosmo_Small_WAM"]),
            )
          }
        >
          Run Cosmo DINOv2 vs VAE ablation
        </button>
        <small>Four-axis reference suite</small>
      </div>
      <ErrorText value={act.error || saved.error} />
      {report && row && trace && (
        <>
          {report.proxy_inversion_detected && (
            <p className="alert">
              <strong>Visual-proxy inversion.</strong> Selecting by appearance
              costs {report.proxy_selection_utility_loss_pts} points of
              closed-loop utility.
            </p>
          )}
          <section className="section">
            <h2>Adapter comparison</h2>
            <div className="tablewrap">
              <table>
                <thead>
                  <tr>
                    <th>Adapter</th>
                    <th>Visual</th>
                    <th>Control</th>
                    <th>Physics</th>
                    <th>Geometry</th>
                    <th>Utility</th>
                    <th>Verdict</th>
                  </tr>
                </thead>
                <tbody>
                  {report.results.map((r) => (
                    <tr key={r.adapter}>
                      <td>{r.adapter.replaceAll("_", " ")}</td>
                      <td>{r.visual_proxy}</td>
                      <td>{r.control_purity}</td>
                      <td>{r.physics_conservation}</td>
                      <td>{r.loop_closure_score}</td>
                      <td>{r.closed_loop_utility}</td>
                      <td className={r.certified ? "good" : "bad"}>
                        {r.certified ? "Pass" : "Fail"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <div className="grid2">
            <section className="panel chartbox">
              <h2>Audit profile</h2>
              <label>
                Inspect adapter
                <select
                  value={row.adapter}
                  onChange={(e) => {
                    setAdapter(e.target.value);
                    setCaseIndex(0);
                    setChain(undefined);
                  }}
                >
                  {report.results.map((r) => (
                    <option key={r.adapter}>{r.adapter}</option>
                  ))}
                </select>
              </label>
              <div className="viz">
                <ResponsiveContainer width="100%" height="100%" minWidth={1}>
                  <RadarChart data={radar} outerRadius="58%">
                    <PolarGrid />
                    <PolarAngleAxis dataKey="axis" tick={{ fontSize: 10 }} />
                    <Radar dataKey="gate" stroke="var(--quiet)" fill="transparent" />
                    <Radar
                      dataKey="score"
                      stroke="var(--rust)"
                      fill="var(--rust)"
                      fillOpacity={0.3}
                    />
                    <Tooltip />
                  </RadarChart>
                </ResponsiveContainer>
              </div>
            </section>
            <section className="panel">
              <h2>Failure trace replay</h2>
              <label>
                Probe
                <select
                  value={caseIndex}
                  onChange={(e) => {
                    setCaseIndex(Number(e.target.value));
                    setChain(undefined);
                  }}
                >
                  {row.traces.map((t, i) => (
                    <option key={t.axis} value={i}>
                      {t.axis.replaceAll("_", " ")}
                    </option>
                  ))}
                </select>
              </label>
              <p className="readout">
                {trace.command} · case {trace.case_index + 1}
              </p>
              <p>
                Observed {trace.observed} ·{" "}
                {trace.case_passed ? "case passed" : "case failed"}
              </p>
              <p>
                Axis score {trace.score} / {trace.threshold} required
              </p>
              <button
                className="accent"
                disabled={act.busy || trace.score >= trace.threshold}
                onClick={() => act.run(repair)}
              >
                Run closed-loop flywheel
              </button>
            </section>
          </div>
          {chain && (
            <section className="section">
              <span className="eyebrow">Closed-loop flywheel</span>
              <h2>
                {chain.passed ? "Regression verified" : "Regression failed"}
              </h2>
              <div className="metrics">
                <Metric
                  label="Proposed margin"
                  value={chain.proposed_margin.toFixed(3)}
                />
                <Metric
                  label="Applied margin"
                  value={chain.applied_margin.toFixed(3)}
                />
              </div>
              <p>
                {chain.safety_state} · replay seed {chain.seed}
              </p>
              <details>
                <summary>Linked product evidence</summary>
                <pre>{JSON.stringify(chain, null, 2)}</pre>
              </details>
            </section>
          )}
          <p className="hash">Report SHA-256 · {report.sha256}</p>
        </>
      )}
    </>
  );
}
