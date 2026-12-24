"use client";
import { useState } from "react";
import { ParetoScatterPlot } from "@/components/ParetoScatterPlot";
import { ErrorText, Heading, Metric } from "@/components/Shell";
import { api, useAction } from "@/lib/api";
import { LatencyWaterfallBar } from "@/signal-desk/LatencyWaterfallBar";

interface ArenaCompareRequest {
  gpu_hourly_usd: number;
}

interface ArenaAdapterRow {
  adapter: string;
  visual_proxy: number;
  closed_loop_utility: number;
  control_purity: number;
  physics_conservation: number;
  loop_closure_score: number;
  certified: boolean;
  latency_ms: number;
  cost_per_1000_decisions_usd: number;
  pareto_optimal: boolean;
}

interface ArenaCompareResponse {
  arena_id: string;
  gpu_hourly_usd: number;
  cost_basis: string;
  epistemic_note: string;
  proxy_inversion_detected: boolean;
  proxy_selection_utility_loss_pts: number;
  pareto_frontier_names: string[];
  adapters: ArenaAdapterRow[];
}

function paretoBadgeStyle(paretoOptimal: boolean): React.CSSProperties {
  const base: React.CSSProperties = {
    display: "inline-block",
    padding: "4px 10px",
    fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
    fontWeight: 700,
    letterSpacing: "0.1em",
    fontSize: "12px",
    textTransform: "uppercase",
    overflowWrap: "anywhere",
  };
  if (paretoOptimal) {
    return {
      ...base,
      background: "var(--ink)",
      color: "var(--paper)",
    };
  }
  return {
    ...base,
    background: "var(--sand)",
    color: "var(--mute)",
    border: "1px solid var(--line)",
  };
}

function inversionBadgeStyle(detected: boolean): React.CSSProperties {
  const base: React.CSSProperties = {
    display: "inline-block",
    padding: "4px 10px",
    fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
    fontWeight: 700,
    letterSpacing: "0.1em",
    fontSize: "13px",
    textTransform: "uppercase",
    overflowWrap: "anywhere",
  };
  if (detected) {
    return {
      ...base,
      background: "var(--quiet)",
      color: "var(--paper)",
    };
  }
  return {
    ...base,
    background: "var(--ink)",
    color: "var(--paper)",
  };
}

export default function MultiModelParetoArenaPage() {
  const [gpuHourlyUsd, setGpuHourlyUsd] = useState("3.0");
  const [result, setResult] = useState<ArenaCompareResponse | null>(null);
  const compareAction = useAction();

  function runComparison() {
    const parsedRate = Number(gpuHourlyUsd);
    const rate = Number.isFinite(parsedRate) && parsedRate > 0 ? parsedRate : 3.0;
    void compareAction.run(async () => {
      const payload: ArenaCompareRequest = { gpu_hourly_usd: rate };
      const response = await api<ArenaCompareResponse>("/arena/compare", payload);
      setResult(response);
    });
  }

  return (
    <>
      <Heading
        section="Evaluation & Economics"
        title="Multi-Model Pareto Arena"
      >
        Compare world-model adapters across visual proxy scores, closed-loop
        control utility, latency, and scenario decision cost to expose proxy
        inversion and isolate the Pareto frontier.
      </Heading>

      <div className="alert" role="note" style={{ marginBottom: "18px" }}>
        <strong>Epistemic &amp; cost boundary:</strong> All adapter probes in
        this arena are synthetic reference benchmarks, and dollar figures are{" "}
        <code>SCENARIO_ESTIMATE_NOT_BILLED_COST</code> scenario cost estimates
        derived from the entered GPU hourly rate rather than billed cloud
        invoices or physical cell trials.
      </div>

      <section className="panel" aria-label="Pareto arena controls">
        <h2>Scenario cost parameters</h2>
        <p className="muted">
          Adjust the scenario GPU hourly rate and invoke{" "}
          <code>POST /arena/compare</code> to recompute cost per 1,000 decisions
          and the non-dominated Pareto frontier.
        </p>

        <div className="grid2" style={{ marginTop: "14px" }}>
          <label>
            GPU hourly rate (USD)
            <input
              type="number"
              min="0.1"
              step="0.1"
              value={gpuHourlyUsd}
              onChange={(e) => setGpuHourlyUsd(e.target.value)}
              placeholder="3.0"
            />
          </label>
        </div>

        <div className="tools" style={{ marginTop: "16px" }}>
          <button
            type="button"
            className="accent"
            disabled={compareAction.busy}
            onClick={runComparison}
          >
            Run Pareto comparison
          </button>
        </div>

        <ErrorText value={compareAction.error} />
      </section>

      {!result && (
        <section className="section" aria-label="Arena results placeholder">
          <p className="muted">
            Run a Pareto comparison above to inspect visual proxy vs.
            closed-loop utility inversion, scenario cost per 1,000 decisions,
            and the Pareto-optimal adapter frontier.
          </p>
        </section>
      )}

      {result && (
        <>
          <section className="section" aria-label="Pareto frontier summary">
            <span className="eyebrow">Frontier &amp; Proxy Inversion Summary</span>
            <h2 style={{ marginTop: "4px" }}>Comparison Receipt</h2>

            <div className="metrics">
              <Metric
                label="Pareto-optimal models"
                value={
                  <span data-testid="arena-pareto-count">
                    {result.pareto_frontier_names.length}
                  </span>
                }
              />
              <Metric
                label="Proxy inversion"
                value={
                  <span
                    data-testid="arena-proxy-inversion"
                    style={inversionBadgeStyle(result.proxy_inversion_detected)}
                  >
                    {result.proxy_inversion_detected
                      ? `DETECTED (−${result.proxy_selection_utility_loss_pts.toFixed(1)} pts)`
                      : "NONE DETECTED"}
                  </span>
                }
              />
              <Metric
                label="Cost basis"
                value={
                  <span
                    style={{
                      fontSize: "clamp(13px, 1.5vw, 18px)",
                      overflowWrap: "anywhere",
                    }}
                  >
                    {result.cost_basis || "SCENARIO_ESTIMATE_NOT_BILLED_COST"}
                  </span>
                }
              />
              <Metric
                label="Scenario GPU rate"
                value={`$${result.gpu_hourly_usd.toFixed(2)}/hr`}
              />
            </div>

            {result.epistemic_note && (
              <div className="alert" role="note" style={{ marginBottom: "16px" }}>
                <strong>Arena note:</strong> {result.epistemic_note}
              </div>
            )}

            <div className="panel">
              <h3 style={{ marginTop: 0 }}>
                Adapter Pareto Matrix ({result.adapters.length} adapters)
              </h3>
              <p className="muted" style={{ marginTop: "4px" }}>
                Frontier models:{" "}
                <strong style={{ overflowWrap: "anywhere" }}>
                  {result.pareto_frontier_names.join(", ") || "—"}
                </strong>
              </p>

              {(() => {
                const maxVisualProxy = result.adapters.reduce(
                  (best, row) => Math.max(best, row.visual_proxy),
                  -Infinity,
                );
                return (
                  <ParetoScatterPlot
                    adapters={result.adapters.map((row) => ({
                      name: row.adapter,
                      latency_ms: row.latency_ms,
                      utility: row.closed_loop_utility,
                      visual_proxy: row.visual_proxy,
                      cost_per_1000_decisions_usd:
                        row.cost_per_1000_decisions_usd,
                      on_pareto_frontier: row.pareto_optimal,
                      proxy_inversion:
                        result.proxy_inversion_detected &&
                        !row.pareto_optimal &&
                        row.visual_proxy === maxVisualProxy,
                    }))}
                    paretoNames={result.pareto_frontier_names}
                  />
                );
              })()}

              {(() => {
                const byName = new Map(
                  result.adapters.map((row) => [row.adapter, row]),
                );
                const latentJepa = byName.get("Latent_JEPA_Planner");
                const cosmoSmall = byName.get("Cosmo_Small_WAM");
                const hybrid3d = byName.get("Hybrid_3D_WAM");
                const pixelVideo = byName.get("Pixel_Video_WAM");

                const sortedFast = [...result.adapters].sort(
                  (a, b) => a.latency_ms - b.latency_ms,
                );
                const sortedSlow = [...result.adapters].sort(
                  (a, b) => b.latency_ms - a.latency_ms,
                );

                const fastPrimary = latentJepa ?? sortedFast[0];
                const fastSecondary =
                  cosmoSmall ??
                  (hybrid3d && hybrid3d.adapter !== fastPrimary?.adapter
                    ? hybrid3d
                    : sortedFast[1]);
                const videoPrimary = pixelVideo ?? sortedSlow[0];

                const controlSlaMs = 50;
                const fastStages = [
                  ...(fastPrimary
                    ? [
                        {
                          id: fastPrimary.adapter,
                          label: fastPrimary.adapter,
                          ms: Number(fastPrimary.latency_ms.toFixed(1)),
                          note: `Utility ${fastPrimary.closed_loop_utility.toFixed(1)} · ${fastPrimary.pareto_optimal ? "Pareto-optimal" : "Dominated"}`,
                        },
                      ]
                    : []),
                  ...(fastSecondary &&
                  fastSecondary.adapter !== fastPrimary?.adapter
                    ? [
                        {
                          id: fastSecondary.adapter,
                          label: fastSecondary.adapter,
                          ms: Number(fastSecondary.latency_ms.toFixed(1)),
                          note: `Utility ${fastSecondary.closed_loop_utility.toFixed(1)} · ${fastSecondary.pareto_optimal ? "Pareto-optimal" : "Dominated"}`,
                        },
                      ]
                    : []),
                ];

                const videoStages = videoPrimary
                  ? [
                      {
                        id: videoPrimary.adapter,
                        label: videoPrimary.adapter,
                        ms: Number(videoPrimary.latency_ms.toFixed(1)),
                        note: `Visual proxy ${videoPrimary.visual_proxy.toFixed(1)} vs. utility ${videoPrimary.closed_loop_utility.toFixed(1)} · ${videoPrimary.pareto_optimal ? "Pareto-optimal" : "Dominated"}`,
                      },
                    ]
                  : [];

                const fastTotal = fastStages.reduce((s, st) => s + st.ms, 0);
                const videoTotal = videoStages.reduce((s, st) => s + st.ms, 0);
                const sharedMaxMs = Math.ceil(
                  Math.max(fastTotal, videoTotal, controlSlaMs, 1) * 1.12,
                );

                return (
                  <div
                    data-testid="arena-latency-waterfall"
                    style={{
                      marginTop: "14px",
                      marginBottom: "18px",
                      padding: "14px",
                      background: "var(--paper)",
                      border: "1px solid var(--line)",
                      maxWidth: "100%",
                      boxSizing: "border-box",
                      display: "flex",
                      flexDirection: "column",
                      gap: "18px",
                    }}
                  >
                    <LatencyWaterfallBar
                      title="Real-Time Latent & Control Policy Budget"
                      subtitle="Live /api/v1/arena/compare latencies for compact latent/world-action planners against a 50 ms real-time control loop ceiling (shared millisecond scale)."
                      stages={fastStages}
                      slaMs={controlSlaMs}
                      maxMs={sharedMaxMs}
                      status="illustrative"
                      source={`POST /api/v1/arena/compare (${result.arena_id}) · Synthetic reference probe`}
                    />
                    {videoStages.length > 0 && (
                      <div
                        style={{
                          borderTop: "1px solid var(--line)",
                          paddingTop: "16px",
                        }}
                      >
                        <LatencyWaterfallBar
                          title="Video-Imagination Rollout Latency (Pixel_Video_WAM)"
                          subtitle="Full pixel-space video rollout plotted on the exact same millisecond scale to expose control-loop SLA overrun."
                          stages={videoStages}
                          slaMs={controlSlaMs}
                          maxMs={sharedMaxMs}
                          status="illustrative"
                          source={`POST /api/v1/arena/compare (${result.arena_id}) · Synthetic reference probe`}
                        />
                      </div>
                    )}
                  </div>
                );
              })()}

              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>Adapter</th>
                      <th>Visual Proxy</th>
                      <th>Closed-Loop Utility</th>
                      <th>Latency (ms)</th>
                      <th>Cost / 1k (USD)</th>
                      <th>Pareto</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.adapters.map((row) => (
                      <tr
                        key={row.adapter}
                        data-testid={`arena-row-${row.adapter}`}
                      >
                        <td style={{ overflowWrap: "anywhere" }}>
                          <strong>{row.adapter}</strong>
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          {row.visual_proxy.toFixed(2)}
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          <strong>{row.closed_loop_utility.toFixed(2)}</strong>
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          {row.latency_ms.toFixed(1)}
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          ${row.cost_per_1000_decisions_usd.toFixed(4)}
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          <span style={paretoBadgeStyle(row.pareto_optimal)}>
                            {row.pareto_optimal ? "PARETO" : "DOMINATED"}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        </>
      )}
    </>
  );
}
