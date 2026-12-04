"use client";

import { FormEvent, useState } from "react";
import { api, S, useAction } from "@/lib/api";
import { ErrorText, Heading } from "@/components/Shell";

type ManifestReceipt = {
  episode_manifest_id: string;
  manifest_sha256: string;
  source_hash_status: string;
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

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const recordedAt = new Date(String(form.get("recorded_at"))).toISOString();
    const manifest: S["EpisodeManifest"] = {
      site: String(form.get("site")),
      task_family: String(form.get("task_family")),
      episode_id: String(form.get("episode_id")),
      source_episode_sha256: String(form.get("source_episode_sha256")),
      physical_run_ref: String(form.get("physical_run_ref")),
      policy_revision: String(form.get("policy_revision")),
      setup_id: String(form.get("setup_id")),
      sampling_frame_ref: String(form.get("sampling_frame_ref")),
      recorded_at: recordedAt,
      consent_record_ref: String(form.get("consent_record_ref")),
      privacy_review_ref: String(form.get("privacy_review_ref")),
      retention_policy_ref: String(form.get("retention_policy_ref")),
    };
    void action.run(async () => {
      setReceipt(await api<ManifestReceipt>("/episodes", manifest));
    });
  }

  return <>
    <Heading section="Physical evidence · Metadata only" title="Register an episode manifest">
      Record lineage and governance references for a physical run. WorldOS stores metadata only; it does not accept media or verify operator-supplied hashes and consent.
    </Heading>
    <ErrorText value={action.error} />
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
        <label>Recorded at<input required name="recorded_at" type="datetime-local" defaultValue={localDateTime()} /></label>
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
        <li>Source hash: {receipt.source_hash_status}</li>
        <li>Consent: {receipt.consent_status}</li>
        <li>Privacy review: {receipt.privacy_review_status}</li>
        <li>Retention: {receipt.retention_status}; enforced by WorldOS: {String(receipt.retention_enforced_by_worldos)}</li>
        <li>Field validation: {receipt.field_validation_status}</li>
      </ul>
      <p>Raw media accepted: {String(receipt.raw_media_accepted)}. Copy the manifest ID into the paired-trial or pilot field-outcome form for the matching physical run.</p>
    </section>}
  </>;
}
