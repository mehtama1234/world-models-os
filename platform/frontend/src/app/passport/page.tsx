"use client";
import { useState } from "react";
import { ErrorText, Heading, Metric } from "@/components/Shell";
import { api, useAction } from "@/lib/api";

type GateEntry = {
  passed: boolean;
  detail: string;
  proxy_inversion_detected?: boolean;
  shield_sla_ok?: boolean;
  shield_safe_stop_verified?: boolean;
  state?: string;
  field_frame_registered?: boolean;
};

type PassportReceipt = {
  passport_id: string;
  sha256: string;
  passport_sha256: string;
  policy_revision: string;
  adapter: string;
  status: "ISSUED" | "BLOCKED" | "INSUFFICIENT_FIELD_SUPPORT";
  deployment_generalization: "BOUNDED_TO_REGISTERED_FRAME" | "UNKNOWN";
  gates: {
    lineage: GateEntry;
    truthbench: GateEntry;
    safety_shield: GateEntry;
    physical_certificate: GateEntry;
  };
  blocking_reasons: string[];
  review_status: string;
  claims_allowed: boolean;
  evaluation_scope: {
    scenario: string;
    adapter_revision: string;
    setup_ref: string | null;
    setup_parameters: Record<string, unknown>;
    site_task_strata: Array<{ site: string; task_family: string }>;
  };
  scope_binding_status: "DECLARED_ONLY_NOT_PHYSICALLY_VERIFIED";
};

const ADAPTERS = [
  "Cosmo_Small_WAM",
  "Cosmo_Small_WAM_NoDINO",
  "Fast_WAM",
  "Local_Physics",
  "Cosmos_Predict2_5",
];

const GATE_LABELS: Record<keyof PassportReceipt["gates"], string> = {
  lineage: "1. Lineage anti-leak",
  truthbench: "2. TruthBench 4-axis",
  safety_shield: "3. AA203 safety shield",
  physical_certificate: "4. Finite physical certificate",
};

const checkboxLabelStyle: React.CSSProperties = {
  display: "flex",
  alignItems: "flex-start",
  gap: "8px",
  marginTop: "10px",
  cursor: "pointer",
};

const checkboxInputStyle: React.CSSProperties = {
  display: "inline-block",
  width: "16px",
  height: "16px",
  marginTop: "2px",
  flexShrink: 0,
  accentColor: "var(--rust)",
};

export default function PassportPage() {
  const [policyRevision, setPolicyRevision] = useState("cosmo-wam-exp042-rev1");
  const [adapter, setAdapter] = useState("Cosmo_Small_WAM");
  const [lineagePassed, setLineagePassed] = useState(true);
  const [truthbenchCertified, setTruthbenchCertified] = useState(true);
  const [proxyInversionDetected, setProxyInversionDetected] = useState(false);
  const [shieldSlaOk, setShieldSlaOk] = useState(true);
  const [shieldSafeStopVerified, setShieldSafeStopVerified] = useState(true);
  const [physicalCertState, setPhysicalCertState] = useState<
    "RELEASE" | "UNRESOLVED" | "HOLD"
  >("RELEASE");
  const [fieldFrameRegistered, setFieldFrameRegistered] = useState(false);
  const [site, setSite] = useState("local-demo-site");
  const [taskFamily, setTaskFamily] = useState("pick-and-place");
  const [setupRef, setSetupRef] = useState("local-demo-setup");
  const [receipt, setReceipt] = useState<PassportReceipt | null>(null);
  const action = useAction();

  function issuePassport() {
    void action.run(async () => {
      const result = await api<PassportReceipt>("/passport/issue", {
        policy_revision: policyRevision.trim() || "unnamed-revision",
        adapter,
        lineage_passed: lineagePassed,
        truthbench_certified: truthbenchCertified,
        proxy_inversion_detected: proxyInversionDetected,
        shield_sla_ok: shieldSlaOk,
        shield_safe_stop_verified: shieldSafeStopVerified,
        physical_certificate_state: physicalCertState,
        field_frame_registered: fieldFrameRegistered,
        evaluation_scope: {
          scenario: "passport_cockpit",
          adapter_revision: adapter,
          setup_ref: setupRef.trim() || null,
          setup_parameters: { source: "passport_cockpit" },
          site_task_strata: [{ site: site.trim(), task_family: taskFamily.trim() }],
        },
      });
      setReceipt(result);
    });
  }

  function downloadReceipt() {
    if (!receipt) return;
    const blob = new Blob([JSON.stringify(receipt, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${receipt.passport_id}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  const passedCount = receipt
    ? Object.values(receipt.gates).filter((g) => g.passed).length
    : 0;

  const badgeStyle = (status: PassportReceipt["status"]): React.CSSProperties => {
    if (status === "ISSUED") {
      return {
        display: "inline-block",
        padding: "4px 10px",
        background: "var(--ink)",
        color: "var(--paper)",
        fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
        fontWeight: 700,
        letterSpacing: "0.1em",
        fontSize: "13px",
      };
    }
    if (status === "INSUFFICIENT_FIELD_SUPPORT") {
      return {
        display: "inline-block",
        padding: "4px 10px",
        background: "var(--quiet)",
        color: "var(--paper)",
        fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
        fontWeight: 700,
        letterSpacing: "0.1em",
        fontSize: "13px",
      };
    }
    return {
      display: "inline-block",
      padding: "4px 10px",
      background: "var(--ink)",
      color: "var(--rust-wash)",
      border: "1px solid var(--rust)",
      fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
      fontWeight: 700,
      letterSpacing: "0.1em",
      fontSize: "13px",
    };
  };

  return (
    <>
      <Heading section="Zero-trust release" title="Physical release passport">
        Combine lineage anti-leak checks, TruthBench 4-axis certification, AA203
        safety-shield SLA bounds, and finite physical release certificates into
        one deterministic SHA-256 receipt. Missing field frames strictly
        preserve <code>UNKNOWN</code> deployment generalization.
      </Heading>

      <div className="controls">
        <section className="panel" aria-label="Gate configuration">
          <h2>Release gates</h2>

          <fieldset style={{ margin: "0 0 16px", padding: "12px" }}>
            <legend>Declared evaluation scope</legend>
            <p className="muted">These caller-provided identifiers are hash-bound declarations. They do not verify a physical site, task, or setup.</p>
            <label>
              Site identifier
              <input required value={site} onChange={(e) => setSite(e.target.value)} />
            </label>
            <label style={{ marginTop: "12px" }}>
              Task family
              <input required value={taskFamily} onChange={(e) => setTaskFamily(e.target.value)} />
            </label>
            <label style={{ marginTop: "12px" }}>
              Setup reference (declared)
              <input value={setupRef} onChange={(e) => setSetupRef(e.target.value)} />
            </label>
          </fieldset>

          <label>
            Policy revision
            <input
              type="text"
              value={policyRevision}
              onChange={(e) => setPolicyRevision(e.target.value)}
            />
          </label>

          <label style={{ marginTop: "12px" }}>
            Adapter
            <select
              value={adapter}
              onChange={(e) => setAdapter(e.target.value)}
            >
              {ADAPTERS.map((name) => (
                <option key={name} value={name}>
                  {name.replaceAll("_", " ")}
                </option>
              ))}
            </select>
          </label>

          <label style={{ marginTop: "12px" }}>
            Physical certificate state
            <select
              value={physicalCertState}
              onChange={(e) =>
                setPhysicalCertState(
                  e.target.value as "RELEASE" | "UNRESOLVED" | "HOLD",
                )
              }
            >
              <option value="RELEASE">RELEASE</option>
              <option value="UNRESOLVED">UNRESOLVED</option>
              <option value="HOLD">HOLD</option>
            </select>
          </label>

          <label style={checkboxLabelStyle}>
            <input
              type="checkbox"
              style={checkboxInputStyle}
              checked={lineagePassed}
              onChange={(e) => setLineagePassed(e.target.checked)}
            />
            <span>Lineage anti-leak verified (no split copy leakage)</span>
          </label>

          <label style={checkboxLabelStyle}>
            <input
              type="checkbox"
              style={checkboxInputStyle}
              checked={truthbenchCertified}
              onChange={(e) => setTruthbenchCertified(e.target.checked)}
            />
            <span>TruthBench 4-axis certified</span>
          </label>

          <label style={checkboxLabelStyle}>
            <input
              type="checkbox"
              style={checkboxInputStyle}
              checked={proxyInversionDetected}
              onChange={(e) => setProxyInversionDetected(e.target.checked)}
            />
            <span>Visual-proxy inversion flagged</span>
          </label>

          <label style={checkboxLabelStyle}>
            <input
              type="checkbox"
              style={checkboxInputStyle}
              checked={shieldSlaOk}
              onChange={(e) => setShieldSlaOk(e.target.checked)}
            />
            <span>AA203 safety shield SLA verified (&lt;190 ms p99)</span>
          </label>

          <label style={checkboxLabelStyle}>
            <input
              type="checkbox"
              style={checkboxInputStyle}
              checked={shieldSafeStopVerified}
              onChange={(e) => setShieldSafeStopVerified(e.target.checked)}
            />
            <span>AA203 SAFE_STOP_RECOVERY latch verified</span>
          </label>

          <label style={checkboxLabelStyle}>
            <input
              type="checkbox"
              style={checkboxInputStyle}
              checked={fieldFrameRegistered}
              onChange={(e) => setFieldFrameRegistered(e.target.checked)}
            />
            <span>Registered deployment field frame</span>
          </label>

          <div className="tools" style={{ marginTop: "16px" }}>
            <button
              type="button"
              className="accent"
              disabled={action.busy}
              onClick={issuePassport}
            >
              Issue release passport
            </button>
          </div>
          <ErrorText value={action.error} />
        </section>

        <section className="panel" aria-label="Passport receipt">
          <h2>Deterministic receipt</h2>
          {!receipt && (
            <p className="muted">
              Configure the four verification gates and click{" "}
              <strong>Issue release passport</strong> to compute and persist a
              content-addressed release receipt.
            </p>
          )}

          {receipt && (
            <>
              <div className="tools" style={{ justifyContent: "space-between" }}>
                <span
                  data-testid="passport-status-badge"
                  style={badgeStyle(receipt.status)}
                >
                  {receipt.status}
                </span>
                <button type="button" onClick={downloadReceipt}>
                  Download JSON receipt
                </button>
              </div>

              <div className="metrics" style={{ marginTop: "14px" }}>
                <Metric label="Gates passed" value={`${passedCount} / 4`} />
                <Metric
                  label="Physical cert"
                  value={receipt.gates.physical_certificate.state}
                />
                <Metric
                  label="Field frame"
                  value={
                    receipt.gates.physical_certificate.field_frame_registered
                      ? "Registered"
                      : "Absent"
                  }
                />
              </div>

              <div className="readout">
                <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                  Scope binding
                </small>
                <p className="hash" style={{ margin: "4px 0 12px", fontSize: "14px" }}>
                  <code>{receipt.scope_binding_status}</code>
                </p>
                <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                  Declared site / task
                </small>
                <p className="hash" style={{ margin: "4px 0 12px", fontSize: "14px" }}>
                  <code>{receipt.evaluation_scope.site_task_strata.map((stratum) => `${stratum.site} / ${stratum.task_family}`).join(", ")}</code>
                </p>
                <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                  Deployment generalization
                </small>
                <p
                  data-testid="deployment-generalization"
                  className="hash"
                  style={{ margin: "4px 0 12px", fontSize: "14px" }}
                >
                  <code>{receipt.deployment_generalization}</code>
                </p>

                <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                  Passport SHA-256
                </small>
                <p
                  data-testid="passport-sha256"
                  className="hash"
                  style={{ margin: "4px 0 12px" }}
                >
                  <code>{receipt.passport_sha256}</code>
                </p>

                <small style={{ color: "var(--on-bar-mute)", display: "block" }}>
                  Artifact ID
                </small>
                <p className="hash" style={{ margin: "4px 0 0" }}>
                  <code>{receipt.passport_id}</code>
                </p>
              </div>

              <h3>Gate checklist</h3>
              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>Gate</th>
                      <th>Verdict</th>
                      <th>Detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(
                      Object.keys(GATE_LABELS) as Array<
                        keyof PassportReceipt["gates"]
                      >
                    ).map((key) => {
                      const gate = receipt.gates[key];
                      return (
                        <tr key={key}>
                          <td>{GATE_LABELS[key]}</td>
                          <td className={gate.passed ? "good" : "bad"}>
                            <strong>{gate.passed ? "PASS" : "FAIL"}</strong>
                          </td>
                          <td>{gate.detail}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {receipt.blocking_reasons.length > 0 && (
                <div className="alert" style={{ marginTop: "14px" }}>
                  <small style={{ display: "block", marginBottom: "6px" }}>
                    Blocking &amp; field-support reasons
                  </small>
                  <ul style={{ margin: 0, paddingLeft: "18px" }}>
                    {receipt.blocking_reasons.map((reason) => (
                      <li key={reason}>{reason}</li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </>
  );
}
