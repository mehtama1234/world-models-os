"use client";
import { useState } from "react";
import { ErrorText, Heading, Metric } from "@/components/Shell";
import { api, useAction } from "@/lib/api";
import { EvidenceKindMatrix } from "@/signal-desk/EvidenceKindMatrix";
import { FalsifierGauge } from "@/signal-desk/FalsifierGauge";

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

interface KernelCycleMinimalResponse {
  cycle_id: string;
  chain_sha256: string;
}

interface DossierBuildRequest {
  cycle_id: string;
  job_label: string;
  policy_revision: string;
}

interface EpistemicBoundaries {
  synthetic_tests_are_not_physical_validation: boolean;
  chain_integrity_is_not_meaning_approval: boolean;
  software_readiness_is_not_field_readiness: boolean;
  assertions_authenticated: boolean;
}

interface SoftwareReadiness {
  database_dialect: string;
  adapter_count: number;
  software_readiness_is_not_field_readiness: boolean;
}

interface TechnicalEvidence {
  cycle_id?: string | null;
  chain_valid?: boolean | null;
  chain_sha256?: string | null;
  passport_status: string;
  deployment_generalization: string;
  primary_fault?: string | null;
  fleet_deployment_id?: string | null;
  fleet_status: string;
  current_stage?: string | null;
}

interface HumanMeaningReview {
  findings_ledger_review_status: string;
  findings_ledger_claims_allowed: boolean;
  findings_ledger_paper_count: number;
  recent_review_count: number;
  latest_review_decision?: string | null;
}

interface ExternalValidationGate {
  gate_id: string;
  label: string;
  status: string;
  required_external_input: string;
}

interface DecisionDossierResponse {
  dossier_id: string;
  dossier_sha256: string;
  schema_version: string;
  job_label: string;
  policy_revision: string;
  epistemic_boundaries: EpistemicBoundaries;
  software_readiness: SoftwareReadiness;
  technical_evidence: TechnicalEvidence;
  human_meaning_review: HumanMeaningReview;
  external_validation_boundary: ExternalValidationGate[];
}

const CERTIFIED_CYCLE_PAYLOAD: KernelCycleRequest = {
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
};

function badgeStyle(status: string): React.CSSProperties {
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
  if (status === "ISSUED" || status === "VERIFIED" || status === "PASS") {
    return {
      ...base,
      background: "var(--ink)",
      color: "var(--paper)",
    };
  }
  if (status === "NOT_RUN" || status === "INSUFFICIENT_FIELD_SUPPORT") {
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

function shortDigest(value?: string | null, length = 12): string {
  if (!value) return "—";
  return value.length > length ? `${value.slice(0, length)}…` : value;
}

export default function DecisionDossierPage() {
  const [jobLabel, setJobLabel] = useState("bin-picking-cell-default");
  const [policyRevision, setPolicyRevision] = useState("hybrid-3d-wam-v5");
  const [dossier, setDossier] = useState<DecisionDossierResponse | null>(null);
  const buildAction = useAction();

  function buildDossier() {
    void buildAction.run(async () => {
      const cycle = await api<KernelCycleMinimalResponse>(
        "/kernel/cycle",
        CERTIFIED_CYCLE_PAYLOAD,
      );
      const payload: DossierBuildRequest = {
        cycle_id: cycle.cycle_id,
        job_label: jobLabel.trim() || "bin-picking-cell-default",
        policy_revision: policyRevision.trim() || "hybrid-3d-wam-v5",
      };
      const built = await api<DecisionDossierResponse>(
        "/dossier/build",
        payload,
      );
      setDossier(built);
    });
  }

  function downloadDossierJson() {
    if (!dossier) return;
    const blob = new Blob([JSON.stringify(dossier, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${dossier.dossier_id}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  const verifyCommand = dossier
    ? `python3 deploy/releases/verify_dossier.py ${dossier.dossier_id}.json`
    : "python3 deploy/releases/verify_dossier.py <file.json>";

  return (
    <>
      <Heading
        section="Governance & Verification"
        title="Decision Dossier Cockpit"
      >
        Assemble a tamper-evident, offline-verifiable decision dossier uniting
        software readiness, cryptographic technical evidence, human meaning
        review posture, and the six external validation gates required before
        any field deployment claim.
      </Heading>

      <section className="panel" aria-label="Decision dossier builder">
        <h2>Build live decision dossier</h2>
        <p className="muted">
          Runs a certified <code>POST /kernel/cycle</code> with{" "}
          <code>Hybrid_3D_WAM</code>, clean train/validation lineage, and a
          registered field frame, then seals the dossier via{" "}
          <code>POST /dossier/build</code>.
        </p>

        <div className="grid2" style={{ marginTop: "14px" }}>
          <label>
            Job label
            <input
              type="text"
              value={jobLabel}
              onChange={(e) => setJobLabel(e.target.value)}
              placeholder="bin-picking-cell-default"
            />
          </label>
          <label>
            Policy revision
            <input
              type="text"
              value={policyRevision}
              onChange={(e) => setPolicyRevision(e.target.value)}
              placeholder="hybrid-3d-wam-v5"
            />
          </label>
        </div>

        <div className="tools" style={{ marginTop: "16px" }}>
          <button
            type="button"
            className="accent"
            disabled={buildAction.busy}
            onClick={buildDossier}
          >
            Build live decision dossier
          </button>
          {dossier && (
            <button type="button" onClick={downloadDossierJson}>
              Download offline-verifiable JSON dossier
            </button>
          )}
        </div>

        <ErrorText value={buildAction.error} />
      </section>

      {!dossier && (
        <section className="section" aria-label="Dossier output placeholder">
          <p className="muted">
            Build a live decision dossier above to inspect the sealed SHA-256
            integrity digest, software readiness boundary, technical evidence
            chain, human meaning review status, and six external validation
            gates.
          </p>
        </section>
      )}

      {dossier && (
        <>
          {/* Band 1: Summary & Integrity Digest */}
          <section
            className="section"
            aria-label="Summary and integrity digest"
          >
            <span className="eyebrow">Band 1 · Summary &amp; Integrity Digest</span>
            <h2 style={{ marginTop: "4px" }}>Sealed Dossier Receipt</h2>

            <div className="metrics">
              <Metric
                label="Passport status"
                value={
                  <span
                    data-testid="dossier-passport-status"
                    style={badgeStyle(dossier.technical_evidence.passport_status)}
                  >
                    {dossier.technical_evidence.passport_status}
                  </span>
                }
              />
              <Metric
                label="Claims allowed"
                value={
                  <span
                    data-testid="dossier-claims-allowed"
                    className={
                      dossier.human_meaning_review.findings_ledger_claims_allowed
                        ? "good"
                        : "bad"
                    }
                    style={{
                      fontSize: "clamp(18px, 2.2vw, 28px)",
                      overflowWrap: "anywhere",
                    }}
                  >
                    {String(
                      dossier.human_meaning_review
                        .findings_ledger_claims_allowed,
                    )}
                  </span>
                }
              />
              <Metric
                label="Schema version"
                value={
                  <span
                    style={{
                      fontSize: "clamp(16px, 2vw, 24px)",
                      overflowWrap: "anywhere",
                    }}
                  >
                    {dossier.schema_version}
                  </span>
                }
              />
              <Metric
                label="Dossier SHA-256"
                value={
                  <code style={{ fontSize: "15px" }}>
                    {shortDigest(dossier.dossier_sha256, 12)}
                  </code>
                }
              />
            </div>

            <div className="readout">
              <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                Dossier ID
              </small>
              <p className="hash" style={{ margin: "4px 0 12px" }}>
                <code data-testid="dossier-id">{dossier.dossier_id}</code>
              </p>

              <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                Full Dossier SHA-256
              </small>
              <p className="hash" style={{ margin: "4px 0 12px" }}>
                <code data-testid="dossier-sha256">
                  {dossier.dossier_sha256}
                </code>
              </p>

              <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                Offline CLI verification command
              </small>
              <p className="hash" style={{ margin: "4px 0 0" }}>
                <code>{verifyCommand}</code>
              </p>
            </div>
          </section>

          {/* Band 2: Software Readiness (Not Field Readiness) */}
          <section
            className="section"
            aria-label="Software readiness boundary"
          >
            <span className="eyebrow">
              Band 2 · Software Readiness (Not Field Readiness)
            </span>
            <h2 style={{ marginTop: "4px" }}>Runtime &amp; Platform Posture</h2>

            <div className="alert" role="note" style={{ marginBottom: "16px" }}>
              <strong>Boundary notice:</strong> Software readiness confirms that
              the local API, database, and model adapters responded cleanly in
              this environment. It does <strong>not</strong> establish
              production readiness, physical cell safety, or field
              generalization.
            </div>

            <div className="panel">
              <div className="metrics" style={{ marginBottom: 0, borderBottom: 0, paddingBottom: 0 }}>
                <Metric
                  label="Database dialect"
                  value={
                    <span
                      style={{
                        fontSize: "clamp(18px, 2.2vw, 26px)",
                        overflowWrap: "anywhere",
                      }}
                    >
                      {dossier.software_readiness.database_dialect}
                    </span>
                  }
                />
                <Metric
                  label="Adapter count"
                  value={dossier.software_readiness.adapter_count}
                />
                <Metric
                  label="Job label"
                  value={
                    <span
                      style={{
                        fontSize: "clamp(15px, 1.8vw, 20px)",
                        overflowWrap: "anywhere",
                      }}
                    >
                      {dossier.job_label}
                    </span>
                  }
                />
                <Metric
                  label="Policy revision"
                  value={
                    <span
                      style={{
                        fontSize: "clamp(15px, 1.8vw, 20px)",
                        overflowWrap: "anywhere",
                      }}
                    >
                      {dossier.policy_revision}
                    </span>
                  }
                />
              </div>
            </div>
          </section>

          {/* Band 3: Technical Evidence Chain */}
          <section className="section" aria-label="Technical evidence chain">
            <span className="eyebrow">Band 3 · Technical Evidence Chain</span>
            <h2 style={{ marginTop: "4px" }}>
              Kernel Cycle, Passport &amp; Fleet Lineage
            </h2>

            <div className="panel">
              <div className="tablewrap">
                <table>
                  <tbody>
                    <tr>
                      <th>Cycle ID</th>
                      <td className="hash" style={{ overflowWrap: "anywhere" }}>
                        <code>{dossier.technical_evidence.cycle_id ?? "—"}</code>
                      </td>
                    </tr>
                    <tr>
                      <th>Chain valid</th>
                      <td
                        className={
                          dossier.technical_evidence.chain_valid === true
                            ? "good"
                            : dossier.technical_evidence.chain_valid === false
                              ? "bad"
                              : "muted"
                        }
                      >
                        <strong>
                          {dossier.technical_evidence.chain_valid === null ||
                          dossier.technical_evidence.chain_valid === undefined
                            ? "—"
                            : String(dossier.technical_evidence.chain_valid)}
                        </strong>
                      </td>
                    </tr>
                    <tr>
                      <th>Chain SHA-256</th>
                      <td className="hash" style={{ overflowWrap: "anywhere" }}>
                        <code>
                          {dossier.technical_evidence.chain_sha256 ?? "—"}
                        </code>
                      </td>
                    </tr>
                    <tr>
                      <th>Passport status</th>
                      <td>
                        <span
                          style={badgeStyle(
                            dossier.technical_evidence.passport_status,
                          )}
                        >
                          {dossier.technical_evidence.passport_status}
                        </span>
                      </td>
                    </tr>
                    <tr>
                      <th>Deployment generalization</th>
                      <td style={{ overflowWrap: "anywhere" }}>
                        <strong>
                          {dossier.technical_evidence.deployment_generalization}
                        </strong>
                      </td>
                    </tr>
                    <tr>
                      <th>Primary fault</th>
                      <td style={{ overflowWrap: "anywhere" }}>
                        <code>
                          {dossier.technical_evidence.primary_fault ?? "—"}
                        </code>
                      </td>
                    </tr>
                    <tr>
                      <th>Fleet status</th>
                      <td style={{ overflowWrap: "anywhere" }}>
                        <strong>{dossier.technical_evidence.fleet_status}</strong>
                      </td>
                    </tr>
                    <tr>
                      <th>Current stage</th>
                      <td style={{ overflowWrap: "anywhere" }}>
                        <code>
                          {dossier.technical_evidence.current_stage ?? "—"}
                        </code>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </section>

          {/* Band 4: Human Meaning Review & External Validation Boundary (6 Gates) */}
          <section
            className="section"
            aria-label="Human meaning review and external validation boundary"
          >
            <span className="eyebrow">
              Band 4 · Human Meaning Review &amp; External Validation Boundary
              (6 Gates)
            </span>
            <h2 style={{ marginTop: "4px" }}>
              Epistemic Gate &amp; External Sign-Off Ledger
            </h2>

            <div className="panel" style={{ marginBottom: "18px" }}>
              <div className="metrics" style={{ marginBottom: 0, borderBottom: 0, paddingBottom: 0 }}>
                <Metric
                  label="Findings ledger review status"
                  value={
                    <span
                      style={{
                        fontSize: "clamp(15px, 1.8vw, 20px)",
                        overflowWrap: "anywhere",
                      }}
                    >
                      {
                        dossier.human_meaning_review
                          .findings_ledger_review_status
                      }
                    </span>
                  }
                />
                <Metric
                  label="Findings ledger claims allowed"
                  value={
                    <span
                      className={
                        dossier.human_meaning_review
                          .findings_ledger_claims_allowed
                          ? "good"
                          : "bad"
                      }
                      style={{ fontSize: "clamp(16px, 2vw, 24px)" }}
                    >
                      {String(
                        dossier.human_meaning_review
                          .findings_ledger_claims_allowed,
                      )}
                    </span>
                  }
                />
                <Metric
                  label="Recent review count"
                  value={dossier.human_meaning_review.recent_review_count}
                />
                <Metric
                  label="Ledger papers"
                  value={
                    dossier.human_meaning_review.findings_ledger_paper_count
                  }
                />
              </div>
            </div>

            <div className="panel">
              <h3 style={{ marginTop: 0 }}>
                External Validation Boundary (
                {dossier.external_validation_boundary.length} Gates)
              </h3>
              <p className="muted" style={{ marginTop: "4px" }}>
                Every gate below requires external infrastructure, telemetry,
                physical trials, or independent human sign-off outside this
                synthetic software environment.
              </p>
              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>Gate ID</th>
                      <th>Label</th>
                      <th>Status</th>
                      <th>Required external input</th>
                    </tr>
                  </thead>
                  <tbody>
                    {dossier.external_validation_boundary.map((gate) => (
                      <tr
                        key={gate.gate_id}
                        data-testid={`external-gate-${gate.gate_id}`}
                      >
                        <td
                          className="hash"
                          style={{ overflowWrap: "anywhere" }}
                        >
                          <code>{gate.gate_id}</code>
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          <strong>{gate.label}</strong>
                        </td>
                        <td>
                          <span style={badgeStyle(gate.status)}>
                            {gate.status}
                          </span>
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          {gate.required_external_input}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>

          {/* Signal Desk Visual Synthesis: Falsifier Gauge & Evidence Kind Matrix */}
          {(() => {
            const totalExternalGates =
              dossier.external_validation_boundary.length || 6;
            const completedExternalGates =
              dossier.external_validation_boundary.filter(
                (gate) => gate.status === "PASS" || gate.status === "VERIFIED",
              ).length;
            const notRunExternalGates =
              dossier.external_validation_boundary.filter(
                (gate) => gate.status === "NOT_RUN",
              ).length;
            const claimsAllowed =
              dossier.human_meaning_review.findings_ledger_claims_allowed;

            return (
              <section
                className="section"
                data-testid="dossier-signal-desk-charts"
                aria-label="Signal Desk epistemic evidence matrix and falsifier gate gauge"
              >
                <span className="eyebrow">
                  Signal Desk · Epistemic Boundary &amp; Falsifier Gate Audit
                </span>
                <h2 style={{ marginTop: "4px" }}>
                  Software Integrity vs. Live External Readiness
                </h2>
                <p className="muted" style={{ marginBottom: "16px" }}>
                  Visual guardrails separating verified software/synthetic checks
                  from unexecuted physical and external validation gates so green
                  code tests are never mistaken for field readiness.
                </p>

                <div className="panel" style={{ marginBottom: "18px" }}>
                  <h3 style={{ marginTop: 0 }}>
                    External Validation Gate Completion Falsifier
                  </h3>
                  <p className="muted" style={{ marginTop: "4px" }}>
                    Field release stays blocked whenever live external gates
                    completed sit below the required threshold (
                    <code>
                      {completedExternalGates} / {totalExternalGates}
                    </code>
                    ) or human meaning review remains unapproved.
                  </p>
                  <FalsifierGauge
                    rows={[
                      {
                        id: "external-gates-completion",
                        label: "Live external validation gates",
                        source: `External Validation Boundary · ${notRunExternalGates} NOT_RUN of ${totalExternalGates}`,
                        op: "<",
                        threshold: totalExternalGates,
                        latest: completedExternalGates,
                        scale: totalExternalGates,
                        unit: ` / ${totalExternalGates}`,
                        status:
                          completedExternalGates < totalExternalGates
                            ? "Tripped · Field release blocked"
                            : "Holding",
                      },
                      {
                        id: "human-meaning-review-signoff",
                        label: "Human meaning review (claims_allowed)",
                        source: `Findings Ledger · ${dossier.human_meaning_review.findings_ledger_review_status}`,
                        op: "<",
                        threshold: 1,
                        latest: claimsAllowed ? 1 : 0,
                        scale: 1,
                        unit: " / 1",
                        status: claimsAllowed
                          ? "Holding"
                          : "Tripped · claims_allowed: false",
                      },
                    ]}
                  />
                </div>

                <div className="panel">
                  <h3 style={{ marginTop: 0 }}>
                    Epistemic Separation Matrix (Non-Ranked Evidence Kinds)
                  </h3>
                  <EvidenceKindMatrix
                    label="Dossier evidence kinds separated by verification boundary"
                    headingLevel={4}
                    kinds={["public", "reading", "illustrative"]}
                    kindLabels={{
                      public: "Software Integrity Verified",
                      reading: "Human Meaning Review",
                      illustrative: "Physical & Live External (NOT_RUN)",
                    }}
                    note="Columns sit side by side and are not ranked. Green software checks never substitute for external physical gates or human meaning approval."
                    areas={[
                      {
                        id: "software",
                        name: "Software & Synthetic Integrity",
                      },
                      {
                        id: "external",
                        name: "Physical & Live External Gates",
                      },
                      {
                        id: "meaning",
                        name: "Human Meaning Review",
                      },
                    ]}
                    findings={[
                      {
                        area: "software",
                        kind: "public",
                        title: "Kernel cycle cryptographic chain",
                        figure:
                          dossier.technical_evidence.chain_valid === true
                            ? "VERIFIED"
                            : String(
                                dossier.technical_evidence.chain_valid ?? "—",
                              ),
                        note: `Passport ${dossier.technical_evidence.passport_status} · ${dossier.software_readiness.adapter_count} adapters (${dossier.software_readiness.database_dialect})`,
                      },
                      {
                        area: "software",
                        kind: "public",
                        title: "Offline-verifiable dossier digest",
                        figure: shortDigest(dossier.dossier_sha256, 12),
                        note: "Confirms local software integrity only; not physical cell safety.",
                      },
                      {
                        area: "external",
                        kind: "illustrative",
                        title: "Live external validation boundary",
                        figure: `${completedExternalGates} / ${totalExternalGates} completed (${notRunExternalGates} NOT_RUN)`,
                        note: "Requires OIDC gateway, digest-pinned host, ops telemetry, cross-host workers, physical cell trials, and independent review.",
                      },
                      {
                        area: "meaning",
                        kind: "reading",
                        title: "Findings ledger epistemic gate",
                        figure: `claims_allowed: ${String(claimsAllowed)}`,
                        note: `Status: ${dossier.human_meaning_review.findings_ledger_review_status} · ${dossier.human_meaning_review.findings_ledger_paper_count} papers, ${dossier.human_meaning_review.recent_review_count} recent reviews`,
                      },
                    ]}
                  />
                </div>
              </section>
            );
          })()}
        </>
      )}
    </>
  );
}
