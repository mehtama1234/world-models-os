"use client";
import { useState } from "react";
import { useRead } from "@/lib/api";
import { ErrorText } from "./Shell";
type Reference = {
  basis: string;
  source: string;
  cell: string;
  task: string;
  incumbent: string;
  candidate: string;
  forecast_sha256: string;
  rows: {
    pose: string;
    incumbent_forecast: number;
    candidate_forecast: number;
    incumbent_observed: number;
    candidate_observed: number;
    delta_error: number;
  }[];
  next_pose: string;
  next_revision: string;
  reason: string;
};
const pct = (n: number) => (100 * n).toFixed(0) + "%";
export default function PickingReference({
  onReplicate,
  busy,
}: {
  onReplicate: (key: string) => void;
  busy: boolean;
}) {
  const [key, setKey] = useState("standing-can-replication-1");
  const { data, error } = useRead<Reference>("/picking/reference");
  if (!data) return <ErrorText value={error} />;
  return (
    <section className="panel">
      <small>{data.basis}</small>
      <h2>
        {data.cell} · {data.task}
      </h2>
      <p>
        Pick success for {data.incumbent} and {data.candidate}. Each entry pairs
        a published simulation rate with the measured hardware rate.
      </p>
      <div className="tablewrap">
        <table>
          <thead>
            <tr>
              <th>Can pose</th>
              <th>Converged · sim / real</th>
              <th>15% · sim / real</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={r.pose}>
                <td>{r.pose}</td>
                <td>
                  {pct(r.incumbent_forecast)} / {pct(r.incumbent_observed)}
                </td>
                <td>
                  {pct(r.candidate_forecast)} / {pct(r.candidate_observed)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3>Recommended replication</h3>
      <p>
        Start with the {data.next_pose} can using {data.next_revision}, reset
        the can and repeat with {data.candidate}. {data.reason}
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onReplicate(key);
        }}
      >
        <label>
          Replication study key
          <input
            required
            maxLength={180}
            value={key}
            onChange={(e) => setKey(e.target.value)}
          />
        </label>
        <p>
          Planning allowance: one minute per run. Record elapsed cycle time
          independently.
        </p>
        <button disabled={busy}>Freeze replication predictions</button>
      </form>
      <details>
        <summary>Source and frozen forecast</summary>
        <p>
          <a href={data.source}>SIMPLER · Table IV</a>
        </p>
        <code className="hash">{data.forecast_sha256}</code>
        <p>
          The source reports aggregate pick success. Individual run logs and
          double-pick measurements require new trials.
        </p>
      </details>
    </section>
  );
}
