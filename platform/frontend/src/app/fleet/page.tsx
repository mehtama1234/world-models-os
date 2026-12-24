"use client";
import { useEffect, useState } from "react";
import { api, useAction } from "@/lib/api";
import { ErrorText, Heading, Metric } from "@/components/Shell";

interface KernelCycleMinimal {
  cycle_id: string;
  chain_sha256: string;
  passport: {
    status: string;
  };
}

interface SiteState {
  site: string;
  task_family: string;
  stage: string;
  active_revision: string;
  status: string;
  last_latency_ms?: number | null;
  last_primary_fault?: string | null;
  rollback_reasons?: string[];
}

interface AcquisitionRecipe {
  site: string;
  task_family: string;
  allocated_pairs: number;
  expected_half_width_reduction: number;
  priority_score: number;
}

interface FleetDeployment {
  deployment_id: string;
  cycle_id: string;
  chain_sha256: string;
  candidate_revision: string;
  incumbent_revision: string;
  current_stage: string;
  fleet_status: string;
  actuators_locked: boolean;
  sites: Record<string, SiteState>;
  auto_acquisition_plan?: {
    plan_id: string;
    recipes: AcquisitionRecipe[];
    guardrails?: string[];
    anti_trap_guardrails?: string[];
  } | null;
  events: Array<{
    type: string;
    sequence: number;
    event_id: string;
    event_sha256: string;
  }>;
  latest_event_id: string | null;
}

interface FleetEventVerification {
  deployment_id: string;
  chain_valid: boolean;
  status: string;
  verified_events: number;
  legacy_events_unverified?: number;
  latest_event_id?: string | null;
  error?: string | null;
}

function badgeStyle(status: string): React.CSSProperties {
  const base: React.CSSProperties = {
    display: "inline-block",
    padding: "4px 10px",
    fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
    fontWeight: 700,
    letterSpacing: "0.1em",
    fontSize: "13px",
  };
  if (
    status === "ACTIVE" ||
    status === "HEALTHY" ||
    status === "COMPLETED" ||
    status === "FLEET_100"
  ) {
    return { ...base, background: "var(--ink)", color: "var(--paper)" };
  }
  if (status === "SHADOW" || status === "CANARY_10" || status === "CANARY_50") {
    return { ...base, background: "var(--quiet)", color: "var(--paper)" };
  }
  return {
    ...base,
    background: "var(--ink)",
    color: "var(--rust-wash)",
    border: "1px solid var(--rust)",
  };
}

function shortHash(value: string, length = 12): string {
  if (!value) return "—";
  return value.length > length ? `${value.slice(0, length)}…` : value;
}

function parseRecoveryEpisodes(value: string, label: string): unknown[] {
  let parsed: unknown;
  try {
    parsed = JSON.parse(value);
  } catch {
    throw new Error(`${label} episodes must be valid JSON.`);
  }
  if (!Array.isArray(parsed)) {
    throw new Error(`${label} episodes must be a JSON array.`);
  }
  return parsed;
}

export default function FleetRolloutPage() {
  const [deployment, setDeployment] = useState<FleetDeployment | null>(null);
  const [eventVerification, setEventVerification] = useState<FleetEventVerification | null>(null);
  const [gateRejection, setGateRejection] = useState<string>("");
  const launchAction = useAction();
  const gateAction = useAction();
  const promoteAction = useAction();
  const driftAction = useAction();
  const recoveryAction = useAction();
  const [trainManifest, setTrainManifest] = useState("[]");
  const [validationManifest, setValidationManifest] = useState("[]");
  const [physicalCertificateId, setPhysicalCertificateId] = useState("");
  const deploymentId = deployment?.deployment_id;
  const latestEventId = deployment?.latest_event_id;

  useEffect(() => {
    if (!deploymentId) {
      setEventVerification(null);
      return;
    }
    let current = true;
    setEventVerification({
      deployment_id: deploymentId,
      chain_valid: false,
      status: "CHECKING",
      verified_events: 0,
    });
    void api<FleetEventVerification>(
      `/fleet/deployments/${encodeURIComponent(deploymentId)}/verify-events`,
    ).then((result) => {
      if (current) setEventVerification(result);
    }).catch((error: unknown) => {
      if (!current) return;
      setEventVerification({
        deployment_id: deploymentId,
        chain_valid: false,
        status: "UNAVAILABLE",
        verified_events: 0,
        error: error instanceof Error ? error.message : String(error),
      });
    });
    return () => { current = false; };
  }, [deploymentId, latestEventId]);

  function testBlockedGate() {
    setGateRejection("");
    void gateAction.run(async () => {
      const blockedCycle = await api<KernelCycleMinimal>("/kernel/cycle", {
        scenario: "fleet-blocked-gate-check",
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
      });
      try {
        await api<FleetDeployment>("/fleet/deployments", {
          cycle_id: blockedCycle.cycle_id,
          candidate_revision: "cosmo-no-dino-leaked",
          incumbent_revision: "cosmo-52m-incumbent-v3",
          sites: ["berkeley_cell_a", "external_warehouse_b", "austin_cell_c"],
        });
        setGateRejection("Unexpectedly allowed blocked passport.");
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        setGateRejection(
          `Zero-trust fleet gate rejected cycle ${blockedCycle.cycle_id}: ${msg}`,
        );
      }
    });
  }

  function launchCertifiedRollout() {
    void launchAction.run(async () => {
      const nonce = Date.now();
      const certifiedCycle = await api<KernelCycleMinimal>("/kernel/cycle", {
        scenario: `fleet-certified-rollout-${nonce}`,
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
      });
      const created = await api<FleetDeployment>("/fleet/deployments", {
        cycle_id: certifiedCycle.cycle_id,
        candidate_revision: `hybrid-3d-wam-v4-${nonce}`,
        incumbent_revision: "cosmo-52m-incumbent-v3",
        sites: ["berkeley_cell_a", "external_warehouse_b", "austin_cell_c"],
      });
      setDeployment(created);
    });
  }

  function promoteNextStage() {
    if (!deployment) return;
    void promoteAction.run(async () => {
      const updated = await api<FleetDeployment>(
        `/fleet/deployments/${encodeURIComponent(deployment.deployment_id)}/promote`,
        {},
      );
      setDeployment(updated);
    });
  }

  function injectSiteBDrift() {
    if (!deployment) return;
    void driftAction.run(async () => {
      const updated = await api<FleetDeployment>(
        `/fleet/deployments/${encodeURIComponent(deployment.deployment_id)}/telemetry`,
        {
          site: "external_warehouse_b",
          latency_ms: 235.0,
          shield_intervened_count: 4,
          total_ticks: 10,
          setup_shift: 0.1,
          dynamics_shift: 0.72,
          horizon_steps: 45,
          observed_pairs: 10,
          failures: 4,
          task_family: "bin_picking",
        },
      );
      setDeployment(updated);
    });
  }

  const busy =
    launchAction.busy ||
    gateAction.busy ||
    promoteAction.busy ||
    driftAction.busy || recoveryAction.busy;
  const recoveryBusy = recoveryAction.busy;
  const siteList = deployment ? Object.values(deployment.sites) : [];
  const autoPlan = deployment?.auto_acquisition_plan ?? null;
  const guardrails =
    autoPlan?.guardrails ?? autoPlan?.anti_trap_guardrails ?? [];
  const haltedSite = siteList.find(s => s.status === "ROLLED_BACK");

  function resumeRolledBackSite() {
    if (!deployment || !haltedSite) return;
    void recoveryAction.run(async () => {
      const trainEpisodes = parseRecoveryEpisodes(trainManifest, "Training");
      const validationEpisodes = parseRecoveryEpisodes(validationManifest, "Validation");
      const updated = await api<FleetDeployment>(
        `/fleet/deployments/${encodeURIComponent(deployment.deployment_id)}/resume`,
        { site: haltedSite.site, task_family: haltedSite.task_family,
          train_episodes: trainEpisodes, val_episodes: validationEpisodes,
          planned_steps: 4800, target_steps_per_demo: 2400,
          physical_certificate_id: physicalCertificateId },
      );
      setDeployment(updated);
    });
  }

  return (
    <>
      <Heading
        section="WorldOS v4 / Fleet Governance"
        title="Multi-site fleet rollout & auto-rollback"
      >
        Gate physical fleet promotions on verified World Kernel passports
        (SHADOW → CANARY_10 → CANARY_50 → FLEET_100), stream live per-site
        residual &amp; AA203 shield telemetry, and automatically roll back
        drifting cells into targeted data acquisition.
      </Heading>

      <section className="panel" aria-label="Fleet rollout controls">
        <h2>Zero-trust rollout controls</h2>
        <p className="muted">
          Only a <code>chain_valid=true</code> + <code>ISSUED</code> World
          Kernel cycle can unlock progressive actuator rollout across cells.
        </p>
        <div className="tools">
          <button
            type="button"
            className="accent"
            disabled={busy}
            onClick={launchCertifiedRollout}
          >
            Launch certified fleet rollout
          </button>
          <button type="button" disabled={busy} onClick={testBlockedGate}>
            Test zero-trust blocked gate
          </button>
        </div>

        <ErrorText
          value={
            launchAction.error ||
            gateAction.error ||
            promoteAction.error ||
            driftAction.error
          }
        />

        {gateRejection && (
          <div
            className="alert"
            data-testid="fleet-gate-rejection"
            style={{ marginTop: "12px", overflowWrap: "anywhere" }}
          >
            <strong>Gate enforcement active:</strong> {gateRejection}
          </div>
        )}
      </section>

      {!deployment && (
        <section className="section" aria-label="Fleet placeholder">
          <p className="muted">
            Launch a certified fleet rollout above to inspect progressive stage
            promotion across 3 cells and test live physics-triggered
            auto-rollback.
          </p>
        </section>
      )}

      {deployment && (
        <section className="section" aria-label="Active fleet deployment">
          <div
            className="tools"
            style={{ justifyContent: "space-between", marginBottom: "16px" }}
          >
            <div className="tools" style={{ margin: 0 }}>
              <span
                data-testid="fleet-status"
                style={badgeStyle(deployment.fleet_status)}
              >
                {deployment.fleet_status}
              </span>
              <span
                data-testid="fleet-stage"
                style={badgeStyle(deployment.current_stage)}
              >
                {deployment.current_stage}
              </span>
            </div>
            <div className="tools" style={{ margin: 0 }}>
              <button
                type="button"
                className="accent"
                disabled={
                  busy ||
                  deployment.fleet_status !== "ACTIVE" ||
                  deployment.actuators_locked
                }
                onClick={promoteNextStage}
              >
                Promote next stage
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={injectSiteBDrift}
              >
                Inject Site B drift &amp; latency breach
              </button>
            </div>
          </div>

          <div className="metrics">
            <Metric label="Fleet status" value={deployment.fleet_status} />
            <Metric label="Current stage" value={deployment.current_stage} />
            <Metric
              label="Candidate revision"
              value={
                <span className="hash" style={{ overflowWrap: "anywhere", fontSize: "14px" }}>
                  {deployment.candidate_revision}
                </span>
              }
            />
            <Metric
              label="Linked cycle SHA-256"
              value={<code>{shortHash(deployment.chain_sha256, 12)}</code>}
            />
          </div>

          <section
            className="panel"
            aria-label="Fleet event integrity"
            data-testid="fleet-event-integrity"
          >
            <h2>Fleet event integrity</h2>
            <p>
              <strong>{eventVerification?.status ?? "CHECKING"}</strong>
              {eventVerification?.chain_valid
                ? ` · ${eventVerification.verified_events} immutable events verified${eventVerification.legacy_events_unverified ? `; ${eventVerification.legacy_events_unverified} earlier events remain unverified` : ""}`
                : eventVerification?.error
                  ? ` · ${eventVerification.error}`
                  : " · Verifying persisted event artifacts and sequence links"}
            </p>
          </section>

          <section className="panel" aria-label="Multi-site cell status">
            <h2>Multi-site cell status</h2>
            <div className="tablewrap">
              <table>
                <thead>
                  <tr>
                    <th>Site</th>
                    <th>Stage</th>
                    <th>Active revision</th>
                    <th>Status</th>
                    <th>Last latency</th>
                    <th>Primary fault</th>
                  </tr>
                </thead>
                <tbody>
                  {siteList.map((s) => (
                    <tr key={s.site} data-testid={`site-row-${s.site}`}>
                      <td>
                        <strong>{s.site}</strong>
                      </td>
                      <td>
                        <code>{s.stage}</code>
                      </td>
                      <td>
                        <code>{s.active_revision}</code>
                      </td>
                      <td>
                        <span style={badgeStyle(s.status)}>{s.status}</span>
                      </td>
                      <td>
                        {s.last_latency_ms != null
                          ? `${s.last_latency_ms.toFixed(1)} ms`
                          : "—"}
                      </td>
                      <td>
                        <code>{s.last_primary_fault ?? "nominal"}</code>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {autoPlan && (
            <section
              className="panel"
              data-testid="fleet-auto-acquisition"
              aria-label="Auto-spawned acquisition recipe"
              style={{ marginTop: "18px" }}
            >
              <h2>Auto-spawned Active Data Acquisition Recipe</h2>
              <p className="muted">
                Triggered automatically by site rollback (plan{" "}
                <code className="hash">{autoPlan.plan_id}</code>). Collect fresh
                physical pairs in the highest-priority stratum before retrying
                certification:
              </p>
              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>Site</th>
                      <th>Task family</th>
                      <th>Allocated pairs</th>
                      <th>Wilson Δ</th>
                      <th>Priority</th>
                    </tr>
                  </thead>
                  <tbody>
                    {autoPlan.recipes.map((r, idx) => (
                      <tr key={`${r.site}-${r.task_family}-${idx}`}>
                        <td>
                          <strong>{r.site}</strong>
                        </td>
                        <td>{r.task_family}</td>
                        <td>{r.allocated_pairs}</td>
                        <td>{r.expected_half_width_reduction.toFixed(3)}</td>
                        <td>{r.priority_score.toFixed(2)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {guardrails.length > 0 && (
                <ul style={{ margin: "12px 0 0", paddingLeft: "18px" }}>
                  {guardrails.map((g) => (
                    <li key={g}>{g}</li>
                  ))}
                </ul>
              )}
            </section>
          )}
          {haltedSite && (
            <section className="panel" aria-label="Rollback recovery" style={{ marginTop: "18px" }}>
              <h2>Re-certify and resume {haltedSite.site}</h2>
              <p className="muted">Submit fresh physical episode manifests for {haltedSite.task_family} and the sealed picking decision receipt for this candidate and site. Each episode needs an ID, source hash, and physical run reference already included in that receipt. Train and validation sources must be disjoint; 2,400 steps per unique training demo are required.</p>
              <label>Sealed physical certificate ID<input value={physicalCertificateId} onChange={e=>setPhysicalCertificateId(e.target.value)} /></label>
              <label>Training episodes (JSON)<textarea rows={5} value={trainManifest} onChange={e=>setTrainManifest(e.target.value)} /></label>
              <label>Validation episodes (JSON)<textarea rows={4} value={validationManifest} onChange={e=>setValidationManifest(e.target.value)} /></label>
              <ErrorText value={recoveryAction.error} />
              <button className="accent" disabled={recoveryBusy||!physicalCertificateId} onClick={resumeRolledBackSite}>Run fresh kernel cycle and resume in shadow</button>
            </section>
          )}
        </section>
      )}
    </>
  );
}
