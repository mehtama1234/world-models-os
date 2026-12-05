"use client";
import { useEffect, useState } from "react";
import { api, useAction } from "@/lib/api";
import { ErrorText, Heading } from "@/components/Shell";

type Finding = { paper_id: string; title: string; [key: string]: unknown };
type Ledger = { papers: Finding[] };
type Receipt = { review_id: string; target_id: string; target_type: string; decision: string;
  reviewer_identity: string; rationale: string; receipt_sha256: string; claims_allowed: false;
  qualification_evidence_status?: "OPERATOR_SUPPLIED_UNVERIFIED" | "NOT_PROVIDED";
  conflict_check_evidence_status?: "OPERATOR_SUPPLIED_CLEAR_UNVERIFIED" | "NOT_PROVIDED" };
type ChainStatus = "checking" | "verified" | "failed" | "unavailable";
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") return `{${Object.entries(value as Record<string, unknown>).sort(([a],[b])=>a<b?-1:a>b?1:0).map(([k,v])=>`${JSON.stringify(k)}:${canonical(v)}`).join(",")}}`;
  return JSON.stringify(value);
}
async function digest(value: unknown) {
  const bytes = new TextEncoder().encode(canonical(value));
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(hash)].map(x=>x.toString(16).padStart(2,"0")).join("");
}
export default function ReviewPage() {
  const [papers,setPapers]=useState<Finding[]>([]),[selected,setSelected]=useState("");
  const [receipts,setReceipts]=useState<Receipt[]>([]),[reviewer,setReviewer]=useState("");
  const [decision,setDecision]=useState("Accept"),[rationale,setRationale]=useState("");
  const [qualificationPolicy,setQualificationPolicy]=useState("");
  const [qualificationPolicySha,setQualificationPolicySha]=useState("");
  const [eligibilityRef,setEligibilityRef]=useState(""),[eligibilitySha,setEligibilitySha]=useState("");
  const [conflictRef,setConflictRef]=useState(""),[conflictSha,setConflictSha]=useState("");
  const [conflictStatus,setConflictStatus]=useState("unknown");
  const [reviewerToken,setReviewerToken]=useState("");
  const [chainStatus,setChainStatus]=useState<ChainStatus>("checking");
  const [error,setError]=useState(""); const action=useAction();
  const finding=papers.find(p=>p.paper_id===selected);
  async function refresh(){
    setChainStatus("checking");
    let ledger: Ledger;
    let history: Receipt[];
    try {
      [ledger,history]=await Promise.all([api<Ledger>("/papers"),api<Receipt[]>("/reviews")]);
    } catch (refreshError) {
      setChainStatus("unavailable");
      throw refreshError;
    }
    setPapers(ledger.papers); setReceipts(history);
    if(!selected&&ledger.papers[0])setSelected(ledger.papers[0].paper_id);
    try {
      const verification=await api<{chain_valid:boolean}>("/reviews/verify-chain");
      setChainStatus(verification.chain_valid ? "verified" : "failed");
    } catch { setChainStatus("unavailable"); }
  }
  useEffect(()=>{void refresh().catch(e=>setError(String(e)));},[]);
  return <>
    <Heading section="WorldOS v5 · Governance" title="Human Meaning Review">Review the exact content hash that you read. This receipt records editorial judgment only; it does not change source files, technical gates, or passport status.</Heading>
    <ErrorText value={error||action.error}/>
    <section className="panel"><h2>Review a pinned research finding</h2>
      <div className="controls"><label>Finding<select value={selected} onChange={e=>setSelected(e.target.value)}>{papers.map(p=><option key={p.paper_id} value={p.paper_id}>{p.title}</option>)}</select></label>
      <label>Reviewer identity<input value={reviewer} onChange={e=>setReviewer(e.target.value)} placeholder="Name or organization identity"/></label>
      <label>Reviewer identity-provider access token<input type="password" autoComplete="off" value={reviewerToken} onChange={e=>setReviewerToken(e.target.value)} placeholder="Used for this submission only"/></label>
      <label>Decision<select value={decision} onChange={e=>setDecision(e.target.value)}><option>Accept</option><option>Revise</option><option>Reject</option></select></label></div>
      <div className="controls"><label>Qualification policy reference<input value={qualificationPolicy} onChange={e=>setQualificationPolicy(e.target.value)} placeholder="evidence://review/policy"/></label>
      <label>Qualification policy SHA-256<input value={qualificationPolicySha} onChange={e=>setQualificationPolicySha(e.target.value)} placeholder="64 lowercase hex characters"/></label>
      <label>Eligibility evidence reference<input value={eligibilityRef} onChange={e=>setEligibilityRef(e.target.value)} placeholder="evidence://review/eligibility"/></label>
      <label>Eligibility evidence SHA-256<input value={eligibilitySha} onChange={e=>setEligibilitySha(e.target.value)} placeholder="64 lowercase hex characters"/></label></div>
      <div className="controls"><label>Conflict-check evidence reference<input value={conflictRef} onChange={e=>setConflictRef(e.target.value)} placeholder="evidence://review/conflict-check"/></label>
      <label>Conflict-check SHA-256<input value={conflictSha} onChange={e=>setConflictSha(e.target.value)} placeholder="64 lowercase hex characters"/></label>
      <label>Conflict check<select value={conflictStatus} onChange={e=>setConflictStatus(e.target.value)}><option value="unknown">Unknown</option><option value="clear">Clear</option><option value="conflict">Conflict</option></select></label></div>
      <p>Qualification and conflict references are operator supplied. WorldOS does not verify the evidence, reviewer qualifications, independence, or identity-provider role.</p>
      <label>Rationale<textarea value={rationale} onChange={e=>setRationale(e.target.value)} rows={4}/></label>
      <p>Content SHA-256: <code>{finding ? "Computed at submission from the selected ledger entry" : "Loading"}</code></p>
      <button disabled={action.busy||!finding||!reviewer||!reviewerToken||!rationale} onClick={()=>void action.run(async()=>{const content_sha256=await digest(finding);await api("/reviews",{target_type:"finding",target_id:finding!.paper_id,content_sha256,decision,reviewer_identity:reviewer,rationale,qualification_policy_ref:qualificationPolicy.trim()||null,qualification_policy_sha256:qualificationPolicySha.trim()||null,eligibility_evidence_ref:eligibilityRef.trim()||null,eligibility_evidence_sha256:eligibilitySha.trim()||null,conflict_check_ref:conflictRef.trim()||null,conflict_check_sha256:conflictSha.trim()||null,conflict_status:conflictStatus||null},undefined,{"X-WorldOS-Reviewer-Token":`Bearer ${reviewerToken}`});setReviewerToken("");await refresh();})}>Save review receipt</button>
    </section>
    <section className="panel"><h2>Append-only review receipts</h2>
      <p role={chainStatus === "failed" || chainStatus === "unavailable" ? "alert" : "status"} aria-live="polite">
        Review chain integrity: {chainStatus}.
        {chainStatus === "failed" ? " Do not rely on these receipts until the chain is investigated." : ""}
        {chainStatus === "unavailable" ? " Verification is unavailable; do not rely on these receipts." : ""}
      </p>
      <div className="tablewrap"><table><thead><tr><th>Decision</th><th>Target</th><th>Reviewer</th><th>Qualification and conflict evidence</th><th>Receipt SHA-256</th></tr></thead><tbody>{receipts.map(r=><tr key={r.review_id}><td>{r.decision}</td><td>{r.target_type}: {r.target_id}</td><td>{r.reviewer_identity}<br/>{r.rationale}</td><td>Qualification: {r.qualification_evidence_status??"NOT_PROVIDED"}<br/>Conflict check: {r.conflict_check_evidence_status??"NOT_PROVIDED"}</td><td><code>{r.receipt_sha256}</code></td></tr>)}</tbody></table></div><p>All drafts remain <code>draft_awaiting_meaning_review</code> and <code>claims_allowed: false</code> until the governed human process updates the source of truth.</p></section>
  </>;
}
