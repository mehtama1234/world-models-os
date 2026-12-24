"use client";
import Link from "next/link";
import { useState } from "react";
import { LoopDagGraph } from "@/components/LoopDagGraph";
import { ErrorText, Heading, Metric } from "@/components/Shell";
import { api } from "@/lib/api";

type TargetFramework = "cosmo_small_wam" | "isaac_lab";
type PrimaryFault =
  | "perception_shift"
  | "dynamics_shift"
  | "horizon_drift"
  | "nominal";

interface ClosedLoopExecuteRequest {
  site: string;
  task_family: string;
  primary_fault: PrimaryFault;
  target_framework: TargetFramework;
  base_checkpoint_ref: string;
  train_episode_hashes: string[];
  val_episode_hashes: string[];
  aa203_shield_triggered: boolean;
}

interface ClosedLoopStage {
  stage: string;
  status: string;
  artifact_sha256: string | null;
  summary: string;
  detail?: string;
  raw_video_uploaded?: boolean;
}

interface ExternalValidationGate {
  gate_id: string;
  label: string;
  status: string;
  required_external_input: string;
}

interface ClosedLoopRunResponse {
  run_id: string;
  schema_version: string;
  site: string;
  task_family: string;
  primary_fault: PrimaryFault;
  target_framework: TargetFramework;
  base_checkpoint_ref: string;
  overall_status: "COMPLETED_DRAFT_ONLY" | "HALTED_GOVERNANCE_GATE";
  halted_at_stage: string | null;
  halt_detail: string | null;
  stages: ClosedLoopStage[];
  linked_hashes: Record<string, string>;
  external_gates: ExternalValidationGate[];
  run_sha256: string;
  claims_allowed: boolean;
  field_ready: boolean;
  training_executed: boolean;
  epistemic_note: string;
  review_status?: string;
}

const CLEAN_TRAIN_HASHES = [
  "ep-train-001",
  "ep-train-002",
  "ep-train-003",
  "ep-train-004",
];

const CLEAN_VAL_HASHES = ["ep-val-001", "ep-val-002"];

const LEAKED_TRAIN_HASHES = ["ep-001", "ep-002"];
const LEAKED_VAL_HASHES = ["ep-001", "ep-003"];

const DEFAULT_BASE_CHECKPOINT =
  "ghcr.io/mehtama1234/cosmo-small-wam@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

function statusBadgeStyle(status: string): React.CSSProperties {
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
  if (status === "PASSED" || status === "COMPLETED_DRAFT_ONLY") {
    return { ...base, background: "var(--ink)", color: "var(--paper)" };
  }
  if (
    status === "BOUNDARY_NOT_RUN" ||
    status === "NOT_RUN" ||
    status === "SKIPPED_UPSTREAM_HALT"
  ) {
    return { ...base, background: "var(--quiet)", color: "var(--paper)" };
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

export default function ClosedLoopOrchestratorPage() {
  const [site, setSite] = useState("cell-alpha");
  const [taskFamily, setTaskFamily] = useState("bin-picking");
  const [primaryFault, setPrimaryFault] =
    useState<PrimaryFault>("perception_shift");
  const [targetFramework, setTargetFramework] =
    useState<TargetFramework>("cosmo_small_wam");
  const [baseCheckpointRef, setBaseCheckpointRef] = useState(
    DEFAULT_BASE_CHECKPOINT,
  );

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [run, setRun] = useState<ClosedLoopRunResponse | null>(null);

  async function executeLoop(
    trainHashes: string[],
    valHashes: string[],
    aa203ShieldTriggered = false,
  ) {
    setBusy(true);
    setError("");
    const payload: ClosedLoopExecuteRequest = {
      site: site.trim() || "cell-alpha",
      task_family: taskFamily.trim() || "bin-picking",
      primary_fault: primaryFault,
      target_framework: targetFramework,
      base_checkpoint_ref: baseCheckpointRef.trim() || DEFAULT_BASE_CHECKPOINT,
      train_episode_hashes: trainHashes,
      val_episode_hashes: valHashes,
      aa203_shield_triggered: aa203ShieldTriggered,
    };
    try {
      const response = await api<ClosedLoopRunResponse>(
        "/loop/execute",
        payload,
      );
      setRun(response);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  function downloadBundleJson() {
    if (!run) return;
    const blob = new Blob([JSON.stringify(run, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `worldos-closed-loop-${run.run_sha256.slice(0, 12)}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <>
      <Heading
        section="Closed-Loop Control Plane"
        title="Closed-Loop Control-Plane Orchestrator"
      >
        Execute the six-stage deterministic WorldOS governance pipeline from
        sanitized edge intake through exp027 lineage guard, AA203 safety shield,
        Pareto Arena verification, sealed Decision Dossier, and explicit
        external validation boundaries.
      </Heading>

      <div className="alert" role="note" style={{ marginBottom: "18px" }}>
        <strong>Epistemic boundary:</strong> Running the closed-loop control
        plane never trains or promotes model weights (
        <code>training_executed: false</code>), never uploads raw video, and
        never grants field-readiness approval (<code>claims_allowed: false</code>
        , <code>field_ready: false</code>).
      </div>

      <section className="panel" aria-label="Closed-loop orchestrator inputs">
        <h2>Pipeline execution inputs</h2>
        <p className="muted">
          Configure site, task family, fault attribution, target framework, and
          base checkpoint for <code>POST /api/v1/loop/execute</code>.
        </p>

        <div className="grid2" style={{ marginTop: "14px" }}>
          <label>
            Site
            <input
              type="text"
              value={site}
              onChange={(e) => setSite(e.target.value)}
              placeholder="cell-alpha"
            />
          </label>

          <label>
            Task family
            <input
              type="text"
              value={taskFamily}
              onChange={(e) => setTaskFamily(e.target.value)}
              placeholder="bin-picking"
            />
          </label>

          <label>
            Primary fault
            <select
              value={primaryFault}
              onChange={(e) => setPrimaryFault(e.target.value as PrimaryFault)}
            >
              <option value="perception_shift">perception_shift</option>
              <option value="dynamics_shift">dynamics_shift</option>
              <option value="horizon_drift">horizon_drift</option>
              <option value="nominal">nominal</option>
            </select>
          </label>

          <label>
            Target framework
            <select
              value={targetFramework}
              onChange={(e) =>
                setTargetFramework(e.target.value as TargetFramework)
              }
            >
              <option value="cosmo_small_wam">cosmo_small_wam</option>
              <option value="isaac_lab">isaac_lab</option>
            </select>
          </label>

          <label style={{ gridColumn: "1 / -1" }}>
            Base checkpoint ref
            <input
              type="text"
              value={baseCheckpointRef}
              onChange={(e) => setBaseCheckpointRef(e.target.value)}
              placeholder={DEFAULT_BASE_CHECKPOINT}
            />
          </label>
        </div>

        <div className="tools" style={{ marginTop: "16px" }}>
          <button
            type="button"
            className="accent"
            disabled={busy}
            onClick={() =>
              void executeLoop(CLEAN_TRAIN_HASHES, CLEAN_VAL_HASHES, false)
            }
          >
            Run closed-loop pipeline
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void executeLoop(LEAKED_TRAIN_HASHES, LEAKED_VAL_HASHES, false)
            }
          >
            Simulate exp027 split-leak halt
          </button>
        </div>

        <ErrorText value={error} />
      </section>

      {!run && (
        <section className="section" aria-label="Pipeline output placeholder">
          <p className="muted">
            Run the closed-loop pipeline above with clean disjoint episode
            hashes to seal a 6-stage draft bundle, or simulate an exp027
            split-leak halt to verify fail-closed governance enforcement.
          </p>
        </section>
      )}

      {run && (
        <section className="section" aria-label="Closed-loop pipeline result">
          <span className="eyebrow">Auditable Closed-Loop Run Bundle</span>
          <h2 style={{ marginTop: "4px" }}>Six-Stage Governance Trace</h2>

          {run.overall_status === "HALTED_GOVERNANCE_GATE" && (
            <div
              role="alert"
              className="alert"
              data-testid="loop-halt-alert"
              style={{
                marginBottom: "16px",
                borderLeft: "4px solid var(--rust)",
                overflowWrap: "anywhere",
              }}
            >
              <span style={statusBadgeStyle(run.overall_status)}>
                {run.overall_status}
              </span>{" "}
              <strong style={{ marginLeft: "6px" }}>
                Halted at stage <code>{run.halted_at_stage}</code>:
              </strong>{" "}
              {run.halt_detail}
            </div>
          )}

          <div className="metrics">
            <Metric
              label="Overall status"
              value={
                <span
                  data-testid="loop-status"
                  style={statusBadgeStyle(run.overall_status)}
                >
                  {run.overall_status}
                </span>
              }
            />
            <Metric
              label="Claims allowed"
              value={
                <span style={statusBadgeStyle("NOT_RUN")}>
                  {String(run.claims_allowed)}
                </span>
              }
            />
            <Metric
              label="Field ready"
              value={
                <span style={statusBadgeStyle("NOT_RUN")}>
                  {String(run.field_ready)}
                </span>
              }
            />
            <Metric
              label="Training executed"
              value={
                <span style={statusBadgeStyle("NOT_RUN")}>
                  {String(run.training_executed)}
                </span>
              }
            />
          </div>

          <div className="panel" style={{ marginBottom: "16px" }}>
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                justifyContent: "space-between",
                alignItems: "center",
                gap: "12px",
              }}
            >
              <div>
                <h3 style={{ margin: 0 }}>Run Provenance</h3>
                <p
                  className="muted"
                  style={{ margin: "4px 0 0", overflowWrap: "anywhere" }}
                >
                  Run ID:{" "}
                  <code style={{ overflowWrap: "anywhere" }}>{run.run_id}</code>
                </p>
              </div>
              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  gap: "10px",
                  alignItems: "center",
                }}
              >
                <Link
                  href="/audit"
                  style={{
                    color: "var(--rust)",
                    fontWeight: 600,
                    fontSize: "14px",
                    textDecoration: "underline",
                  }}
                >
                  Inspect hash-chained audit ledger
                </Link>
                <button type="button" onClick={downloadBundleJson}>
                  Download closed-loop bundle JSON
                </button>
              </div>
            </div>

            <div style={{ marginTop: "12px", overflowWrap: "anywhere" }}>
              <strong>Run SHA-256:</strong>{" "}
              <code
                data-testid="loop-sha256"
                style={{ overflowWrap: "anywhere", wordBreak: "break-all" }}
              >
                {run.run_sha256}
              </code>
            </div>

            <LoopDagGraph stages={run.stages} />

            <div
              style={{
                marginTop: "16px",
                overflowX: "auto",
                maxWidth: "100%",
              }}
            >
              <table
                data-testid="loop-stages"
                style={{
                  width: "100%",
                  borderCollapse: "collapse",
                  fontSize: "14px",
                }}
              >
                <thead>
                  <tr
                    style={{
                      textAlign: "left",
                      borderBottom: "2px solid rgba(29, 24, 21, 0.2)",
                    }}
                  >
                    <th style={{ padding: "8px 10px 8px 0" }}>#</th>
                    <th style={{ padding: "8px 10px" }}>Stage</th>
                    <th style={{ padding: "8px 10px" }}>Status</th>
                    <th style={{ padding: "8px 10px" }}>Artifact SHA-256</th>
                    <th style={{ padding: "8px 0 8px 10px" }}>Summary</th>
                  </tr>
                </thead>
                <tbody>
                  {run.stages.map((stage, idx) => (
                    <tr
                      key={stage.stage}
                      style={{
                        borderBottom: "1px solid rgba(29, 24, 21, 0.12)",
                        verticalAlign: "top",
                      }}
                    >
                      <td style={{ padding: "10px 10px 10px 0" }}>
                        {idx + 1}
                      </td>
                      <td
                        style={{
                          padding: "10px",
                          overflowWrap: "anywhere",
                        }}
                      >
                        <code>{stage.stage}</code>
                      </td>
                      <td style={{ padding: "10px" }}>
                        <span style={statusBadgeStyle(stage.status)}>
                          {stage.status}
                        </span>
                      </td>
                      <td
                        style={{
                          padding: "10px",
                          overflowWrap: "anywhere",
                        }}
                      >
                        <code title={stage.artifact_sha256 ?? undefined}>
                          {shortDigest(stage.artifact_sha256, 14)}
                        </code>
                      </td>
                      <td
                        style={{
                          padding: "10px 0 10px 10px",
                          overflowWrap: "anywhere",
                        }}
                      >
                        {stage.summary}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div
              className="alert"
              role="note"
              style={{ marginTop: "16px", marginBottom: 0 }}
            >
              <strong>Epistemic note:</strong> {run.epistemic_note}
            </div>
          </div>
        </section>
      )}
    </>
  );
}
