"use client";
import { useState } from "react";
import { ErrorText, Heading } from "@/components/Shell";
import { base, useRead } from "@/lib/api";

type Step = {state: string; spent_pairs: number; next_session?: string; criterion?: string;
  success_bounds: number[]; loss_bounds: number[]};
type Panel = {site: string; sessions: string[]; reference: string; absolute_only: string;
  hindsight: {pairs: number; eligible_first_sessions: string[]};
  counts: Record<string, number>; runs: Record<string, Step[]>};
type Row = {session: string; instruction: string; condition: string; source_sha256: string;
  attempts: Record<string, {success: number; slot: string}>};
type Score = {strategy: string; budget: number; conclusive: number; spent_pairs: number; missed: number;
  unnecessary_holds: number; hold_jobs: number; release_jobs: number; loss: number};
type Replay = {dataset: string; revision: string; policies: string[]; registration: string; sha256: string;
  joint_outcomes: Record<string, number>; hindsight_pairs: number; first_hits: Record<string, number>;
  guard_changed: number; panels: Panel[]; scores: Score[]; sessions: Row[]; tails: string[]; embargo: string[];
  forecast: {calibration: string[]; predictions: Record<string, Record<string, number>>};
  protocol: {pairs: number; required_successes: number; loss_limit: number; miss_cost: number; unnecessary_hold_cost: number}};

export default function Promotion() {
  const {data, error} = useRead<Replay>("/picking/promotion-replay");
  const [budget, setBudget] = useState(2), [selected, setSelected] = useState(0);
  const [changedOnly, setChangedOnly] = useState(false);
  const panels = data?.panels.filter(p => !changedOnly || p.absolute_only !== p.reference) ?? [];
  const panel = panels[selected];
  const rows = new Map(data?.sessions.map(r => [r.session, r]));
  return <>
    <Heading section="Physical evaluation" title="Paired policy promotion">
      Compare the gains and losses hidden inside a change in a policy’s overall success rate.
    </Heading>
    <p><a href="/picking">Freeze a picking study</a></p>
    <ErrorText value={error}/>
    {!data && !error && <p>Loading the registered hardware replay…</p>}
    {data && <>
      <section className="panel">
        <h2>Promotion rule</h2>
        <p>Incumbent <strong>{data.policies[0]}</strong> · candidate <strong>{data.policies[1]}</strong>.</p>
        <p>The candidate must complete at least {data.protocol.required_successes} of {data.protocol.pairs} tasks.
          It may lose at most {data.protocol.loss_limit} task the incumbent completed.</p>
        <p>{data.forecast.calibration.length} matched sessions supplied the forecasts. {data.panels.length} complete
          site checklists supplied the reference decisions. {data.embargo.length} sessions overlapped calibration time
          and {data.tails.length} fell outside complete checklists.</p>
        <p>The paired loss limit changed {data.guard_changed} reference decisions relative to the job floor alone.</p>
        <p>Across the evaluation pairs, only the incumbent completed {data.joint_outcomes.candidate_losses} tasks,
          only the candidate completed {data.joint_outcomes.candidate_wins}, both completed {data.joint_outcomes.both_pass},
          and both failed {data.joint_outcomes.both_fail}.</p>
        <a href={"https://github.com/mehtama1234/world-models-os/blob/" + data.registration + "/vision/PAIRED-PROMOTION-PROTOCOL.md"}>Frozen protocol</a>
        {" · "}<a href={base + "/picking/promotion-replay"}>Download replay and source hashes</a>
      </section>
      <section className="panel" aria-label="Equal-budget comparison">
        <h2>Equal-budget comparison</h2>
        <label>Matched pairs available per checklist
          <input type="range" min="0" max={data.protocol.pairs} value={budget} onChange={e => setBudget(Number(e.target.value))}/>
          <output>{budget} pairs</output></label>
        <div className="tablewrap"><table><thead><tr><th>Trial order</th><th>Conclusive jobs</th><th>Pairs used</th>
          <th>Missed holds / hold jobs</th><th>Unnecessary holds / release jobs</th><th>Loss</th></tr></thead><tbody>
          {data.scores.filter(s => s.budget === budget).map(s => <tr key={s.strategy}><td>{s.strategy}</td>
            <td>{s.conclusive} / {data.panels.length}</td><td>{s.spent_pairs}</td><td>{s.missed} / {s.hold_jobs}</td>
            <td>{s.unnecessary_holds} / {s.release_jobs}</td><td>{s.loss}</td></tr>)}</tbody></table></div>
        <p>Unresolved jobs default to hold. A missed hold costs {data.protocol.miss_cost} relative units and an unnecessary hold costs{" "}
          {data.protocol.unnecessary_hold_cost}. One matched pair costs two archived attempts. Physical hours are unknown.</p>
        <details><summary>First choices compared with hindsight</summary>
          <p>After revealing every physical outcome, the shortest proofs total {data.hindsight_pairs} pairs.
            Several trials may start a shortest proof.</p>
          <ul>{Object.entries(data.first_hits).map(([name, n]) => <li key={name}>{name} · {n} of {data.panels.length} first choices could start a shortest proof.</li>)}</ul>
        </details>
      </section>
      {panel && <section className="panel"><h2>Inspect a checklist</h2>
        {data.guard_changed > 0 && <label><input type="checkbox" checked={changedOnly}
          onChange={e => {setChangedOnly(e.target.checked); setSelected(0);}}/> Only decisions changed by the paired loss limit</label>}
        <label>Site and checklist<select value={selected} onChange={e => setSelected(Number(e.target.value))}>
          {panels.map((p, i) => <option key={p.sessions[0]} value={i}>{p.site} · {p.sessions[0].slice(0, 8)}</option>)}
        </select></label>
        {Object.entries(panel.runs).map(([name, trace]) => {
          const step = trace[Math.min(budget, trace.length - 1)];
          return <p key={name}><strong>{name}</strong> · {step.state} after {step.spent_pairs} pairs.
            {" "}Possible candidate successes {step.success_bounds.join("–")} · incumbent-only successes {step.loss_bounds.join("–")}.
            {step.next_session && <> Next scheduled task <em>{rows.get(step.next_session)?.instruction}</em>.</>}</p>;
        })}
        <details><summary>Reveal full hardware outcomes and audited verdict</summary>
          <p>Job floor alone · {panel.absolute_only}. Both requirements · {panel.reference}.</p>
          <p>Candidate wins {panel.counts.candidate_wins} · incumbent wins {panel.counts.candidate_losses} ·
            joint successes {panel.counts.both_pass} · joint failures {panel.counts.both_fail}.</p>
          <p>The fastest proof using the measured outcomes took {panel.hindsight.pairs} pairs.
            Any of {panel.hindsight.eligible_first_sessions.length} first tasks could start such a proof.</p>
          <ul>{Object.entries(panel.runs).map(([name, trace]) =>
            <li key={name}>{name} · {panel.hindsight.eligible_first_sessions.includes(trace[0].next_session ?? "")
              ? "first choice could start a fastest proof" : "first choice required extra pairs"} · {trace.at(-1)?.spent_pairs} pairs used.</li>)}</ul>
          <div className="tablewrap"><table><thead><tr><th>Hardware task</th>{data.policies.map(p =>
            <th key={p}>{p} forecast / measured</th>)}</tr></thead><tbody>
            {panel.sessions.map(id => {const r = rows.get(id)!; return <tr key={id}>
              <td><a href={data.dataset + "/blob/" + data.revision + "/evaluation_sessions/" + id + "/metadata.yaml"}>{r.instruction}</a></td>
              {data.policies.map(p => <td key={p}>{Math.round(100 * data.forecast.predictions[r.condition][p])}% /{" "}
                {r.attempts[p].success ? "pass" : "fail"}</td>)}</tr>;})}
          </tbody></table></div></details>
      </section>}
    </>}
  </>;
}
