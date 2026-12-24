"use client";

import { useRead } from "@/lib/api";
import { ErrorText } from "./Shell";
import HeldOutChart from "./HeldOutChart";

type Session = {
  session: string;
  instruction: string;
  condition: string;
  start: string;
  attempts: Record<string, { success: number }>;
};
type Replay = {
  selected: string;
  best_observed: string[];
  hit: boolean;
  forecast: { policies: string[]; cutoff: string; first_policy: string };
  rows: {
    condition: string;
    probabilities: number[];
    held_out_wins: number[];
    held_out_pairs: number;
  }[];
  next_pair: Session;
  sessions: Session[];
  dataset: string;
  revision: string;
  forecast_sha256: string;
};
const percent = (value: number) => (100 * value).toFixed(1) + "%";

export default function PickingReplay() {
  const { data, error } = useRead<Replay>("/picking/replay");
  if (!data) return <ErrorText value={error} />;
  const { forecast, next_pair: next } = data;
  const source = data.dataset + "/blob/" + data.revision + "/evaluation_sessions/";
  return (
    <section className="panel" aria-label="RoboArena replay">
      <small>RoboArena · Berkeley · historical hardware replay</small>
      <h2>Did WorldOS pick the right next trial?</h2>
      <p><strong>{data.hit ? "Hit" : "Miss"}.</strong> WorldOS chose {data.selected}.
        {" "}{data.best_observed.join(" and ")} had the largest observed success-rate gap.</p>
      <p>We froze forecasts using sessions completed before {forecast.cutoff.slice(0, 10)} UTC.
        Each destination had equal trial cost. The two numbers in each column follow policy order:
        {" "}{forecast.policies.join(" / ")}. Success means completing the full instruction.</p>
      <div className="tablewrap"><table>
        <thead><tr><th>Destination</th><th>Frozen success</th><th>Held-out successes / attempts</th></tr></thead>
        <tbody>{data.rows.map(r => <tr key={r.condition}>
          <td>{r.condition}</td><td>{r.probabilities.map(percent).join(" / ")}</td>
          <td>{r.held_out_wins.map(n => n + " of " + r.held_out_pairs).join(" / ")}</td>
        </tr>)}</tbody>
      </table></div>
      <HeldOutChart rows={data.rows} policies={forecast.policies} best={data.best_observed} />
      <p>The first matching later session was “{next.instruction}”. WorldOS would start with
        {" "}{forecast.first_policy}. In the log, {forecast.policies.map(p =>
        p + " " + (next.attempts[p].success ? "succeeded" : "failed")).join(" and ")}.
        {" "}<a href={source + next.session + "/metadata.yaml"}>Inspect the original session</a>.</p>
      <p>The sample covers one site and three destination groups. Objects and resets vary within each group.</p>
      <details><summary>Audit the {data.sessions.length} matched sessions</summary>
        <p>Frozen forecast SHA-256 <code style={{overflowWrap: "anywhere"}}>{data.forecast_sha256}</code></p>
        <ul>{data.sessions.map(r => <li key={r.session}>
          <a href={source + r.session + "/metadata.yaml"}>{r.start.slice(0, 10)} · {r.instruction}</a>
          {" · "}{forecast.policies.map(p => r.attempts[p].success ? "success" : "failure").join(" / ")}
        </li>)}</ul>
      </details>
    </section>
  );
}
