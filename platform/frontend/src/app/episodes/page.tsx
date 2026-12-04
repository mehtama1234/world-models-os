"use client";

import { FormEvent, useState } from "react";
import { api, S, useAction } from "@/lib/api";
import { ErrorText, Heading } from "@/components/Shell";

type ManifestReceipt = {
  episode_manifest_id: string;
  manifest_sha256: string;
  source_episode_sha256: string;
  study_ref: string | null;
  trial_ref: string | null;
  source_hash_status: string;
  source_verification_receipt_ref: string | null;
  source_verification_receipt_sha256: string | null;
  source_verification_claimed_source_sha256: string | null;
  source_verification_receipt_link_status: string;
  source_verification_receipt_content_status: string;
  consent_status: string;
  privacy_review_status: string;
  retention_status: string;
  field_validation_status: string;
  raw_media_accepted: false;
  retention_enforced_by_worldos: false;
};

function localDateTime() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
}

export default function EpisodesPage() {
  const action = useAction();
  const [receipt, setReceipt] = useState<ManifestReceipt>();
  const [receiptLinkError, setReceiptLinkError] = useState("");
  const [trialLinkError, setTrialLinkError] = useState("");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const recordedAt = new Date(String(form.get("recorded_at"))).toISOString();
    const trialFields = {
      study_ref: String(form.get("study_ref") || "").trim(),
      trial_ref: String(form.get("trial_ref") || "").trim(),
    };
    const filledTrialFields = Object.values(trialFields).filter(Boolean).length;
    if (filledTrialFields !== 0 && filledTrialFields !== 2) {
      setTrialLinkError("Enter the study and trial references together, or leave both blank.");
      return;
    }
    setTrialLinkError("");
    const receiptFields = {
      source_verification_receipt_ref: String(form.get("source_verification_receipt_ref") || "").trim(),
      source_verification_receipt_sha256: String(form.get("source_verification_receipt_sha256") || "").trim(),
      source_verification_claimed_source_sha256: String(form.get("source_verification_claimed_source_sha256") || "").trim(),
    };
    const filledReceiptFields = Object.values(receiptFields).filter(Boolean).length;
    if (filledReceiptFields !== 0 && filledReceiptFields !== 3) {
      setReceiptLinkError("Fill in the receipt reference and both hashes together, or leave all three blank.");
      return;
    }
    const sourceEpisodeSha256 = String(form.get("source_episode_sha256"));
    if (filledReceiptFields === 3 && receiptFields.source_verification_claimed_source_sha256 !== sourceEpisodeSha256) {
      setReceiptLinkError("The source hash recorded in the receipt must match the source episode SHA-256.");
      return;
    }
    setReceiptLinkError("");
    const manifest: S["EpisodeManifest"] = {
      site: String(form.get("site")),
      task_family: String(form.get("task_family")),
      episode_id: String(form.get("episode_id")),
      source_episode_sha256: sourceEpisodeSha256,
      physical_run_ref: String(form.get("physical_run_ref")),
      policy_revision: String(form.get("policy_revision")),
      setup_id: String(form.get("setup_id")),
      sampling_frame_ref: String(form.get("sampling_frame_ref")),
      recorded_at: recordedAt,
      consent_record_ref: String(form.get("consent_record_ref")),
      privacy_review_ref: String(form.get("privacy_review_ref")),
      retention_policy_ref: String(form.get("retention_policy_ref")),
      ...(filledTrialFields === 2 ? trialFields : {}),
      ...(filledReceiptFields === 3 ? receiptFields : {}),
    };
    void action.run(async () => {
      setReceipt(await api<ManifestReceipt>("/episodes", manifest));
    });
  }

  return <>
    <Heading section="Physical evidence · Metadata only" title="Register an episode manifest">
      Record lineage and governance references for a physical run. WorldOS stores metadata only; it does not accept media or verify operator-supplied hashes, receipt contents, or consent.
    </Heading>
    <ErrorText value={trialLinkError || receiptLinkError || action.error} />
    <form className="panel" onSubmit={submit}>
      <h2>Source and experiment identity</h2>
      <div className="grid2">
        <label>Site ID<input required name="site" maxLength={120} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Task family<input required name="task_family" maxLength={120} /></label>
        <label>Episode ID<input required name="episode_id" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Source episode SHA-256<input required name="source_episode_sha256" minLength={64} maxLength={64} pattern="[0-9a-f]{64}" /></label>
        <label>Physical run reference<input required name="physical_run_ref" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Policy revision<input required name="policy_revision" maxLength={180} /></label>
        <label>Setup ID<input required name="setup_id" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Sampling frame reference<input required name="sampling_frame_ref" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Study reference (required for linked observations)<input name="study_ref" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Trial reference (required for linked observations)<input name="trial_ref" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Recorded at<input required name="recorded_at" type="datetime-local" defaultValue={localDateTime()} /></label>
      </div>
      <h2>Partner source-verification receipt (optional)</h2>
      <p>Use the receipt's opaque reference, the receipt file's SHA-256, and the source SHA-256 it reports. Enter all three together. WorldOS records the link but does not fetch or verify the receipt, and it keeps the source hash unverified. For a physical observation, also enter the exact study and trial references together; the linked observation must use those same values.</p>
      <div className="grid2">
        <label>Receipt reference<input name="source_verification_receipt_ref" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Receipt SHA-256<input name="source_verification_receipt_sha256" minLength={64} maxLength={64} pattern="[0-9a-f]{64}" /></label>
        <label>Source SHA-256 recorded in receipt<input name="source_verification_claimed_source_sha256" minLength={64} maxLength={64} pattern="[0-9a-f]{64}" /></label>
      </div>
      <h2>Governance references</h2>
      <p>Use opaque reference IDs. These references document operator reports; they are not approvals verified by WorldOS.</p>
      <div className="grid2">
        <label>Consent record reference<input required name="consent_record_ref" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Privacy review reference<input required name="privacy_review_ref" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
        <label>Retention policy reference<input required name="retention_policy_ref" maxLength={300} pattern="[A-Za-z0-9][A-Za-z0-9_.@-]*" /></label>
      </div>
      <button disabled={action.busy}>{action.busy ? "Registering…" : "Register metadata manifest"}</button>
    </form>
    {receipt && <section className="panel" aria-live="polite">
      <h2>Manifest registered</h2>
      <p>Manifest ID for the matching picking observation:</p>
      <p><code data-testid="episode-manifest-id">{receipt.episode_manifest_id}</code></p>
      <p>Manifest SHA-256: <code>{receipt.manifest_sha256}</code></p>
      <ul>
        {receipt.study_ref && receipt.trial_ref && <li>Frozen trial link: study <code>{receipt.study_ref}</code>; trial <code>{receipt.trial_ref}</code></li>}
        <li>Source hash: {receipt.source_hash_status}</li>
        <li>Source-verification receipt: {receipt.source_verification_receipt_link_status}; content: {receipt.source_verification_receipt_content_status}</li>
        {receipt.source_verification_receipt_ref && <li>Receipt reference: <code>{receipt.source_verification_receipt_ref}</code>; receipt SHA-256: <code>{receipt.source_verification_receipt_sha256}</code>; claimed source SHA-256: <code>{receipt.source_verification_claimed_source_sha256}</code></li>}
        <li>Consent: {receipt.consent_status}</li>
        <li>Privacy review: {receipt.privacy_review_status}</li>
        <li>Retention: {receipt.retention_status}; enforced by WorldOS: {String(receipt.retention_enforced_by_worldos)}</li>
        <li>Field validation: {receipt.field_validation_status}</li>
      </ul>
      <p>Raw media accepted: {String(receipt.raw_media_accepted)}. Copy the manifest ID into the paired-trial or pilot field-outcome form for the matching physical run. The receipt reference and digest are claims supplied by the operator; WorldOS did not fetch the receipt.</p>
    </section>}
  </>;
}
