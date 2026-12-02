"use client";

import { useState } from "react";
import { useRead } from "@/lib/api";
import { ErrorText } from "./Shell";

type Score = {
  budget_pairs: number; strategy: string; conclusive: number; spent_pairs: number;
  misses: number; unnecessary_holds: number; loss: number;
};
type Report = {
  scores: Score[]; panels: {oracle: string}[]; sha256: string;
  protocol: {panel_size: number; allowed_failed_pairs: number; miss_cost: number; unnecessary_hold_cost: number};
};

export default function ReleaseBenchmark() {
  const [cap, setCap] = useState(2);
  const { data, error } = useRead<Report>("/picking/release-benchmark");
  if (!data) return <ErrorText value={error} />;
  const releaseCount = data.panels.filter(p => p.oracle === "RELEASE").length;
  return <section className="panel" aria-label="Release benchmark">
    <h2>Which trial order settles the release decision sooner?</h2>
    <p>Each of {data.panels.length} historical Berkeley checklists contains {data.protocol.panel_size} matched pairs.
      π0-FAST may fail at most {data.protocol.allowed_failed_pairs} full instructions per checklist.
      With every outcome revealed, {releaseCount} checklists qualified for release and {data.panels.length - releaseCount} required a hold.</p>
    <label>Matched-pair budget per checklist
      <input type="number" min={0} max={data.protocol.panel_size} step={1} value={cap}
        onChange={e => setCap(Math.min(data.protocol.panel_size, Math.max(0, Math.trunc(Number(e.target.value)))))} />
    </label>
    <div className="tablewrap"><table><thead><tr>
      <th>Trial order</th><th>Decisions settled</th><th>Pairs used</th><th>Missed failures</th><th>Unnecessary holds</th><th>Loss</th>
    </tr></thead><tbody>{data.scores.filter(s => s.budget_pairs === cap).map(s =>
      <tr key={s.strategy}><td>{s.strategy}</td><td>{s.conclusive} of {data.panels.length}</td>
      <td>{s.spent_pairs}</td><td>{s.misses}</td><td>{s.unnecessary_holds}</td><td>{s.loss}</td></tr>
    )}</tbody></table></div>
    <p>Unresolved checklists default to hold. A missed failure costs {data.protocol.miss_cost} units and
      an unnecessary hold costs {data.protocol.unnecessary_hold_cost}. Each pair uses one budget unit.
      Operator hours and deployment failure rates are unknown.</p>
  </section>;
}
