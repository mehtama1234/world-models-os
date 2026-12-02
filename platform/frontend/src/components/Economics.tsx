"use client";
import { useState } from "react";
import { S, useRead } from "@/lib/api";
import { Slider, ErrorText } from "./Shell";
export default function Economics() {
  const [hour, setHour] = useState(3),
    [use, setUse] = useState(0.7),
    [batch, setBatch] = useState(1);
  const { data, error } = useRead<S["Budget"]>(
    `/economics?hourly=${hour}&utilization=${use}&batch=${batch}`,
  );
  return (
    <section className="section">
      <span className="eyebrow">Serving budget</span>
      <h2>Compute economics</h2>
      <div className="controls">
        <div>
          <Slider
            label="GPU hourly price · USD"
            min={0}
            max={12}
            step={0.25}
            value={hour}
            onChange={setHour}
          />
          <Slider
            label="Utilization"
            min={0.1}
            max={1}
            step={0.05}
            value={use}
            onChange={setUse}
          />
          <Slider
            label="Batch size"
            min={1}
            max={16}
            value={batch}
            onChange={setBatch}
          />
        </div>
        <div>
          <ErrorText value={error} />
          <div className="tablewrap">
            <table>
              <thead>
                <tr>
                  <th>Method</th>
                  <th>Evaluations</th>
                  <th>KV · MB</th>
                  <th>Time · ms</th>
                  <th>USD / 1k</th>
                </tr>
              </thead>
              <tbody>
                {data?.rows.map((r) => (
                  <tr key={r.method}>
                    <td>{r.method}</td>
                    <td>{r.nfe_steps}</td>
                    <td>{r.kv_cache_mb}</td>
                    <td>{r.service_ms.toFixed(0)}</td>
                    <td>{r.cost_per_1000.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted">{data?.basis}</p>
        </div>
      </div>
    </section>
  );
}
