"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, base, useAction } from "@/lib/api";
import { ErrorText, Heading } from "@/components/Shell";

type Entry = {artifact: string; pilot_key?: string; study_key?: string; release_template?: boolean};
type Score = {physical_hours: number | null; pairs: number; misses: number | null;
  miss_denominator: number; hold_denominator: number; unnecessary_holds: number | null;
  reset_seconds: number | null; cycle_seconds: number | null;
  operator_seconds: number | null; inference_usd: number | null; loss: number | null};
type Job = {job: string; site?: string; task_family?: string; sample: string[];
  sample_size: number; frame_size: number; suggested_arm_order: string[];
  results: Record<string, {study_id: string; action: string; decision_delay_seconds: number | null; time_overrun: boolean}>;
  audit: {observations: Record<string, unknown>; estimated_field_rate: number | null;
    field_rate_bounds: number[]; verdict: string}};
type Report = {pilot: {pilot_id: string; metric: string; candidate: string; cell: string;
  incumbent: string; miss_cost: number; unnecessary_hold_cost: number; hours_reduction_target: number;
  data_handling: {consent_status: string; consent_record_ref: string; privacy_review_ref: string;
    retention_policy_ref: string; stored_scope: string; retention_enforced_by_worldos: boolean};
  protocol: {pilot_key: string; site?: string; task_family?: string; max_miss_rate: number;
    hours_reduction_target: number;
    max_field_failure_rate: number; agreement_ref: string; frame_source: string}};
  jobs: Job[]; collection_complete: boolean; target_status: string;
  scores: Record<string, Score>; hours_reduction: number | null;
  baseline_comparisons: Record<string, {hours_reduction: number | null; eligible: boolean | null;
    worldos_within_miss_tolerance: boolean | null; baseline_within_miss_tolerance: boolean | null;
    strata: {site: string; task_family: string; jobs: number; bad_jobs: number;
      worldos_misses: number | null; worldos_miss_denominator: number;
      worldos_miss_rate: number | null; baseline_misses: number | null;
      baseline_miss_denominator: number; baseline_miss_rate: number | null; eligible: boolean | null}[]}>};
const rate = (n: number | null) => n == null ? "Unknown" : (n * 100).toFixed(1) + "%";
const quantity = (n: number | null) => n == null ? "Unknown" : Number(n.toPrecision(4)).toString();

export default function Pilot() {
  const [pilots, setPilots] = useState<Entry[]>([]);
  const [studies, setStudies] = useState<Entry[]>([]);
  const [report, setReport] = useState<Report>();
  const [batches, setBatches] = useState(1);
  const [receipt, setReceipt] = useState("");
  const [error, setError] = useState("");
  const action = useAction();
  useEffect(() => {
    const abort = new AbortController();
    Promise.all([api<Entry[]>("/picking/pilots", undefined, abort.signal),
                 api<Entry[]>("/picking/studies", undefined, abort.signal)])
      .then(([p, s]) => { setPilots(p); setStudies(s.filter(row => row.release_template)); })
      .catch(e => {if (!abort.signal.aborted) setError(e.message);});
    return () => abort.abort();
  }, []);
  const path = "/picking/pilots";
  async function open(id: string) {
    const data = id ? await api<Report>(path + "/" + id) : undefined;
    setReport(data); setReceipt("");
  }
  function freeze(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const f = new FormData(event.currentTarget);
    const payload = {
      pilot_key: f.get("key"), agreement_ref: f.get("agreement"),
      ...(f.get("site") ? {site: f.get("site")} : {}),
      ...(f.get("taskFamily") ? {task_family: f.get("taskFamily")} : {}),
      consent_record_ref: f.get("consent"), privacy_review_ref: f.get("privacy"),
      retention_policy_ref: f.get("retention"), frame_source: f.get("source"),
      max_field_failure_rate: Number(f.get("fieldRate")) / 100, max_miss_rate: Number(f.get("missRate")) / 100,
      hours_reduction_target: Number(f.get("hoursTarget")) / 100,
      pair_cap: Number(f.get("cap")), max_test_seconds_per_arm: Number(f.get("seconds")),
      sample_size: Number(f.get("draw")),
      batches: Array.from({length: batches}, (_, i) => ({template_id: f.get("study" + i),
        ...(f.get("draw" + i) ? {sample_size: Number(f.get("draw" + i))} : {}),
        ...(f.get("site" + i) ? {site: f.get("site" + i)} : {}),
        ...(f.get("taskFamily" + i) ? {task_family: f.get("taskFamily" + i)} : {}),
        field_frame: String(f.get("frame" + i)).split(/\r?\n/).map(v => v.trim()).filter(Boolean)})),
    };
    void action.run(async () => {
      const created = await api<{pilot_id: string}>(path, payload);
      await open(created.pilot_id); setPilots(await api<Entry[]>(path));
    });
  }
  function audit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!report) return;
    const f = new FormData(event.currentTarget);
    void action.run(async () => {
      const next = await api<Report>(path + "/" + report.pilot.pilot_id + "/field", {
        physical_run_ref: f.get("ref"), operator: f.get("operator"),
        ...(f.get("episode_manifest_id") ? {episode_manifest_id: f.get("episode_manifest_id")} : {}),
        measured_at: new Date(String(f.get("when"))).toISOString(),
        cycle_seconds: Number(f.get("cycle")), items_lifted: Number(f.get("items")),
        intervened: f.get("intervened") === "on",
        ...(report.pilot.metric === "pick_success" ? {pick_succeeded: f.get("success") === "yes"} : {}),
      });
      setReport(next); setReceipt("");
    });
  }
  const pending = report?.jobs.flatMap(j => j.sample.filter(ref => !Object.prototype.hasOwnProperty.call(j.audit.observations, ref))) ?? [];
  return <>
    <Heading section="Physical evaluation" title="Pilot and field audit">
      Compare three trial orders under the same budget and reserve independent production picks to check their decisions.
    </Heading>
    <p><a href="/picking">Picking studies</a></p>
    <ErrorText value={error || action.error} />
    <label>Saved pilot<select disabled={action.busy} value={report?.pilot.pilot_id ?? ""}
      onChange={e => void action.run(() => open(e.target.value))}>
      <option value="">New pilot</option>{pilots.map(p => <option key={p.artifact} value={p.artifact}>{p.pilot_key}</option>)}
    </select></label>
    {!report ? <form className="panel" onSubmit={freeze}>
      <h2>Freeze the field protocol</h2>
      <p>Use one frozen release study as the template for each job batch. List future production run IDs from the partner’s sampling frame. WorldOS reserves those IDs and draws the audit sample at freeze.</p>
      <div className="grid2">
        <label>Pilot key<input required name="key" maxLength={180}/></label>
        <label>Partner agreement reference<input required name="agreement" maxLength={180}/></label>
        <label>Physical site ID (for manifest binding)<input name="site" maxLength={180}/></label>
        <label>Task family (for manifest binding)<input name="taskFamily" maxLength={180}/></label>
        <label>Consent record reference<input required name="consent" maxLength={180}/></label>
        <label>Privacy review reference<input required name="privacy" maxLength={180}/></label>
        <label>Retention policy reference<input required name="retention" maxLength={180}/></label>
        <label>Production sampling frame source<input required name="source" maxLength={180}/></label>
        <label>Maximum field failure rate (%)<input required type="number" name="fieldRate" min="0" max="99.999" step="any"/></label>
        <label>Agreed missed-regression tolerance (%)<input required type="number" name="missRate" min="0" max="99.999" step="any"/></label>
        <label>Minimum physical-hours reduction target (%)<input required type="number" name="hoursTarget" min="0" max="99.999" step="any" defaultValue="30"/></label>
        <label>Matched pairs per arm per batch<input required type="number" name="cap" min="1" max="24"/></label>
        <label>Physical seconds per arm per batch<input required type="number" name="seconds" min="0.001" step="any"/></label>
        <label>Default audit picks per batch<input required type="number" name="draw" min="1" max="1000"/></label>
      </div>
      {Array.from({length: batches}, (_, i) => <fieldset key={i}><legend>Job batch {i + 1}</legend>
        <label>Frozen study template<select required name={"study" + i} defaultValue="">
          <option value="">Choose a release study</option>{studies.map(s => <option key={s.artifact} value={s.artifact}>{s.study_key}</option>)}
        </select></label>
        <label>Physical site ID for this batch (optional override)<input name={"site" + i} maxLength={180}/></label>
        <label>Task family for this batch (optional override)<input name={"taskFamily" + i} maxLength={180}/></label>
        <label>Audit picks for this batch (optional override)<input type="number" name={"draw" + i} min="1" max="1000"/></label>
        <label>Production run IDs, one per line<textarea required name={"frame" + i}/></label>
      </fieldset>)}
      <div className="tools"><button type="button" disabled={batches >= 20} onClick={() => setBatches(batches + 1)}>Add batch</button>
      {batches > 1 && <button type="button" onClick={() => setBatches(batches - 1)}>Remove last batch</button>}
      <button disabled={action.busy}>Freeze pilot</button></div>
    </form> : <>
      <section className="panel"><h2>{report.pilot.protocol.pilot_key}</h2>
        <p>{report.pilot.incumbent} → {report.pilot.candidate} · {report.pilot.cell}
          {report.pilot.protocol.site && ` · ${report.pilot.protocol.site}`}
          {report.pilot.protocol.task_family && ` · ${report.pilot.protocol.task_family}`}
          {" · agreement "}{report.pilot.protocol.agreement_ref}</p>
        <p>Consent {report.pilot.data_handling.consent_status.toLowerCase().replaceAll("_", " ")} · consent record {report.pilot.data_handling.consent_record_ref} · privacy review {report.pilot.data_handling.privacy_review_ref} · retention policy {report.pilot.data_handling.retention_policy_ref}.</p>
        <p>{report.pilot.data_handling.stored_scope} Retention is not enforced by WorldOS.</p>
        <p>Field failure limit {rate(report.pilot.protocol.max_field_failure_rate)} · sampling frame {report.pilot.protocol.frame_source}.
          Missed-regression cost {report.pilot.miss_cost} · unnecessary-hold cost {report.pilot.unnecessary_hold_cost}.</p>
        <p>{rate(report.pilot.hours_reduction_target)} physical-hour savings target against both baselines · {report.target_status.replaceAll("_", " ").toLowerCase()}.
          Measured reduction versus checklist: {rate(report.baseline_comparisons.Checklist?.hours_reduction ?? report.hours_reduction)};
          versus frozen gap: {rate(report.baseline_comparisons["Frozen gap"]?.hours_reduction)}.
          Agreed miss tolerance: {rate(report.pilot.protocol.max_miss_rate)}.</p>
        <ul aria-label="Baseline eligibility">{["Checklist", "Frozen gap"].map(name => {
          const comparison = report.baseline_comparisons[name];
          const state = (value: boolean | null | undefined) => value == null ? "unknown" : value ? "within tolerance" : "outside tolerance";
          const assessment = comparison?.eligible == null ? "not yet assessable" : comparison.eligible ? "eligible" : "ineligible";
          return <li key={name}>{name}: WorldOS miss rate {state(comparison?.worldos_within_miss_tolerance)}; baseline miss rate {state(comparison?.baseline_within_miss_tolerance)}; comparison {assessment}.</li>;
        })}</ul>
        <div className="tablewrap"><table><caption>Miss tolerance by frozen site and task family</caption>
          <thead><tr><th>Baseline</th><th>Site</th><th>Task family</th><th>WorldOS misses / bad jobs</th><th>WorldOS rate</th>
            <th>Baseline misses / bad jobs</th><th>Baseline rate</th><th>Eligible</th></tr></thead>
          <tbody>{["Checklist", "Frozen gap"].flatMap(name => (report.baseline_comparisons[name]?.strata ?? []).map(row =>
            <tr key={name + row.site + row.task_family}><td>{name}</td><td>{row.site}</td><td>{row.task_family}</td>
              <td>{row.worldos_misses ?? "Unknown"} / {row.worldos_miss_denominator}</td><td>{rate(row.worldos_miss_rate)}</td>
              <td>{row.baseline_misses ?? "Unknown"} / {row.baseline_miss_denominator}</td><td>{rate(row.baseline_miss_rate)}</td>
              <td>{row.eligible == null ? "Unknown" : row.eligible ? "Eligible" : "Ineligible"}</td></tr>))}</tbody>
        </table></div>
        <div className="tablewrap"><table><thead><tr><th>Order</th><th>Pairs</th><th>Physical hours</th><th>Misses / bad jobs</th>
          <th>Unnecessary holds / good jobs</th><th>Loss</th><th>Cycle seconds</th><th>Reset seconds</th><th>Operator seconds</th><th>Inference USD</th></tr></thead><tbody>
          {Object.entries(report.scores).map(([name, s]) => <tr key={name}><td>{name}</td><td>{s.pairs}</td>
            <td>{quantity(s.physical_hours)}</td><td>{s.misses ?? "Unknown"} / {s.miss_denominator}</td>
            <td>{s.unnecessary_holds ?? "Unknown"} / {s.hold_denominator}</td><td>{quantity(s.loss)}</td>
            <td>{quantity(s.cycle_seconds)}</td><td>{quantity(s.reset_seconds)}</td>
            <td>{quantity(s.operator_seconds)}</td><td>{quantity(s.inference_usd)}</td></tr>)}</tbody></table></div>
        <p>Physical hours include cycle and reset time. Field audit picks are separate. The verdict applies to this pilot’s registered jobs and frames.</p>
        <div className="tools"><button disabled={action.busy} onClick={() => void action.run(() => open(report.pilot.pilot_id))}>Refresh measurements</button>
          <button disabled={action.busy} onClick={() => void action.run(async () => {
            const r = await api<{receipt_id: string}>(path + "/" + report.pilot.pilot_id + "/receipts", {});
            setReceipt(base + path + "/" + report.pilot.pilot_id + "/receipts/" + r.receipt_id);
          })}>Seal pilot report</button>{receipt && <a href={receipt}>Open sealed pilot report</a>}</div>
      </section>
      {report.jobs.map(j => <section className="panel" key={j.job}><h2>{j.job}</h2>
        <p>Audit stratum: {j.site ?? report.pilot.protocol.site ?? "site unknown"} · {j.task_family ?? report.pilot.protocol.task_family ?? "task family unknown"}</p>
        <p>Run each arm in the suggested order. Each physical run needs its own evidence reference.</p>
        <ol>{j.suggested_arm_order.map(name => <li key={name}><a href={"/picking?study=" + j.results[name].study_id}>{name}</a>
          {" · "}{j.results[name].action} · freeze-to-decision seconds {quantity(j.results[name].decision_delay_seconds)}
          {j.results[name].time_overrun && " · time cap exceeded"}</li>)}</ol>
        <p>Independent audit: {Object.keys(j.audit.observations).length} of {j.sample_size} sampled picks from {j.frame_size} opportunities.
          Estimated candidate failure rate {rate(j.audit.estimated_field_rate)}. Possible frame rate {j.audit.field_rate_bounds.map(rate).join(" to ")}.
          Field verdict {j.audit.verdict}.</p>
        <details><summary>Sampled production runs</summary><ul>{j.sample.map(ref =>
          <li key={ref}>{ref} · {Object.prototype.hasOwnProperty.call(j.audit.observations, ref) ? "recorded" : "awaiting observation"}</li>)}</ul></details>
      </section>)}
      {report.collection_complete && pending.length > 0 && <form className="panel" key={pending.length} onSubmit={audit}>
        <h2>Record a sampled production pick</h2>
        <label>Drawn production run<select name="ref">{pending.map(v => <option key={v}>{v}</option>)}</select></label>
        <label>Episode manifest ID (required for production outcomes)<input name="episode_manifest_id" maxLength={100}/></label>
        <label>Field operator<input required name="operator"/></label>
        <label>Field measurement time (local)<input required type="datetime-local" name="when" step="any"/></label>
        <label>Field cycle seconds<input required type="number" name="cycle" min=".001" step="any"/></label>
        <label>Field items lifted<input required type="number" name="items" min="0" max="100"/></label>
        <label><input type="checkbox" name="intervened"/> Field operator intervened</label>
        {report.pilot.metric === "pick_success" && <label>Field pick succeeded<select required name="success" defaultValue="">
          <option value="">Choose outcome</option><option value="yes">Yes</option><option value="no">No</option></select></label>}
        <button disabled={action.busy}>Record field outcome</button>
      </form>}
    </>}
  </>;
}
