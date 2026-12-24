"use client";

import { useCallback, useEffect, useState } from "react";
import { ErrorText, Heading, Metric } from "@/components/Shell";
import { api } from "@/lib/api";

type GovernanceEventType =
  | "governance_checkpoint"
  | "policy_freeze"
  | "rollback_drill"
  | "meaning_review_request";

interface AuditChainEntry {
  seq: number;
  prev_hash: string;
  kind: string;
  artifact_id: string;
  created_at: string;
  payload_sha256: string;
  entry_hash: string;
}

interface AuditChainBundle {
  schema_version: string;
  genesis_hash: string;
  chain_head_hash: string;
  entry_count: number;
  entries: AuditChainEntry[];
  integrity_status: string;
  claims_allowed: boolean;
  epistemic_note: string;
}

interface AuditAppendRequest {
  actor: string;
  action: GovernanceEventType;
  target_id: string;
  summary: string;
  metadata: Record<string, string | boolean>;
}

interface AuditAppendResponse {
  event_id: string;
  chain_head_hash: string;
  entry_count: number;
}

interface AuditVerifyResponse {
  valid: boolean;
  checked_entries: number;
  chain_head_hash: string;
  first_broken_seq: number | null;
  signature_verified: boolean | null;
  error: string | null;
}

const GENESIS_HASH = "0".repeat(64);

function statusBadgeStyle(
  tone: "ok" | "warn" | "danger",
): React.CSSProperties {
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
  if (tone === "ok") {
    return { ...base, background: "var(--ink)", color: "var(--paper)" };
  }
  if (tone === "warn") {
    return { ...base, background: "var(--quiet)", color: "var(--paper)" };
  }
  return {
    ...base,
    background: "var(--ink)",
    color: "var(--rust-wash)",
    border: "1px solid var(--rust)",
  };
}

function shortDigest(value?: string | null, length = 14): string {
  if (!value) return "—";
  return value.length > length ? `${value.slice(0, length)}…` : value;
}

function flipFirstHexChar(hex: string): string {
  if (!hex) return "1" + "0".repeat(63);
  const first = hex[0].toLowerCase();
  const flipped = first === "0" ? "1" : "0";
  return flipped + hex.slice(1);
}

function buildTamperedBundle(source: AuditChainBundle | null): {
  bundle: AuditChainBundle;
  usedSynthetic: boolean;
} {
  if (source && source.entries.length > 0) {
    const clone: AuditChainBundle = JSON.parse(JSON.stringify(source));
    clone.entries[0] = {
      ...clone.entries[0],
      payload_sha256: flipFirstHexChar(clone.entries[0].payload_sha256),
    };
    return { bundle: clone, usedSynthetic: false };
  }

  const syntheticEntryHash = "b".repeat(64);
  const synthetic: AuditChainBundle = {
    schema_version: "worldos-audit-chain/v1",
    genesis_hash: GENESIS_HASH,
    chain_head_hash: syntheticEntryHash,
    entry_count: 1,
    entries: [
      {
        seq: 1,
        prev_hash: GENESIS_HASH,
        kind: "audit_event",
        artifact_id: "synthetic-tamper-sample-001",
        created_at: new Date().toISOString(),
        payload_sha256: flipFirstHexChar("a".repeat(64)),
        entry_hash: syntheticEntryHash,
      },
    ],
    integrity_status: "INTACT",
    claims_allowed: false,
    epistemic_note:
      "Synthetic 1-entry sample created because the live chain was empty.",
  };
  return { bundle: synthetic, usedSynthetic: true };
}

export default function AuditLedgerPage() {
  const [chain, setChain] = useState<AuditChainBundle | null>(null);
  const [loadingChain, setLoadingChain] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [actor, setActor] = useState("operator@worldos.local");
  const [eventType, setEventType] = useState<GovernanceEventType>(
    "governance_checkpoint",
  );
  const [targetId, setTargetId] = useState("worldos-control-plane");
  const [summary, setSummary] = useState(
    "Verified closed-loop draft artifact chain",
  );

  const [lastAppendedId, setLastAppendedId] = useState<string | null>(null);
  const [verifyResult, setVerifyResult] = useState<AuditVerifyResponse | null>(
    null,
  );
  const [tamperResult, setTamperResult] = useState<{
    response: AuditVerifyResponse;
    usedSynthetic: boolean;
  } | null>(null);

  const loadChain = useCallback(async () => {
    setLoadingChain(true);
    setError("");
    try {
      const data = await api<AuditChainBundle>("/audit/chain");
      setChain(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingChain(false);
    }
  }, []);

  useEffect(() => {
    void loadChain();
  }, [loadChain]);

  async function handleAppendEvent(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const payload: AuditAppendRequest = {
      actor: actor.trim() || "operator@worldos.local",
      action: eventType,
      target_id: targetId.trim() || "worldos-control-plane",
      summary: summary.trim() || "Verified closed-loop draft artifact chain",
      metadata: {
        source: "audit-workbench",
        claims_allowed: false,
      },
    };
    try {
      const saved = await api<AuditAppendResponse>("/audit/append", payload);
      setLastAppendedId(saved.event_id);
      setVerifyResult(null);
      setTamperResult(null);
      await loadChain();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleVerifyIntact() {
    if (!chain) return;
    setBusy(true);
    setError("");
    try {
      const res = await api<AuditVerifyResponse>("/audit/verify", {
        bundle: chain,
      });
      setVerifyResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleSimulateTamper() {
    setBusy(true);
    setError("");
    try {
      const { bundle, usedSynthetic } = buildTamperedBundle(chain);
      const res = await api<AuditVerifyResponse>("/audit/verify", { bundle });
      setTamperResult({ response: res, usedSynthetic });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  function handleDownloadBundle() {
    if (!chain) return;
    const blob = new Blob([JSON.stringify(chain, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "worldos-audit-chain.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <>
      <Heading
        section="Cryptographic provenance"
        title="Tamper-evident audit ledger"
      >
        Inspect the append-only SHA-256 hash chain over persisted WorldOS
        artifacts, record operator governance checkpoints, verify intact bundles
        live, and demonstrate fail-closed detection under 1-byte tampering.
      </Heading>

      <div className="alert" role="note" style={{ marginBottom: "18px" }}>
        <strong>Epistemic boundary:</strong> Cryptographic hash-chain integrity
        proves only that persisted records were not altered or reordered since
        creation. It does <strong>not</strong> prove physical robot performance,
        field readiness, or human Meaning Review approval (
        <code>claims_allowed: false</code>).
      </div>

      <div className="metrics" aria-label="Audit chain summary metrics">
        <Metric
          label="Integrity status"
          value={
            <span
              data-testid="audit-integrity"
              style={statusBadgeStyle(
                chain?.integrity_status === "INTACT" ? "ok" : "warn",
              )}
            >
              {loadingChain && !chain
                ? "LOADING"
                : (chain?.integrity_status ?? "UNKNOWN")}
            </span>
          }
        />
        <Metric
          label="Chain entries"
          value={
            <span data-testid="audit-count">
              {chain ? chain.entry_count : "—"}
            </span>
          }
        />
        <Metric
          label="Chain head SHA-256"
          value={
            <code
              data-testid="audit-head-hash"
              style={{
                display: "block",
                fontSize: "12px",
                lineHeight: 1.4,
                letterSpacing: "0",
                wordBreak: "break-all",
                overflowWrap: "anywhere",
                maxWidth: "340px",
                marginTop: "4px",
              }}
            >
              {chain?.chain_head_hash ?? "—"}
            </code>
          }
        />
        <Metric
          label="Epistemic gate"
          value={
            <span style={statusBadgeStyle("warn")}>claims_allowed: false</span>
          }
        />
      </div>

      <section className="panel" aria-label="Append governance event">
        <h2>Append governance event</h2>
        <p className="muted">
          Record a signed-ready governance checkpoint into{" "}
          <code>POST /api/v1/audit/append</code> and recompute the deterministic
          SHA-256 hash chain.
        </p>

        <form onSubmit={handleAppendEvent}>
          <div className="grid2" style={{ marginTop: "14px" }}>
            <label>
              Actor
              <input
                type="text"
                value={actor}
                onChange={(e) => setActor(e.target.value)}
                placeholder="operator@worldos.local"
                required
              />
            </label>

            <label>
              Event type
              <select
                value={eventType}
                onChange={(e) =>
                  setEventType(e.target.value as GovernanceEventType)
                }
              >
                <option value="governance_checkpoint">
                  governance_checkpoint
                </option>
                <option value="policy_freeze">policy_freeze</option>
                <option value="rollback_drill">rollback_drill</option>
                <option value="meaning_review_request">
                  meaning_review_request
                </option>
              </select>
            </label>

            <label>
              Target ID
              <input
                type="text"
                value={targetId}
                onChange={(e) => setTargetId(e.target.value)}
                placeholder="worldos-control-plane"
                required
              />
            </label>

            <label>
              Summary
              <input
                type="text"
                value={summary}
                onChange={(e) => setSummary(e.target.value)}
                placeholder="Verified closed-loop draft artifact chain"
                required
              />
            </label>
          </div>

          <div className="tools" style={{ marginTop: "16px" }}>
            <button type="submit" className="accent" disabled={busy}>
              Append audit event
            </button>
            {lastAppendedId && (
              <span className="muted" style={{ overflowWrap: "anywhere" }}>
                Appended event: <code>{lastAppendedId}</code>
              </span>
            )}
          </div>
        </form>

        <ErrorText value={error} />
      </section>

      <section
        className="section"
        aria-label="Live verification and tamper test workbench"
      >
        <span className="eyebrow">Cryptographic Verification Workbench</span>
        <h2 style={{ marginTop: "4px" }}>Live verification &amp; tamper test</h2>
        <p className="muted">
          Re-verify the live chain bundle server-side via{" "}
          <code>POST /api/v1/audit/verify</code>, or flip 1 hex character in the
          first entry&apos;s <code>payload_sha256</code> to prove fail-closed
          tamper detection.
        </p>

        <div className="tools" style={{ marginTop: "14px" }}>
          <button
            type="button"
            disabled={busy || !chain}
            onClick={() => void handleVerifyIntact()}
          >
            Verify intact chain
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleSimulateTamper()}
          >
            Simulate 1-byte tamper
          </button>
          <button
            type="button"
            disabled={!chain}
            onClick={handleDownloadBundle}
          >
            Download chain bundle JSON
          </button>
        </div>

        <p className="muted" style={{ fontSize: "13px", overflowWrap: "anywhere" }}>
          Offline CLI check:{" "}
          <code>python3 scripts/verify_audit_chain.py worldos-audit-chain.json</code>
        </p>

        {verifyResult && (
          <div
            className="panel"
            data-testid="audit-verify-result"
            style={{
              marginTop: "14px",
              borderLeft: verifyResult.valid
                ? "4px solid var(--ink)"
                : "4px solid var(--rust)",
              overflowWrap: "anywhere",
            }}
          >
            <span
              style={statusBadgeStyle(verifyResult.valid ? "ok" : "danger")}
            >
              {verifyResult.valid ? "VALID / INTACT" : "INVALID"}
            </span>{" "}
            <strong style={{ marginLeft: "8px" }}>
              Checked entries: {verifyResult.checked_entries}
            </strong>
            <div style={{ marginTop: "8px", fontSize: "13px" }}>
              Verified head:{" "}
              <code style={{ wordBreak: "break-all" }}>
                {verifyResult.chain_head_hash}
              </code>
              {verifyResult.error && (
                <div style={{ marginTop: "6px" }}>
                  Error: <code>{verifyResult.error}</code>
                </div>
              )}
            </div>
          </div>
        )}

        {tamperResult && (
          <div
            role="alert"
            className="alert"
            data-testid="audit-tamper-alert"
            style={{
              marginTop: "14px",
              borderLeft: "4px solid var(--rust)",
              overflowWrap: "anywhere",
            }}
          >
            <span style={statusBadgeStyle("danger")}>TAMPERED</span>{" "}
            <strong style={{ marginLeft: "8px" }}>
              Verification rejected (
              <code>
                first_broken_seq: {String(tamperResult.response.first_broken_seq)}
              </code>
              )
            </strong>
            <div style={{ marginTop: "8px" }}>
              {tamperResult.response.error ?? "Hash-chain mismatch detected."}
              {tamperResult.usedSynthetic && (
                <span>
                  {" "}
                  (Verified against a synthetic 1-entry sample because the live
                  ledger was empty.)
                </span>
              )}
            </div>
          </div>
        )}
      </section>

      <section className="section" aria-label="Audit chain ledger">
        <span className="eyebrow">Append-Only Artifact Ledger</span>
        <h2 style={{ marginTop: "4px" }}>Chain ledger entries</h2>

        <div
          className="panel"
          style={{
            overflowX: "auto",
            maxWidth: "100%",
          }}
        >
          <table
            data-testid="audit-entries"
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
                <th style={{ padding: "8px 10px 8px 0" }}>seq</th>
                <th style={{ padding: "8px 10px" }}>kind</th>
                <th style={{ padding: "8px 10px" }}>artifact_id</th>
                <th style={{ padding: "8px 10px" }}>prev_hash</th>
                <th style={{ padding: "8px 0 8px 10px" }}>entry_hash</th>
              </tr>
            </thead>
            <tbody>
              {chain && chain.entries.length > 0 ? (
                chain.entries.map((entry) => (
                  <tr
                    key={`${entry.seq}-${entry.entry_hash}`}
                    style={{
                      borderBottom: "1px solid rgba(29, 24, 21, 0.12)",
                      verticalAlign: "top",
                    }}
                  >
                    <td style={{ padding: "10px 10px 10px 0" }}>{entry.seq}</td>
                    <td style={{ padding: "10px", overflowWrap: "anywhere" }}>
                      <code>{entry.kind}</code>
                    </td>
                    <td style={{ padding: "10px", overflowWrap: "anywhere" }}>
                      <code>{entry.artifact_id}</code>
                    </td>
                    <td style={{ padding: "10px", fontFamily: "monospace" }}>
                      <code title={entry.prev_hash}>
                        {shortDigest(entry.prev_hash, 14)}
                      </code>
                    </td>
                    <td
                      style={{
                        padding: "10px 0 10px 10px",
                        fontFamily: "monospace",
                      }}
                    >
                      <code title={entry.entry_hash}>
                        {shortDigest(entry.entry_hash, 14)}
                      </code>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td
                    colSpan={5}
                    className="muted"
                    style={{ padding: "14px 0" }}
                  >
                    {loadingChain
                      ? "Loading cryptographic audit chain…"
                      : "No persisted artifacts in the chain yet. Append a governance event above to seal entry #1."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {chain?.epistemic_note && (
          <div
            className="alert"
            role="note"
            style={{ marginTop: "16px", marginBottom: 0 }}
          >
            <strong>Engine epistemic note:</strong> {chain.epistemic_note}
          </div>
        )}
      </section>
    </>
  );
}
