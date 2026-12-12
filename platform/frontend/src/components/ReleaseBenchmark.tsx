"use client";

import { useState } from "react";
import { useRead } from "@/lib/api";
import { ErrorText } from "./Shell";
import { base } from "@/lib/api";

export type Score = {
  budget_pairs: number; strategy: string; conclusive: number; spent_pairs: number;
  misses: number; unnecessary_holds: number; loss: number;
};
export type Report = {
  scores: Score[]; panels: {oracle: string}[]; sha256: string;
  protocol: {panel_size: number; allowed_failed_pairs: number; miss_cost: number; unnecessary_hold_cost: number};
};
export type Site = { site: string; eligible: number; unused_sessions: string[] } & Pick<Report, "panels" | "scores">;
export type Transfer = { sites: Site[]; scores: Score[]; hold_count: number; release_count: number };

export default function ReleaseBenchmark() {
  const [cap, setCap] = useState(2);
  const [cohort, setCohort] = useState("Berkeley");
  const { data, error } = useRead<Report>("/picking/release-benchmark");
  const transfer = useRead<Transfer>("/picking/site-transfer");
  if (!data) return <ErrorText value={error} />;
  const external = cohort !== "Berkeley";
  const site = transfer.data?.sites.find(s => s.site === cohort);
  const panels = site?.panels ?? data.panels;
  const pooled = cohort === "All separate sites";
  const releaseCount = pooled ? transfer.data!.release_count : panels.filter(p => p.oracle === "RELEASE").length;
  const count = pooled ? releaseCount + transfer.data!.hold_count : panels.length;
  const scores = pooled ? transfer.data!.scores : (site?.scores ?? data.scores);
  return <section className="panel" aria-label="Release benchmark">
    <h2>Which trial order settles the release decision sooner?</h2>
    <label>Evaluation cohort
      <select value={cohort} onChange={e => setCohort(e.target.value)}>
        <option>Berkeley</option>
        {transfer.data && <option>All separate sites</option>}
        {transfer.data?.sites.map(s => <option key={s.site}>{s.site}</option>)}
      </select>
    </label>
    <ErrorText value={transfer.error} />
    <p>{count} complete historical checklists of {data.protocol.panel_size} matched pairs each.
      π0-FAST may fail at most {data.protocol.allowed_failed_pairs} full instructions per checklist.
      With every outcome revealed, {releaseCount} checklists qualified for release and {count - releaseCount} required a hold.</p>
    {external && <p>{site ? site.unused_sessions.length : transfer.data!.sites.reduce((n, s) => n + s.unused_sessions.length, 0)} eligible sessions
      fell in incomplete site checklists. All sites used the frozen Berkeley forecasts.
      {" "}<a href={base + "/picking/site-transfer"}>Inspect source sessions and trial order</a>.</p>}
    <label>Matched-pair budget per checklist
      <input type="number" min={0} max={data.protocol.panel_size} step={1} value={cap}
        onChange={e => setCap(Math.min(data.protocol.panel_size, Math.max(0, Math.trunc(Number(e.target.value)))))} />
    </label>
    <div className="tablewrap"><table><thead><tr>
      <th>Trial order</th><th>Decisions settled</th><th>Pairs used</th><th>Missed failures</th><th>Unnecessary holds</th><th>Loss</th>
    </tr></thead><tbody>{scores.filter(s => s.budget_pairs === cap).map(s =>
      <tr key={s.strategy}><td>{s.strategy}</td><td>{s.conclusive} of {count}</td>
      <td>{s.spent_pairs}</td><td>{s.misses}</td><td>{s.unnecessary_holds}</td><td>{s.loss}</td></tr>
    )}</tbody></table></div>
    <p>Unresolved checklists default to hold. A missed failure costs {data.protocol.miss_cost} units and
      an unnecessary hold costs {data.protocol.unnecessary_hold_cost}. Each pair uses one budget unit.
      Operator hours and deployment failure rates are unknown.</p>
  </section>;
}
