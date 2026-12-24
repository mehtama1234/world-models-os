"use client";
import { useState } from "react";
import { ErrorText, Heading, Metric } from "@/components/Shell";
import { api, useAction } from "@/lib/api";

interface EpisodeLineageInput {
  episode_id: string;
  source_episode_hash: string;
}

interface KernelCycleRequest {
  adapter: string;
  use_dino: boolean;
  setup_shift: number;
  train_episodes: EpisodeLineageInput[];
  val_episodes: EpisodeLineageInput[];
  physical_certificate_state: "RELEASE" | "UNRESOLVED" | "HOLD";
  field_frame_registered: boolean;
}

interface KernelGateEntry {
  passed: boolean;
  detail: string;
  [key: string]: unknown;
}

interface AcquisitionRecipe {
  site: string;
  task_family: string;
  allocated_pairs: number;
  expected_half_width_reduction: number;
  priority_score: number;
}

interface KernelStage {
  stage: string;
  artifact_id: string;
  sha256: string;
}

interface KernelCycleResponse {
  cycle_id: string;
  chain_sha256: string;
  passport: {
    passport_id: string;
    status: "ISSUED" | "BLOCKED" | "INSUFFICIENT_FIELD_SUPPORT" | string;
    deployment_generalization:
      | "BOUNDED_TO_REGISTERED_FRAME"
      | "UNKNOWN"
      | string;
    passport_sha256: string;
    blocking_reasons: string[];
    gates: Record<string, KernelGateEntry>;
  };
  residual: {
    audit_id: string;
    sha256: string;
    primary_fault: string;
    final_dream_vs_sim_err: number;
    recommendation: string;
  };
  truthbench: {
    run_id: string;
    sha256: string;
    proxy_inversion_detected: boolean;
  };
  wam_tick: {
    tick_id: string;
    sha256: string;
    latency_ms: number;
    shield_intervened: boolean;
    sla_ok: boolean;
  };
  lineage: {
    lineage_id: string;
    sha256: string;
    passed: boolean;
    leaked_source_hashes: string[];
    undertrained_risk: boolean;
  };
  acquisition: {
    plan_id: string;
    sha256: string;
    recipes: AcquisitionRecipe[];
    guardrails: string[];
  };
  stages: KernelStage[];
}

interface VerifyChainResponse {
  cycle_id: string;
  chain_valid: boolean;
  expected_chain_sha256: string;
  recomputed_chain_sha256: string;
  verified_stages: string[];
}

interface PresetScenario {
  id: string;
  buttonLabel: string;
  summary: string;
  expectedOutcome: string;
  payload: KernelCycleRequest;
}

const PRESETS: PresetScenario[] = [
  {
    id: "blocked-vae-leak",
    buttonLabel: "Run blocked VAE + leak scenario",
    summary:
      "Cosmo_Small_WAM_NoDINO (use_dino=false, setup_shift=0.6) with leaked train/val source_episode_hash ep-001.",
    expectedOutcome: "BLOCKED",
    payload: {
      adapter: "Cosmo_Small_WAM_NoDINO",
      use_dino: false,
      setup_shift: 0.6,
      train_episodes: [
        { episode_id: "train-001", source_episode_hash: "ep-001" },
        { episode_id: "train-002", source_episode_hash: "ep-002" },
      ],
      val_episodes: [
        { episode_id: "val-001", source_episode_hash: "ep-001" },
        { episode_id: "val-002", source_episode_hash: "ep-003" },
      ],
      physical_certificate_state: "RELEASE",
      field_frame_registered: true,
    },
  },
  {
    id: "unframed-field",
    buttonLabel: "Run unframed field scenario",
    summary:
      "Hybrid_3D_WAM (use_dino=true) with clean lineage, RELEASE certificate, and unregistered deployment field frame.",
    expectedOutcome: "INSUFFICIENT_FIELD_SUPPORT",
    payload: {
      adapter: "Hybrid_3D_WAM",
      use_dino: true,
      setup_shift: 0.0,
      train_episodes: [
        { episode_id: "train-101", source_episode_hash: "ep-101" },
        { episode_id: "train-102", source_episode_hash: "ep-102" },
      ],
      val_episodes: [
        { episode_id: "val-201", source_episode_hash: "ep-201" },
        { episode_id: "val-202", source_episode_hash: "ep-202" },
      ],
      physical_certificate_state: "RELEASE",
      field_frame_registered: false,
    },
  },
  {
    id: "certified-release",
    buttonLabel: "Run certified release scenario",
    summary:
      "Hybrid_3D_WAM (use_dino=true) with clean lineage, RELEASE certificate, and registered deployment field frame.",
    expectedOutcome: "ISSUED",
    payload: {
      adapter: "Hybrid_3D_WAM",
      use_dino: true,
      setup_shift: 0.0,
      train_episodes: [
        { episode_id: "train-301", source_episode_hash: "ep-301" },
        { episode_id: "train-302", source_episode_hash: "ep-302" },
      ],
      val_episodes: [
        { episode_id: "val-401", source_episode_hash: "ep-401" },
        { episode_id: "val-402", source_episode_hash: "ep-402" },
      ],
      physical_certificate_state: "RELEASE",
      field_frame_registered: true,
    },
  },
];

const STAGE_LABELS: Record<string, string> = {
  residual: "Residual Audit",
  residual_audit: "Residual Audit",
  truthbench: "TruthBench",
  wam_tick: "WAM Shield Tick",
  wam_shield_tick: "WAM Shield Tick",
  lineage: "Lineage Anti-Leak",
  lineage_anti_leak: "Lineage Anti-Leak",
  acquisition: "Active Acquisition Plan",
  acquisition_plan: "Active Acquisition Plan",
  passport: "Release Passport",
  release_passport: "Release Passport",
};

function formatStageName(stage: string): string {
  const key = stage.toLowerCase();
  return STAGE_LABELS[key] ?? stage.replaceAll("_", " ");
}

function shortHash(value: string, length = 12): string {
  if (!value) return "—";
  return value.length > length ? `${value.slice(0, length)}…` : value;
}

function statusBadgeStyle(status: string): React.CSSProperties {
  const base: React.CSSProperties = {
    display: "inline-block",
    padding: "4px 10px",
    fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
    fontWeight: 700,
    letterSpacing: "0.1em",
    fontSize: "13px",
  };
  if (status === "ISSUED" || status === "CHAIN_VERIFIED") {
    return {
      ...base,
      background: "var(--ink)",
      color: "var(--paper)",
    };
  }
  if (status === "INSUFFICIENT_FIELD_SUPPORT") {
    return {
      ...base,
      background: "var(--quiet)",
      color: "var(--paper)",
    };
  }
  return {
    ...base,
    background: "var(--ink)",
    color: "var(--rust-wash)",
    border: "1px solid var(--rust)",
  };
}

export default function KernelCockpitPage() {
  const [activePreset, setActivePreset] = useState<PresetScenario | null>(null);
  const [cycle, setCycle] = useState<KernelCycleResponse | null>(null);
  const [verification, setVerification] = useState<VerifyChainResponse | null>(
    null,
  );
  const cycleAction = useAction();
  const verifyAction = useAction();

  function runPreset(preset: PresetScenario) {
    setActivePreset(preset);
    setVerification(null);
    void cycleAction.run(async () => {
      const result = await api<KernelCycleResponse>(
        "/kernel/cycle",
        preset.payload,
      );
      setCycle(result);
    });
  }

  function verifyChain() {
    if (!cycle) return;
    void verifyAction.run(async () => {
      const result = await api<VerifyChainResponse>(
        `/kernel/verify-chain/${encodeURIComponent(cycle.cycle_id)}`,
        {},
      );
      setVerification(result);
    });
  }

  function downloadEvidenceBundle() {
    if (!cycle) return;
    const bundle = {
      cycle,
      verification,
    };
    const blob = new Blob([JSON.stringify(bundle, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${cycle.cycle_id}-evidence-bundle.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  const stageRows: KernelStage[] = cycle
    ? cycle.stages && cycle.stages.length > 0
      ? cycle.stages
      : [
          {
            stage: "residual",
            artifact_id: cycle.residual.audit_id,
            sha256: cycle.residual.sha256,
          },
          {
            stage: "truthbench",
            artifact_id: cycle.truthbench.run_id,
            sha256: cycle.truthbench.sha256,
          },
          {
            stage: "wam_tick",
            artifact_id: cycle.wam_tick.tick_id,
            sha256: cycle.wam_tick.sha256,
          },
          {
            stage: "lineage",
            artifact_id: cycle.lineage.lineage_id,
            sha256: cycle.lineage.sha256,
          },
          {
            stage: "acquisition",
            artifact_id: cycle.acquisition.plan_id,
            sha256: cycle.acquisition.sha256,
          },
          {
            stage: "passport",
            artifact_id: cycle.passport.passport_id,
            sha256: cycle.passport.passport_sha256,
          },
        ]
    : [];

  const topRecipe =
    cycle && cycle.acquisition.recipes.length > 0
      ? cycle.acquisition.recipes[0]
      : null;

  return (
    <>
      <Heading section="Autonomous World Kernel" title="World Kernel Cockpit">
        Execute a deterministic five-stage evidence chain linking Residual
        Audit, TruthBench, WAM Shield Tick, Lineage Anti-Leak, Active
        Acquisition Planning, and Zero-Trust Physical Release Passport into a
        single verifiable SHA-256 receipt.
      </Heading>

      <section className="panel" aria-label="Kernel scenario presets">
        <h2>One-click kernel scenarios</h2>
        <p className="muted">
          Select a verification preset to execute{" "}
          <code>POST /kernel/cycle</code> and inspect the resulting
          cryptographically chained artifacts.
        </p>
        <div className="tools">
          {PRESETS.map((preset) => (
            <button
              key={preset.id}
              type="button"
              className={
                preset.id === "certified-release" ? "accent" : undefined
              }
              disabled={cycleAction.busy}
              onClick={() => runPreset(preset)}
            >
              {preset.buttonLabel}
            </button>
          ))}
        </div>

        {activePreset && (
          <p className="muted" style={{ marginTop: "10px", fontSize: "13px" }}>
            <strong>Active preset:</strong> {activePreset.summary}
          </p>
        )}
        <ErrorText value={cycleAction.error} />
      </section>

      {!cycle && (
        <section className="section" aria-label="Kernel output placeholder">
          <p className="muted">
            Run one of the presets above to generate a live 5-stage evidence
            chain, inspect linked SHA-256 digests, and verify chain integrity.
          </p>
        </section>
      )}

      {cycle && (
        <section className="section" aria-label="Kernel cycle evidence chain">
          <div
            className="tools"
            style={{ justifyContent: "space-between", marginBottom: "16px" }}
          >
            <div className="tools" style={{ margin: 0 }}>
              <span
                data-testid="kernel-passport-status"
                style={statusBadgeStyle(cycle.passport.status)}
              >
                {cycle.passport.status}
              </span>
              {verification && (
                <span
                  data-testid="chain-verified-badge"
                  style={statusBadgeStyle(
                    verification.chain_valid
                      ? "CHAIN_VERIFIED"
                      : "CHAIN_MISMATCH",
                  )}
                >
                  {verification.chain_valid
                    ? "CHAIN_VERIFIED"
                    : "CHAIN_MISMATCH"}
                </span>
              )}
            </div>

            <div className="tools" style={{ margin: 0 }}>
              <button
                type="button"
                className="accent"
                disabled={verifyAction.busy}
                onClick={verifyChain}
              >
                Verify chain integrity
              </button>
              <button type="button" onClick={downloadEvidenceBundle}>
                Download evidence bundle
              </button>
            </div>
          </div>

          <ErrorText value={verifyAction.error} />

          <div className="metrics">
            <Metric label="Passport status" value={cycle.passport.status} />
            <Metric
              label="Deployment generalization"
              value={
                <span
                  data-testid="kernel-deployment-generalization"
                  style={{ fontSize: "clamp(16px, 2vw, 24px)" }}
                >
                  {cycle.passport.deployment_generalization}
                </span>
              }
            />
            <Metric
              label="Primary fault"
              value={
                <span data-testid="kernel-primary-fault">
                  {cycle.residual.primary_fault}
                </span>
              }
            />
            <Metric
              label="Chain SHA-256"
              value={
                <code style={{ fontSize: "15px" }}>
                  {shortHash(cycle.chain_sha256, 12)}
                </code>
              }
            />
          </div>

          <div className="readout">
            <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
              Cycle ID
            </small>
            <p className="hash" style={{ margin: "4px 0 12px" }}>
              <code data-testid="kernel-cycle-id">{cycle.cycle_id}</code>
            </p>

            <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
              Full Chain SHA-256
            </small>
            <p className="hash" style={{ margin: "4px 0 0" }}>
              <code data-testid="kernel-chain-sha256">{cycle.chain_sha256}</code>
            </p>

            {verification && (
              <div style={{ marginTop: "12px", paddingTop: "12px", borderTop: "1px solid var(--espresso)" }}>
                <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                  Recomputed Chain SHA-256 ({verification.verified_stages.length}{" "}
                  stages verified)
                </small>
                <p className="hash" style={{ margin: "4px 0 0" }}>
                  <code>{verification.recomputed_chain_sha256}</code>
                </p>
              </div>
            )}
          </div>

          {cycle.passport.blocking_reasons.length > 0 && (
            <div className="alert" style={{ marginBottom: "18px" }}>
              <small style={{ display: "block", marginBottom: "6px" }}>
                Passport blocking &amp; field-support reasons
              </small>
              <ul style={{ margin: 0, paddingLeft: "18px" }}>
                {cycle.passport.blocking_reasons.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="grid2">
            <section className="panel" aria-label="Evidence stage chain">
              <h2>Linked artifact chain</h2>
              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>Stage</th>
                      <th>Artifact ID</th>
                      <th>SHA-256 prefix</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stageRows.map((row) => (
                      <tr key={`${row.stage}-${row.artifact_id}`}>
                        <td>
                          <strong>{formatStageName(row.stage)}</strong>
                        </td>
                        <td className="hash">
                          <code>{row.artifact_id}</code>
                        </td>
                        <td className="mono">
                          <code title={row.sha256}>
                            {shortHash(row.sha256, 12)}
                          </code>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <h3 style={{ marginTop: "18px" }}>Stage telemetry summary</h3>
              <div className="tablewrap">
                <table>
                  <tbody>
                    <tr>
                      <th>Residual dream-vs-sim err</th>
                      <td>
                        <code>
                          {cycle.residual.final_dream_vs_sim_err.toFixed(4)}
                        </code>{" "}
                        — {cycle.residual.recommendation}
                      </td>
                    </tr>
                    <tr>
                      <th>TruthBench proxy inversion</th>
                      <td
                        className={
                          cycle.truthbench.proxy_inversion_detected
                            ? "bad"
                            : "good"
                        }
                      >
                        <strong>
                          {cycle.truthbench.proxy_inversion_detected
                            ? "DETECTED"
                            : "CLEAR"}
                        </strong>
                      </td>
                    </tr>
                    <tr>
                      <th>WAM shield tick</th>
                      <td className={cycle.wam_tick.sla_ok ? "good" : "bad"}>
                        <code>{cycle.wam_tick.latency_ms.toFixed(1)} ms</code> ·{" "}
                        {cycle.wam_tick.sla_ok ? "SLA OK" : "SLA BREACH"} ·{" "}
                        {cycle.wam_tick.shield_intervened
                          ? "Shield intervened"
                          : "Nominal pass-through"}
                      </td>
                    </tr>
                    <tr>
                      <th>Lineage anti-leak</th>
                      <td className={cycle.lineage.passed ? "good" : "bad"}>
                        <strong>
                          {cycle.lineage.passed ? "PASS" : "LEAK DETECTED"}
                        </strong>
                        {cycle.lineage.leaked_source_hashes.length > 0 && (
                          <span>
                            {" "}
                            (
                            <code>
                              {cycle.lineage.leaked_source_hashes.join(", ")}
                            </code>
                            )
                          </span>
                        )}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>

            <section className="panel" aria-label="Active acquisition plan">
              <h2>Active acquisition &amp; guardrails</h2>
              {topRecipe ? (
                <>
                  <p className="muted" style={{ marginTop: 0 }}>
                    Top recommended pair allocation from plan{" "}
                    <code className="hash">{cycle.acquisition.plan_id}</code>:
                  </p>
                  <div className="metrics" style={{ marginBottom: "14px" }}>
                    <Metric label="Site" value={topRecipe.site} />
                    <Metric
                      label="Allocated pairs"
                      value={topRecipe.allocated_pairs}
                    />
                    <Metric
                      label="Priority score"
                      value={topRecipe.priority_score.toFixed(2)}
                    />
                  </div>
                  <div className="tablewrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Site</th>
                          <th>Task family</th>
                          <th>Pairs</th>
                          <th>Half-width Δ</th>
                          <th>Priority</th>
                        </tr>
                      </thead>
                      <tbody>
                        {cycle.acquisition.recipes.map((recipe, idx) => (
                          <tr
                            key={`${recipe.site}-${recipe.task_family}-${idx}`}
                          >
                            <td>{recipe.site}</td>
                            <td>{recipe.task_family}</td>
                            <td>{recipe.allocated_pairs}</td>
                            <td>
                              {recipe.expected_half_width_reduction.toFixed(3)}
                            </td>
                            <td>{recipe.priority_score.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : (
                <p className="muted">
                  No additional acquisition pairs recommended for this cycle.
                </p>
              )}

              <h3 style={{ marginTop: "18px" }}>Anti-trap guardrails</h3>
              {cycle.acquisition.guardrails.length > 0 ? (
                <ul style={{ margin: "8px 0 0", paddingLeft: "18px" }}>
                  {cycle.acquisition.guardrails.map((guardrail) => (
                    <li key={guardrail} style={{ marginBottom: "6px" }}>
                      {guardrail}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="muted">No active guardrails reported.</p>
              )}
            </section>
          </div>
        </section>
      )}
    </>
  );
}
