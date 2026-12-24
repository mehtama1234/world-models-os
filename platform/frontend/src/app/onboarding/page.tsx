"use client";
import { useState } from "react";
import { ErrorText, Heading, Metric } from "@/components/Shell";
import { api, useAction } from "@/lib/api";

interface OnboardingPreflightRequest {
  oidc_issuer_url: string;
  oidc_jwks_uri: string;
  oidc_audience: string;
  reviewer_role_claim: string;
  api_image_ref: string;
  frontend_image_ref: string;
  prometheus_retention_days: number;
  alertmanager_route_ref: string;
  gateway_host: string;
  worker_host: string;
  partner_agreement_ref: string;
  sampling_frame_ref: string;
}

interface PreflightCheckItem {
  check_id: string;
  label?: string;
  status: string;
  issues: string[];
}

interface OnboardingPreflightResponse {
  preflight_id: string;
  overall_status?: string;
  status?: string;
  live_deployment_verified: boolean;
  external_gates_status: string;
  claims_allowed: boolean;
  boundary_note: string;
  checks: PreflightCheckItem[] | Record<string, PreflightCheckItem>;
}

const CHECK_LABELS: Record<string, string> = {
  oidc_identity: "OIDC Identity Gateway",
  digest_pinned_images: "Digest-Pinned Container Images",
  telemetry_retention: "Telemetry & Alertmanager Retention",
  cross_host_workers: "Independent Cross-Host Workers",
  partner_sampling_frame: "Partner Agreement & Sampling Frame",
};

function normalizeChecks(
  checks: PreflightCheckItem[] | Record<string, PreflightCheckItem>,
): PreflightCheckItem[] {
  const list = Array.isArray(checks) ? checks : Object.values(checks);
  return list.map((item) => ({
    ...item,
    label:
      item.label ||
      CHECK_LABELS[item.check_id] ||
      item.check_id.replaceAll("_", " "),
  }));
}

interface OnboardingFormState {
  oidc_issuer_url: string;
  oidc_jwks_uri: string;
  oidc_audience: string;
  reviewer_role_claim: string;
  api_image_ref: string;
  frontend_image_ref: string;
  prometheus_retention_days: string;
  alertmanager_route_ref: string;
  gateway_host: string;
  worker_host: string;
  partner_agreement_ref: string;
  sampling_frame_ref: string;
}

const EMPTY_FORM: OnboardingFormState = {
  oidc_issuer_url: "",
  oidc_jwks_uri: "",
  oidc_audience: "",
  reviewer_role_claim: "",
  api_image_ref: "",
  frontend_image_ref: "",
  prometheus_retention_days: "30",
  alertmanager_route_ref: "",
  gateway_host: "",
  worker_host: "",
  partner_agreement_ref: "",
  sampling_frame_ref: "",
};

const VALID_EXAMPLE_FORM: OnboardingFormState = {
  oidc_issuer_url: "https://idp.example.com/oauth2/default",
  oidc_jwks_uri: "https://idp.example.com/oauth2/default/v1/keys",
  oidc_audience: "worldos-production-api",
  reviewer_role_claim: "worldos_reviewer",
  api_image_ref:
    "ghcr.io/mehtama1234/worldos-api@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  frontend_image_ref:
    "ghcr.io/mehtama1234/worldos-frontend@sha256:fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210",
  prometheus_retention_days: "90",
  alertmanager_route_ref: "pagerduty:worldos-oncall-primary",
  gateway_host: "gateway.prod.worldos.example.com",
  worker_host: "worker-gpu-01.prod.worldos.example.com",
  partner_agreement_ref: "partner-mou-2026-q4-cell-alpha",
  sampling_frame_ref: "frame-2026-q4-bin-picking-cell-alpha",
};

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
  if (
    status === "PASS" ||
    status === "STRUCTURALLY_VALID" ||
    status === "PREFLIGHT_VALIDATED_UNDEPLOYED" ||
    status === "READY_FOR_OPERATOR_EXECUTION"
  ) {
    return {
      ...base,
      background: "var(--ink)",
      color: "var(--paper)",
    };
  }
  if (status === "NOT_RUN") {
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

export default function OperatorOnboardingPreflightPage() {
  const [form, setForm] = useState<OnboardingFormState>(EMPTY_FORM);
  const [result, setResult] = useState<OnboardingPreflightResponse | null>(null);
  const preflightAction = useAction();

  function updateField<K extends keyof OnboardingFormState>(
    key: K,
    value: OnboardingFormState[K],
  ) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  function fillValidExamples() {
    setForm({ ...VALID_EXAMPLE_FORM });
  }

  function clearInputs() {
    setForm({ ...EMPTY_FORM });
    setResult(null);
  }

  function runPreflight() {
    const parsedDays = Number.parseInt(form.prometheus_retention_days, 10);
    const payload: OnboardingPreflightRequest = {
      oidc_issuer_url: form.oidc_issuer_url.trim(),
      oidc_jwks_uri: form.oidc_jwks_uri.trim(),
      oidc_audience: form.oidc_audience.trim(),
      reviewer_role_claim: form.reviewer_role_claim.trim(),
      api_image_ref: form.api_image_ref.trim(),
      frontend_image_ref: form.frontend_image_ref.trim(),
      prometheus_retention_days: Number.isFinite(parsedDays) ? parsedDays : 0,
      alertmanager_route_ref: form.alertmanager_route_ref.trim(),
      gateway_host: form.gateway_host.trim(),
      worker_host: form.worker_host.trim(),
      partner_agreement_ref: form.partner_agreement_ref.trim(),
      sampling_frame_ref: form.sampling_frame_ref.trim(),
    };

    void preflightAction.run(async () => {
      const response = await api<OnboardingPreflightResponse>(
        "/onboarding/preflight",
        payload,
      );
      setResult(response);
    });
  }

  return (
    <>
      <Heading
        section="Production Onboarding"
        title="Operator Production Preflight Cockpit"
      >
        Validate OIDC gateway configuration, digest-pinned container images,
        monitoring retention, host separation, and partner trial references
        before operator execution. Structural preflight never marks external
        deployment gates as passed.
      </Heading>

      <div className="alert" role="note" style={{ marginBottom: "18px" }}>
        <strong>Epistemic boundary:</strong> Passing structural preflight only
        confirms that operator-supplied references are well-formed for execution
        handoff. External validation gates remain <code>NOT_RUN</code> and live
        deployment verification remains <code>false</code> until verified on
        real infrastructure.
      </div>

      <section className="panel" aria-label="Production preflight inputs">
        <h2>Operator preflight parameters</h2>
        <p className="muted">
          Enter deployment parameters below or load valid example inputs to test{" "}
          <code>POST /onboarding/preflight</code>.
        </p>

        <div className="grid2" style={{ marginTop: "14px" }}>
          <label>
            OIDC issuer URL
            <input
              type="text"
              value={form.oidc_issuer_url}
              onChange={(e) => updateField("oidc_issuer_url", e.target.value)}
              placeholder={VALID_EXAMPLE_FORM.oidc_issuer_url}
            />
          </label>
          <label>
            OIDC JWKS URI
            <input
              type="text"
              value={form.oidc_jwks_uri}
              onChange={(e) => updateField("oidc_jwks_uri", e.target.value)}
              placeholder={VALID_EXAMPLE_FORM.oidc_jwks_uri}
            />
          </label>
          <label>
            OIDC audience
            <input
              type="text"
              value={form.oidc_audience}
              onChange={(e) => updateField("oidc_audience", e.target.value)}
              placeholder={VALID_EXAMPLE_FORM.oidc_audience}
            />
          </label>
          <label>
            Reviewer role claim
            <input
              type="text"
              value={form.reviewer_role_claim}
              onChange={(e) =>
                updateField("reviewer_role_claim", e.target.value)
              }
              placeholder={VALID_EXAMPLE_FORM.reviewer_role_claim}
            />
          </label>
          <label>
            API digest-pinned image
            <input
              type="text"
              value={form.api_image_ref}
              onChange={(e) => updateField("api_image_ref", e.target.value)}
              placeholder={VALID_EXAMPLE_FORM.api_image_ref}
            />
          </label>
          <label>
            Frontend digest-pinned image
            <input
              type="text"
              value={form.frontend_image_ref}
              onChange={(e) =>
                updateField("frontend_image_ref", e.target.value)
              }
              placeholder={VALID_EXAMPLE_FORM.frontend_image_ref}
            />
          </label>
          <label>
            Prometheus retention (days)
            <input
              type="number"
              min="1"
              step="1"
              value={form.prometheus_retention_days}
              onChange={(e) =>
                updateField("prometheus_retention_days", e.target.value)
              }
              placeholder={VALID_EXAMPLE_FORM.prometheus_retention_days}
            />
          </label>
          <label>
            Alertmanager route ref
            <input
              type="text"
              value={form.alertmanager_route_ref}
              onChange={(e) =>
                updateField("alertmanager_route_ref", e.target.value)
              }
              placeholder={VALID_EXAMPLE_FORM.alertmanager_route_ref}
            />
          </label>
          <label>
            Gateway host
            <input
              type="text"
              value={form.gateway_host}
              onChange={(e) => updateField("gateway_host", e.target.value)}
              placeholder={VALID_EXAMPLE_FORM.gateway_host}
            />
          </label>
          <label>
            Independent worker host
            <input
              type="text"
              value={form.worker_host}
              onChange={(e) => updateField("worker_host", e.target.value)}
              placeholder={VALID_EXAMPLE_FORM.worker_host}
            />
          </label>
          <label>
            Partner agreement ref
            <input
              type="text"
              value={form.partner_agreement_ref}
              onChange={(e) =>
                updateField("partner_agreement_ref", e.target.value)
              }
              placeholder={VALID_EXAMPLE_FORM.partner_agreement_ref}
            />
          </label>
          <label>
            Sampling frame ref
            <input
              type="text"
              value={form.sampling_frame_ref}
              onChange={(e) =>
                updateField("sampling_frame_ref", e.target.value)
              }
              placeholder={VALID_EXAMPLE_FORM.sampling_frame_ref}
            />
          </label>
        </div>

        <div className="tools" style={{ marginTop: "16px" }}>
          <button
            type="button"
            className="accent"
            disabled={preflightAction.busy}
            onClick={runPreflight}
          >
            Run production preflight
          </button>
          <button
            type="button"
            disabled={preflightAction.busy}
            onClick={fillValidExamples}
          >
            Fill valid example inputs
          </button>
          <button
            type="button"
            disabled={preflightAction.busy}
            onClick={clearInputs}
          >
            Reset inputs
          </button>
        </div>

        <ErrorText value={preflightAction.error} />
      </section>

      {!result && (
        <section className="section" aria-label="Preflight output placeholder">
          <p className="muted">
            Run production preflight above to inspect all five structural
            readiness checks, issue diagnostics, and external validation gate
            boundaries.
          </p>
        </section>
      )}

      {result && (() => {
        const overallStatus =
          result.overall_status ?? result.status ?? "UNKNOWN";
        const normalizedChecks = normalizeChecks(result.checks);
        return (
          <section className="section" aria-label="Preflight verification results">
            <span className="eyebrow">Preflight Receipt &amp; Structural Checks</span>
            <h2 style={{ marginTop: "4px" }}>Preflight Posture</h2>

            <div className="metrics">
              <Metric
                label="Overall status"
                value={
                  <span
                    data-testid="onboarding-status"
                    style={statusBadgeStyle(overallStatus)}
                  >
                    {overallStatus}
                  </span>
                }
              />
              <Metric
                label="External gates status"
                value={
                  <span
                    data-testid="onboarding-external-status"
                    style={statusBadgeStyle(
                      result.external_gates_status || "NOT_RUN",
                    )}
                  >
                    {result.external_gates_status || "NOT_RUN"}
                  </span>
                }
              />
              <Metric
                label="Live deployment verified"
                value={
                  <span
                    className={result.live_deployment_verified ? "good" : "bad"}
                    style={{
                      fontSize: "clamp(18px, 2.2vw, 28px)",
                      overflowWrap: "anywhere",
                    }}
                  >
                    {String(result.live_deployment_verified)}
                  </span>
                }
              />
              <Metric
                label="Claims allowed"
                value={
                  <span
                    className={result.claims_allowed ? "good" : "bad"}
                    style={{
                      fontSize: "clamp(18px, 2.2vw, 28px)",
                      overflowWrap: "anywhere",
                    }}
                  >
                    {String(result.claims_allowed)}
                  </span>
                }
              />
            </div>

            {result.boundary_note && (
              <div className="alert" role="note" style={{ marginBottom: "16px" }}>
                <strong>Boundary note:</strong> {result.boundary_note}
              </div>
            )}

            <div className="panel">
              <h3 style={{ marginTop: 0 }}>
                Structural Preflight Checks ({normalizedChecks.length})
              </h3>
              <p className="muted" style={{ marginTop: "4px" }}>
                Preflight ID:{" "}
                <code style={{ overflowWrap: "anywhere" }}>
                  {result.preflight_id}
                </code>
              </p>

              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>Check ID</th>
                      <th>Label</th>
                      <th>Status</th>
                      <th>Issues</th>
                    </tr>
                  </thead>
                  <tbody>
                    {normalizedChecks.map((c) => (
                      <tr
                        key={c.check_id}
                        data-testid={`preflight-check-${c.check_id}`}
                      >
                        <td className="hash" style={{ overflowWrap: "anywhere" }}>
                          <code>{c.check_id}</code>
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          <strong>{c.label}</strong>
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          <span style={statusBadgeStyle(c.status)}>
                            {c.status}
                          </span>
                        </td>
                        <td style={{ overflowWrap: "anywhere" }}>
                          {c.issues.length === 0 ? (
                            <span className="muted">None</span>
                          ) : (
                            c.issues.join("; ")
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        );
      })()}
    </>
  );
}
