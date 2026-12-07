"use client";
import { useEffect, useState } from "react";
import { api, S } from "@/lib/api";
import { ErrorText } from "./Shell";

type MethodId = "video_diffusion" | "flow_map" | "fast_wam" | "latent_jepa";
type MethodScenario = {
  method: MethodId;
  evaluations: number;
  compute_ms_per_evaluation: number;
  memory_traffic_mb_per_evaluation: number;
  peak_memory_mb_at_batch: number | null;
  basis: "illustrative" | "target_measurement";
  source_ref: string | null;
  source_sha256: string | null;
};
type Scenario = {
  comparison_unit: "model_decision" | "generated_clip";
  hourly_price_usd: number;
  utilization: number;
  batch_size: number;
  memory_bandwidth_mb_per_ms: number;
  queue_delay_ms: number;
  overhead_ms: number;
  gpu_memory_limit_mb: number | null;
  methods: MethodScenario[];
};

const initialMethods: MethodScenario[] = [
  { method: "video_diffusion", evaluations: 50, compute_ms_per_evaluation: 16,
    memory_traffic_mb_per_evaluation: 1000, peak_memory_mb_at_batch: null,
    basis: "illustrative", source_ref: null, source_sha256: null },
  { method: "flow_map", evaluations: 2, compute_ms_per_evaluation: 22,
    memory_traffic_mb_per_evaluation: 1200, peak_memory_mb_at_batch: null,
    basis: "illustrative", source_ref: null, source_sha256: null },
  { method: "fast_wam", evaluations: 1, compute_ms_per_evaluation: 178,
    memory_traffic_mb_per_evaluation: 300, peak_memory_mb_at_batch: null,
    basis: "illustrative", source_ref: null, source_sha256: null },
  { method: "latent_jepa", evaluations: 40, compute_ms_per_evaluation: 2,
    memory_traffic_mb_per_evaluation: 100, peak_memory_mb_at_batch: null,
    basis: "illustrative", source_ref: null, source_sha256: null },
];
const methodLabels: Record<MethodId, string> = {
  video_diffusion: "Video diffusion",
  flow_map: "Flow Map",
  fast_wam: "Fast-WAM",
  latent_jepa: "Latent JEPA",
};

function NumberField({
  label, value, min = 0, max, step = 1, optional = false, onChange,
}: {
  label: string;
  value: number | null;
  min?: number;
  max?: number;
  step?: number;
  optional?: boolean;
  onChange: (value: number | null) => void;
}) {
  return (
    <label>
      {label}
      <input
        type="number"
        min={min}
        max={max}
        step={step}
        value={value ?? ""}
        placeholder={optional ? "Unknown" : undefined}
        onChange={(event) => onChange(event.target.value === ""
          ? (optional ? null : 0)
          : Number(event.target.value))}
      />
    </label>
  );
}

export default function Economics() {
  const [scenario, setScenario] = useState<Scenario>({
    comparison_unit: "model_decision",
    hourly_price_usd: 3,
    utilization: 0.7,
    batch_size: 1,
    memory_bandwidth_mb_per_ms: 80,
    queue_delay_ms: 0,
    overhead_ms: 4,
    gpu_memory_limit_mb: null,
    methods: initialMethods,
  });
  const [data, setData] = useState<S["ComputeBudgetComparison"]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function updateGlobal<K extends keyof Omit<Scenario, "methods">>(
    key: K,
    value: Scenario[K],
  ) {
    setScenario((current) => ({ ...current, [key]: value }));
  }

  function updateMethod(index: number, patch: Partial<MethodScenario>) {
    setScenario((current) => ({
      ...current,
      methods: current.methods.map((method, currentIndex) =>
        currentIndex === index ? { ...method, ...patch } : method),
    }));
  }

  async function calculate() {
    setBusy(true);
    setError("");
    try {
      const result = await api<S["ComputeBudgetComparison"]>(
        "/economics/compare", scenario,
      );
      setData(result);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    let active = true;
    api<S["ComputeBudgetComparison"]>("/economics/compare", scenario)
      .then((result) => { if (active) setData(result); })
      .catch((cause) => {
        if (active) setError(cause instanceof Error ? cause.message : String(cause));
      });
    return () => { active = false; };
    // Fetch the illustrative starting scenario once; later edits use the Calculate button.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <section className="section">
      <span className="eyebrow">Serving budget</span>
      <h2>Compute and latency scenario</h2>
      <p className="muted">
        Starting method values are illustrative assumptions. Replace them with target-device measurements and source references before comparing a deployment. The calculator does not verify those references.
      </p>
      <div className="grid2">
        <div className="panel">
          <h3>Shared workload and device</h3>
          <label>
            Compared unit
            <select value={scenario.comparison_unit} onChange={(event) =>
              updateGlobal("comparison_unit", event.target.value as Scenario["comparison_unit"])}>
              <option value="model_decision">One model decision</option>
              <option value="generated_clip">One generated clip</option>
            </select>
          </label>
          <NumberField label="GPU price · USD/hour" value={scenario.hourly_price_usd} max={10000} step={0.25}
            onChange={(value) => value !== null && updateGlobal("hourly_price_usd", value)} />
          <NumberField label="Utilization · 0–1" value={scenario.utilization} min={0.01} max={1} step={0.01}
            onChange={(value) => value !== null && updateGlobal("utilization", value)} />
          <NumberField label="Batch size" value={scenario.batch_size} min={1} max={128}
            onChange={(value) => value !== null && updateGlobal("batch_size", Math.round(value))} />
          <NumberField label="Memory bandwidth · MB/ms" value={scenario.memory_bandwidth_mb_per_ms} min={0.01} max={100000} step={0.1}
            onChange={(value) => value !== null && updateGlobal("memory_bandwidth_mb_per_ms", value)} />
          <NumberField label="GPU memory limit · MB" value={scenario.gpu_memory_limit_mb} max={10000000} optional
            onChange={(value) => updateGlobal("gpu_memory_limit_mb", value)} />
          <NumberField label="Queue delay · ms" value={scenario.queue_delay_ms} max={1000000} step={0.1}
            onChange={(value) => value !== null && updateGlobal("queue_delay_ms", value)} />
          <NumberField label="Per-decision overhead · ms" value={scenario.overhead_ms} max={60000} step={0.1}
            onChange={(value) => value !== null && updateGlobal("overhead_ms", value)} />
        </div>
        <div>
          <div className="grid2">
            {scenario.methods.map((method, index) => (
              <div className="panel" key={method.method}>
                <h3>{methodLabels[method.method]}</h3>
                <NumberField label="Sequential evaluations" value={method.evaluations} min={1} max={1000}
                  onChange={(value) => value !== null && updateMethod(index, { evaluations: Math.round(value) })} />
                <NumberField label="Compute · ms/evaluation" value={method.compute_ms_per_evaluation} max={60000} step={0.1}
                  onChange={(value) => value !== null && updateMethod(index, { compute_ms_per_evaluation: value })} />
                <NumberField label="Memory traffic · MB/evaluation" value={method.memory_traffic_mb_per_evaluation} max={1000000} step={0.1}
                  onChange={(value) => value !== null && updateMethod(index, { memory_traffic_mb_per_evaluation: value })} />
                <NumberField label="Peak memory at this batch · MB" value={method.peak_memory_mb_at_batch} max={10000000} step={1} optional
                  onChange={(value) => updateMethod(index, { peak_memory_mb_at_batch: value })} />
                <label>
                  Input basis
                  <select value={method.basis} onChange={(event) => updateMethod(index, {
                    basis: event.target.value as MethodScenario["basis"],
                  })}>
                    <option value="illustrative">Illustrative scenario</option>
                    <option value="target_measurement">Target-device measurement</option>
                  </select>
                </label>
                {method.basis === "target_measurement" && <>
                  <label>Source reference<input value={method.source_ref ?? ""} maxLength={1000}
                    onChange={(event) => updateMethod(index, { source_ref: event.target.value || null })} /></label>
                  <label>Source SHA-256<input value={method.source_sha256 ?? ""} maxLength={64}
                    onChange={(event) => updateMethod(index, { source_sha256: event.target.value || null })} /></label>
                </>}
              </div>
            ))}
          </div>
        </div>
      </div>
      <button type="button" disabled={busy} onClick={() => void calculate()}>
        {busy ? "Calculating…" : "Calculate scenario"}
      </button>
      <ErrorText value={error} />
      {data && <>
        <div className="tablewrap">
          <table>
            <thead><tr><th>Method</th><th>Evaluations</th><th>Compute bound · ms</th><th>Bandwidth bound · ms</th>
              <th>Response · ms</th><th>USD / 1,000 units</th><th>Memory fit</th><th>Input basis</th></tr></thead>
            <tbody>{data.rows.map((row) => <tr key={row.method}>
              <td>{methodLabels[row.method as MethodId]}</td>
              <td>{row.evaluations}</td>
              <td>{row.compute_bound_ms.toFixed(2)}</td>
              <td>{row.bandwidth_bound_ms.toFixed(2)}</td>
              <td>{row.modeled_response_ms.toFixed(2)}</td>
              <td>{row.estimated_usd_per_1000_units === null ? "Unavailable" : row.estimated_usd_per_1000_units.toFixed(4)}</td>
              <td>{row.memory_feasible === null ? "Unknown" : row.memory_feasible ? "Within limit" : "Exceeds limit"}</td>
              <td>{row.input_basis.replaceAll("_", " ")}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="muted">{data.basis} Decision: {data.decision}; authenticated: {String(data.assertions_authenticated)}.</p>
      </>}
    </section>
  );
}
